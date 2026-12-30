#!/usr/bin/env bash
# ==============================================================================
# HB CLUSTER - SADA NÁSTROJŮ PRO LINUX (scripts/tools/build_linux.sh)
# ==============================================================================
# Sestaví nástroje pro Linux worker a Manager jedné architektury (amd64 / arm64).
# Běží v kontejneru debian:<suite> – stejný Debian, z jakého je obraz workeru (Dockerfile.worker), na nativním
# stroji dané architektury (GitHub ubuntu-24.04 / ubuntu-24.04-arm), bez emulace. Spouští ho workflow
# .github/workflows/tools.yml; jde spustit i ručně:
#   docker run --rm -v "$PWD:/src:ro" -v "$PWD/out:/out" -e HB_VERSION=1.11.2 -e FFMPEG_VERSION=8.0.1 \
#     -e MKVTOOLNIX_VERSION=96.0 -e SEVENZIP_VERSION=26.06 -e OUT=/out debian:bookworm bash /src/scripts/tools/build_linux.sh
#
# Co vznikne v $OUT:
#   bin/HandBrakeCLI   – zkompilovaný ze zdrojů HandBrake s knihovnou libdovi (Dolby Vision; na amd64 navíc s Intel QSV,
#                        NVIDIA NVENC/NVDEC a AMD VCE), zabalený staticx (nese si knihovny Debianu s sebou)
#   bin/ffmpeg, ffprobe – vlastní malé sestavení FFmpeg (LGPL; dav1d, zlib a bzip2 staticky, dynamicky jen glibc)
#   bin/mkvmerge, mkvpropedit – oficiální balíček MKVToolNix pro Debian (mkvtoolnix.download), zabalený staticx
#   bin/7zz            – oficiální statický 7-Zip pro Linux (7zzs z vydání ip7z/7zip)
#   build-info.json    – verze, volby sestavení, knihovny přibalené staticx a jejich zdrojové balíčky Debianu
#
# Vstup (proměnné prostředí): HB_VERSION, FFMPEG_VERSION, MKVTOOLNIX_VERSION, SEVENZIP_VERSION, OUT
# Volitelné: JOBS (počet souběžných úloh kompilace; výchozí počet jader), HBT_DL_CACHE (složka s předem staženými
#   soubory – ladění bez internetu), HBT_ONLY (např. "hb,ffmpeg" – jen některé nástroje; ladění),
#   HBT_RUST_DIR (složka s už nainstalovaným Rustem, uvnitř bin/cargo – ladění bez static.rust-lang.org)
# Přesné verze a otisky všeho ostatního, co se stahuje, jsou v pins.sh.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${HB_VERSION:?}" "${FFMPEG_VERSION:?}" "${MKVTOOLNIX_VERSION:?}" "${SEVENZIP_VERSION:?}" "${OUT:?}"
# shellcheck source-path=SCRIPTDIR source=pins.sh
. "$HERE/pins.sh"
JOBS="${JOBS:-$(nproc)}"
ONLY=",${HBT_ONLY:-hb,ffmpeg,mkvtoolnix,7z},"
WORK="${WORK:-/tmp/hbt-work}"
DL="$WORK/dl"
DYN="$WORK/dyn"                   # dynamicky linkované binárky před zabalením staticx
BIN="$OUT/bin"
LOGS="$OUT/logs"
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
# Krátké výpadky zrcadel Debianu: apt zkusí každé stažení až 5x
echo 'Acquire::Retries "5";' > /etc/apt/apt.conf.d/80-hbt-retries

ARCH="$(dpkg --print-architecture)"
case "$ARCH" in
  amd64) SZ_ARCH="x64"; RUST_TRIPLE="x86_64-unknown-linux-gnu"; CARGO_C_ARCH="x86_64"
    RUST_SHA256="$RUST_SHA256_amd64"; CARGO_C_SHA256="$CARGO_C_SHA256_amd64" ;;
  arm64) SZ_ARCH="arm64"; RUST_TRIPLE="aarch64-unknown-linux-gnu"; CARGO_C_ARCH="aarch64"
    RUST_SHA256="$RUST_SHA256_arm64"; CARGO_C_SHA256="$CARGO_C_SHA256_arm64" ;;
  *) echo "::error::unsupported architecture $ARCH"; exit 1 ;;
esac
# shellcheck source=/dev/null
SUITE="$(. /etc/os-release && echo "${VERSION_CODENAME:-}")"
[ -n "$SUITE" ] || { echo "::error::cannot read VERSION_CODENAME from /etc/os-release"; exit 1; }

want() { [[ "$ONLY" == *",$1,"* ]]; }
group() { echo "::group::$*"; }
endgroup() { echo "::endgroup::"; }
fail() { echo "::error::$*"; exit 1; }
fetch() { python3 "$HERE/fetch.py" "$@"; }
apt_install() { apt-get install -y --no-install-recommends "$@"; }

# Spustí příkaz, výstup uloží do logu; při chybě vypíše konec logu (celý log je v artefaktu běhu).
run_logged() {
  local name="$1"; shift
  if ! "$@" > "$LOGS/$name.log" 2>&1; then
    tail -n 150 "$LOGS/$name.log"
    fail "$name failed (log: logs/$name.log)"
  fi
}

# Spustí příkaz a ověří, že jeho výstup obsahuje daný text. (Ne „příkaz | grep -q“: s pipefail by grep, který skončí
# dřív, shodil příkaz signálem SIGPIPE a kontrola by selhala i při správném výstupu.)
expect_output() {
  local what="$1" text="$2" out; shift 2
  out="$("$@" 2>&1 || true)"
  if ! grep -Fq -- "$text" <<< "$out"; then
    printf '%s\n' "$out" | head -n 20
    fail "$what: output does not contain '$text'"
  fi
}

# Verze jdou do názvů souborů, adres a příkazů – nic jiného než čísla a tečky (2.16.0-dev.29, AUD-6.4a)
for v in "$HB_VERSION" "$FFMPEG_VERSION" "$MKVTOOLNIX_VERSION" "$SEVENZIP_VERSION"; do
  [[ "$v" =~ ^[0-9]+(\.[0-9]+){1,2}$ ]] || fail "unexpected version '$v'"
done

# NEEDED knihovny ELF souboru (jedna na řádek)
needed_libs() { readelf -d "$1" | sed -n 's/.*Shared library: \[\(.*\)\].*/\1/p'; }

mkdir -p "$DL" "$DYN" "$BIN" "$LOGS"
rm -rf "$WORK/src"; mkdir -p "$WORK/src"

# ------------------------------------------------------------------------------
group "Base packages ($SUITE, $ARCH)"
apt-get update
apt_install ca-certificates python3 python3-venv curl xz-utils bzip2 file binutils patchelf scons \
  build-essential pkg-config
if want mkvtoolnix; then      # hned na začátku: kdyby klíč neseděl, sestavení skončí teď, ne až po hodině překladu
  install -d -m 755 /etc/apt/keyrings
  fetch "https://mkvtoolnix.download/gpg-pub-moritzbunkus.gpg" /etc/apt/keyrings/gpg-pub-moritzbunkus.gpg \
    --pgp-key "$MKVTOOLNIX_KEY_FPR"
  chmod 644 /etc/apt/keyrings/gpg-pub-moritzbunkus.gpg
fi
endgroup

# ------------------------------------------------------------------------------
HB_FEATURES="{}"
if want hb; then
  # Dolby Vision (2.16.0-dev.29): HandBrake ji do výsledku zapíše jen s knihovnou libdovi. Ta je v Rustu, proto Rust
  # a cargo-c. Když je configure HandBrake nenajde, libdovi BEZ CHYBY vynechá a Dolby Vision se z filmů potichu ztrácí
  # (sada tools-2026.12.03) – proto níž --enable-libdovi a kontrola v REQUIRED.
  group "Rust $RUST_VERSION and cargo-c $CARGO_C_VERSION (only to build libdovi)"
  RUST_DIR="${HBT_RUST_DIR:-$WORK/rust}"
  if [ -z "${HBT_RUST_DIR:-}" ]; then
    RUST_TAR="rust-$RUST_VERSION-$RUST_TRIPLE.tar.xz"
    fetch "https://static.rust-lang.org/dist/$RUST_DATE/$RUST_TAR" "$DL/$RUST_TAR" --sha256 "$RUST_SHA256"
    mkdir -p "$WORK/src/rust"
    tar -xJf "$DL/$RUST_TAR" -C "$WORK/src/rust" --strip-components=1
    run_logged rust-install "$WORK/src/rust/install.sh" --prefix="$RUST_DIR" --disable-ldconfig \
      --components="rustc,cargo,rust-std-$RUST_TRIPLE"
    rm -rf "$WORK/src/rust"
  fi
  CARGO_C_TAR="cargo-c-$CARGO_C_ARCH-unknown-linux-musl.tar.gz"
  fetch "https://github.com/lu-zero/cargo-c/releases/download/v$CARGO_C_VERSION/$CARGO_C_TAR" "$DL/$CARGO_C_TAR" \
    --sha256 "$CARGO_C_SHA256"
  mkdir -p "$WORK/cargo-c"
  tar -xzf "$DL/$CARGO_C_TAR" -C "$WORK/cargo-c"
  # CARGO_NET_OFFLINE: balíčky pro libdovi jsou přibalené v jejím archivu, cargo si nic nesmí stáhnout samo
  hb_env() { env PATH="$WORK/cargo-c:$RUST_DIR/bin:$PATH" CARGO_HOME="$WORK/cargo-home" CARGO_NET_OFFLINE=true "$@"; }
  expect_output "rustc --version" "rustc $RUST_VERSION " hb_env rustc --version
  expect_output "cargo cbuild --version" "cargo-c $CARGO_C_VERSION" hb_env cargo cbuild --version
  endgroup

  group "HandBrakeCLI $HB_VERSION"
  # Závislosti podle dokumentace HandBrake pro Debian (stejný seznam používala kompilace na Linux workeru)
  HB_PKGS=(autoconf automake cmake git libass-dev libbz2-dev libfontconfig-dev libfreetype-dev libfribidi-dev
    libharfbuzz-dev libjansson-dev liblzma-dev libmp3lame-dev libnuma-dev libogg-dev libopus-dev libsamplerate0-dev
    libspeex-dev libtheora-dev libtool libtool-bin libturbojpeg0-dev libvorbis-dev libx264-dev libxml2-dev libvpx-dev
    m4 make meson nasm ninja-build patch zlib1g-dev)
  HB_FLAGS=(--disable-gtk --enable-libdovi)
  if [ "$ARCH" = "amd64" ]; then
    # Grafika (část B 2.15.0): Intel QSV potřebuje libva + libdrm, NVDEC (dekódování na NVIDIA) clang + llvm.
    # NVENC je v HandBrake zapnutý už ve výchozím stavu; AMD VCE na Linuxu běží jen s ovladačem AMD (AMF).
    HB_PKGS+=(libva-dev libdrm-dev clang llvm)
    HB_FLAGS+=(--enable-qsv --enable-nvenc --enable-nvdec --enable-vce)
  else
    # HandBrake 1.12 zapíná NVDEC ve výchozím stavu a FFmpeg pak potřebuje clang (--enable-cuda-llvm). Na arm64 ho
    # sada nemá a nikdy neměla (do 1.11 byl NVDEC ve výchozím stavu vypnutý) – sestavení 21. 12. 2026 spadlo na
    # konfiguraci FFmpeg. Výslovně vypnout, ať sada pro arm64 zůstane stejná jako dosud.
    HB_FLAGS+=(--disable-nvdec)
  fi
  apt_install "${HB_PKGS[@]}"
  HB_TAR="HandBrake-$HB_VERSION-source.tar.bz2"
  fetch "https://github.com/HandBrake/HandBrake/releases/download/$HB_VERSION/$HB_TAR" "$DL/$HB_TAR" \
    --gh-asset HandBrake/HandBrake "$HB_VERSION"
  mkdir -p "$WORK/src/hb"
  tar -xjf "$DL/$HB_TAR" -C "$WORK/src/hb" --strip-components=1
  cd "$WORK/src/hb"
  # libdovi z archivu, který má všechny balíčky Rustu v sobě (HandBrake ho sám používá jen pro Flatpak): překládá se
  # přesně to, co je v archivu zdrojů sady, a sestavení nezávisí na crates.io
  DOVI_DEFS="contrib/libdovi/module.defs"
  # shellcheck disable=SC2016  # $(FEATURE…) je text souboru, ne proměnná
  sed -i 's/^ifeq (1,$(FEATURE\.flatpak))$/ifeq (1,1)/' "$DOVI_DEFS"
  if ! grep -Fxq 'ifeq (1,1)' "$DOVI_DEFS" || ! grep -Eq 'FETCH\.url.*_vendor\.tar\.gz' "$DOVI_DEFS"; then
    fail "HandBrake $HB_VERSION: $DOVI_DEFS changed - check how libdovi is downloaded"
  fi
  run_logged hb-configure hb_env ./configure "${HB_FLAGS[@]}"
  # Volby, které musí sestavení opravdu mít (configure je při chybějící knihovně umí potichu vypnout)
  feat() { sed -n "s/^FEATURE\.$1[[:space:]]*=[[:space:]]*\([01]\)[[:space:]]*$/\1/p" build/GNUmakefile | tail -n 1; }
  REQUIRED="x265 numa libdovi"
  [ "$ARCH" = "amd64" ] && REQUIRED="$REQUIRED qsv nvenc nvdec vce"
  [ "$ARCH" = "amd64" ] || [ "$(feat nvdec)" != "1" ] || fail "HandBrake configure: FEATURE.nvdec must be off on $ARCH"
  for f in $REQUIRED; do
    [ "$(feat "$f")" = "1" ] || fail "HandBrake configure: FEATURE.$f is not enabled"
  done
  HB_FEATURES="$(python3 - "$WORK/src/hb/build/GNUmakefile" <<'PY'
import json, re, sys
feats = {}
for ln in open(sys.argv[1], encoding="utf-8", errors="replace"):
    m = re.match(r"^FEATURE\.(\w+)\s*=\s*([01])\s*$", ln)
    if m:
        feats[m.group(1)] = m.group(2) == "1"
print(json.dumps({k: feats[k] for k in sorted(feats)}))
PY
)"
  echo "features: $HB_FEATURES"
  run_logged hb-make hb_env make -C build -j"$JOBS"
  DOVI_VERSION="$(sed -n 's/^Version:[[:space:]]*//p' build/contrib/lib/pkgconfig/dovi.pc)"
  [ -n "$DOVI_VERSION" ] || fail "libdovi was not built"
  strip -o "$DYN/HandBrakeCLI" build/HandBrakeCLI
  expect_output "HandBrakeCLI --version" "HandBrake $HB_VERSION" "$DYN/HandBrakeCLI" --version
  cd /
  endgroup
fi

# ------------------------------------------------------------------------------
FF_DEPS="[]"
if want ffmpeg; then
  group "dav1d $DAV1D_VERSION (AV1 decoder for FFmpeg)"
  apt_install meson nasm ninja-build
  DAV1D_TAR="dav1d-$DAV1D_VERSION.tar.bz2"
  fetch "$DAV1D_URL" "$DL/$DAV1D_TAR" --mirror "$DAV1D_MIRROR" --sha256 "$DAV1D_SHA256"
  mkdir -p "$WORK/src/dav1d"
  tar -xjf "$DL/$DAV1D_TAR" -C "$WORK/src/dav1d" --strip-components=1
  run_logged dav1d-setup meson setup "$WORK/src/dav1d/build" "$WORK/src/dav1d" --buildtype=release --prefix="$WORK/ffdeps" \
    --libdir=lib -Ddefault_library=static -Denable_tools=false -Denable_tests=false
  run_logged dav1d-build ninja -C "$WORK/src/dav1d/build" -j"$JOBS" install
  FF_DEPS="[{\"name\": \"$DAV1D_TAR\", \"sha256\": \"$DAV1D_SHA256\", \"url\": \"$DAV1D_URL\"}]"
  endgroup

  group "FFmpeg $FFMPEG_VERSION (LGPL)"
  apt_install nasm zlib1g-dev libbz2-dev
  FF_TAR="ffmpeg-$FFMPEG_VERSION.tar.xz"
  fetch "https://ffmpeg.org/releases/$FF_TAR" "$DL/$FF_TAR"
  mkdir -p "$WORK/src/ffmpeg" "$WORK/staticlibs"
  tar -xJf "$DL/$FF_TAR" -C "$WORK/src/ffmpeg" --strip-components=1
  # zlib a bzip2 staticky: ve složce jsou jen soubory .a, linker je tu najde dřív než systémové .so
  for l in libz.a libbz2.a; do
    p="$(gcc -print-file-name="$l")"
    [ -f "$p" ] || fail "$l not found"
    cp "$p" "$WORK/staticlibs/"
  done
  cd "$WORK/src/ffmpeg"
  # Jen to, co HB Cluster z FFmpeg používá (ffprobe, kopie stop do MKV, PCM / FLAC, ASS -> SRT, framemd5,
  # bsf dca_core, náhledy, testovací video přes lavfi) – vestavěné části FFmpeg a dekodér AV1 (dav1d, licence BSD).
  # Bez --enable-gpl / --enable-nonfree => licence LGPL 2.1+.
  export PKG_CONFIG_PATH="$WORK/ffdeps/lib/pkgconfig"
  run_logged ffmpeg-configure ./configure --disable-autodetect --pkg-config-flags=--static --enable-libdav1d --enable-pthreads --enable-zlib --enable-bzlib \
    --enable-iconv --disable-doc --disable-ffplay --disable-network --disable-debug \
    --disable-indevs --enable-indev=lavfi --disable-outdevs \
    --extra-ldflags="-L$WORK/staticlibs"
  run_logged ffmpeg-make make -j"$JOBS"
  for t in ffmpeg ffprobe; do
    strip -o "$BIN/$t" "$t"
    chmod 755 "$BIN/$t"
    # Dynamicky smí zůstat jen glibc (je v každém obrazu HB Clusteru)
    bad="$(needed_libs "$BIN/$t" | grep -Ev '^(libc\.so\.6|libm\.so\.6|libpthread\.so\.0|libdl\.so\.2|librt\.so\.1|ld-linux.*)$' || true)"
    [ -z "$bad" ] || fail "$t links unexpected shared libraries: $bad"
    expect_output "$t -version" "$t version $FFMPEG_VERSION " "$BIN/$t" -version
  done
  expect_output "ffmpeg -L (license)" "GNU Lesser General Public" "$BIN/ffmpeg" -hide_banner -L
  expect_output "ffmpeg -decoders (AV1)" " libdav1d " "$BIN/ffmpeg" -hide_banner -decoders
  unset PKG_CONFIG_PATH
  cd /
  endgroup
fi

# ------------------------------------------------------------------------------
if want mkvtoolnix; then
  group "MKVToolNix $MKVTOOLNIX_VERSION (official Debian package)"
  echo "deb [arch=$ARCH signed-by=/etc/apt/keyrings/gpg-pub-moritzbunkus.gpg] https://mkvtoolnix.download/debian/ $SUITE main" \
    > /etc/apt/sources.list.d/mkvtoolnix.download.list
  apt-get update
  # Přesná verze z repozitáře mkvtoolnix.download (Debian má vlastní, starší mkvtoolnix – ten nechceme)
  MKV_DEB="$(apt-cache madison mkvtoolnix | awk -F'|' -v want="$MKVTOOLNIX_VERSION-" \
    '{gsub(/ /, "", $2); v = $2; sub(/^[0-9]+:/, "", v); if (found == "" && index(v, want) == 1) found = $2} END {print found}')"
  [ -n "$MKV_DEB" ] || fail "mkvtoolnix $MKVTOOLNIX_VERSION is not in the mkvtoolnix.download repository for $SUITE/$ARCH"
  apt_install "mkvtoolnix=$MKV_DEB"
  for t in mkvmerge mkvpropedit; do
    cp "/usr/bin/$t" "$DYN/$t"
    expect_output "$t --version" "$t v$MKVTOOLNIX_VERSION " "$DYN/$t" --version
  done
  endgroup
fi

# ------------------------------------------------------------------------------
if want 7z; then
  group "7-Zip $SEVENZIP_VERSION"
  SZ_TAR="7z${SEVENZIP_VERSION//./}-linux-$SZ_ARCH.tar.xz"
  fetch "https://github.com/ip7z/7zip/releases/download/$SEVENZIP_VERSION/$SZ_TAR" "$DL/$SZ_TAR" \
    --gh-asset ip7z/7zip "$SEVENZIP_VERSION"
  mkdir -p "$WORK/src/7z"
  tar -xJf "$DL/$SZ_TAR" -C "$WORK/src/7z" 7zzs
  # 7zzs = statické sestavení od autora (staticx netřeba); v sadě pod jménem 7zz jako dosud
  install -m 755 "$WORK/src/7z/7zzs" "$BIN/7zz"
  [ -z "$(needed_libs "$BIN/7zz")" ] || fail "7zzs is not statically linked"
  expect_output "7zz" "7-Zip (z) $SEVENZIP_VERSION " "$BIN/7zz"
  endgroup
fi

# ------------------------------------------------------------------------------
DYN_BINS=()
for t in HandBrakeCLI mkvmerge mkvpropedit; do
  [ -f "$DYN/$t" ] && DYN_BINS+=("$DYN/$t")
done
if [ "${#DYN_BINS[@]}" -gt 0 ]; then
  group "staticx $STATICX_VERSION (from source)"
  SX_TAR="staticx-$STATICX_VERSION.tar.gz"
  fetch "$STATICX_URL" "$DL/$SX_TAR" --sha256 "$STATICX_SHA256"
  python3 -m venv "$WORK/sx"
  run_logged staticx-install "$WORK/sx/bin/pip" install --disable-pip-version-check "$DL/$SX_TAR"
  for p in "${DYN_BINS[@]}"; do
    t="$(basename "$p")"
    # --no-compress: komprimovaný program se rozbaluje při každém spuštění (HandBrakeCLI 1,6 s místo 0,14 s, na NASu víc).
    # Archiv sady je v xz, takže stahování se skoro nezvětší; na disku zabere sada víc.
    run_logged "staticx-$t" "$WORK/sx/bin/staticx" --no-compress "$p" "$BIN/$t"
    chmod 755 "$BIN/$t"
  done
  # Zabalené binárky musí jít spustit a hlásit správnou verzi
  if [ -f "$BIN/HandBrakeCLI" ]; then expect_output "packed HandBrakeCLI" "HandBrake $HB_VERSION" "$BIN/HandBrakeCLI" --version; fi
  for t in mkvmerge mkvpropedit; do
    if [ -f "$BIN/$t" ]; then expect_output "packed $t" "$t v$MKVTOOLNIX_VERSION " "$BIN/$t" --version; fi
  done
  endgroup

  group "Libraries bundled by staticx (Debian source packages)"
  python3 "$HERE/sources.py" debian-libs --out "$WORK/debian-libs.json" "${DYN_BINS[@]}"
  endgroup
else
  echo '{"libraries": [], "source_packages": []}' > "$WORK/debian-libs.json"
fi

# ------------------------------------------------------------------------------
group "build-info.json"
# Hodnoty jdou do Pythonu přes prostředí, ne do textu skriptu (2.16.0-dev.29, AUD-6.4a)
BI_ARCH="$ARCH" BI_SUITE="$SUITE" BI_HB="$HB_VERSION" BI_FF="$FFMPEG_VERSION" BI_MKV="$MKVTOOLNIX_VERSION" BI_SZ="$SEVENZIP_VERSION" \
BI_FEATURES="$HB_FEATURES" BI_STATICX="$STATICX_VERSION" BI_DOVI="${DOVI_VERSION:-}" BI_RUST="$RUST_VERSION" BI_FF_DEPS="$FF_DEPS" \
python3 - "$OUT/build-info.json" "$WORK/debian-libs.json" <<'PY'
import json, os, subprocess, sys
env = os.environ
def first_line(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.splitlines()[0].strip()
    except Exception:
        return ""
info = {
    "platform": "linux" if env["BI_ARCH"] == "amd64" else "linux_arm64",
    "arch": env["BI_ARCH"],
    "debian": env["BI_SUITE"],
    "versions": {"handbrake": env["BI_HB"], "ffmpeg": env["BI_FF"], "mkvtoolnix": env["BI_MKV"], "7zip": env["BI_SZ"]},
    "handbrake_features": json.loads(env["BI_FEATURES"]),
    "staticx": env["BI_STATICX"],
    "compiler": first_line(["gcc", "--version"]),
    "ffmpeg_deps": json.loads(env["BI_FF_DEPS"]),
    "debian_libs": json.load(open(sys.argv[2], encoding="utf-8")),
}
if env["BI_DOVI"]:
    info["libdovi"] = {"version": env["BI_DOVI"], "rust": env["BI_RUST"]}
json.dump(info, open(sys.argv[1], "w", encoding="utf-8"), indent=2, sort_keys=True)
print(json.dumps({k: v for k, v in info.items() if k != "debian_libs"}, indent=2))
PY
ls -la "$BIN"
endgroup
