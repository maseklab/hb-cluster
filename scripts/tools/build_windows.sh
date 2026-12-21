#!/usr/bin/env bash
# ==============================================================================
# HB CLUSTER - SADA NÁSTROJŮ PRO WINDOWS (scripts/tools/build_windows.sh)
# ==============================================================================
# Připraví nástroje pro Windows worker. Běží v kontejneru debian:<suite> na x86-64 (GitHub ubuntu-24.04);
# spouští ho workflow .github/workflows/tools.yml (ručně stejně jako build_linux.sh).
#
# Co vznikne v $OUT/bin:
#   HandBrakeCLI.exe            – oficiální vydání HandBrake (GitHub), beze změny
#   ffmpeg.exe, ffprobe.exe     – vlastní malé sestavení FFmpeg (LGPL), přeložené MinGW-w64, bez dalších DLL
#                                 (zlib, bzip2, GNU libiconv a dav1d se přeloží ze zdrojů a jsou uvnitř .exe)
#   mkvmerge.exe, mkvpropedit.exe – z oficiální přenosné verze MKVToolNix (mkvtoolnix.download), beze změny
#   7z.exe, 7z.dll              – z oficiálního instalátoru 7-Zip (GitHub ip7z/7zip), beze změny
# a $OUT/build-info.json. Spustit ani vyzkoušet se tu nedají (Linux) – zkouší je job na stroji s Windows.
#
# Vstup (proměnné prostředí): HB_VERSION, FFMPEG_VERSION, MKVTOOLNIX_VERSION, SEVENZIP_VERSION, OUT
# Volitelné: JOBS, HBT_DL_CACHE, HBT_ONLY (jako v build_linux.sh)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${HB_VERSION:?}" "${FFMPEG_VERSION:?}" "${MKVTOOLNIX_VERSION:?}" "${SEVENZIP_VERSION:?}" "${OUT:?}"
# shellcheck source-path=SCRIPTDIR source=pins.sh
. "$HERE/pins.sh"
JOBS="${JOBS:-$(nproc)}"
ONLY=",${HBT_ONLY:-hb,ffmpeg,mkvtoolnix,7z},"
WORK="${WORK:-/tmp/hbt-work-win}"
DL="$WORK/dl"
DEPS="$WORK/deps"                 # statické knihovny pro FFmpeg (zlib, bzip2, libiconv, dav1d)
BIN="$OUT/bin"
LOGS="$OUT/logs"
HOST="x86_64-w64-mingw32"
SZ_ND="${SEVENZIP_VERSION//./}"
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
# Krátké výpadky zrcadel Debianu: apt zkusí každé stažení až 5x
echo 'Acquire::Retries "5";' > /etc/apt/apt.conf.d/80-hbt-retries

[ "$(dpkg --print-architecture)" = "amd64" ] || { echo "::error::build_windows.sh needs an x86-64 machine"; exit 1; }
# shellcheck source=/dev/null
SUITE="$(. /etc/os-release && echo "${VERSION_CODENAME:-}")"

want() { [[ "$ONLY" == *",$1,"* ]]; }
group() { echo "::group::$*"; }
endgroup() { echo "::endgroup::"; }
fail() { echo "::error::$*"; exit 1; }
fetch() { python3 "$HERE/fetch.py" "$@"; }
apt_install() { apt-get install -y --no-install-recommends "$@"; }
run_logged() {
  local name="$1"; shift
  if ! "$@" > "$LOGS/$name.log" 2>&1; then
    tail -n 150 "$LOGS/$name.log"
    fail "$name failed (log: logs/$name.log)"
  fi
}
# Verze jdou do názvů souborů, adres a příkazů – nic jiného než čísla a tečky (2.16.0-dev.29, AUD-6.4a)
for v in "$HB_VERSION" "$FFMPEG_VERSION" "$MKVTOOLNIX_VERSION" "$SEVENZIP_VERSION"; do
  [[ "$v" =~ ^[0-9]+(\.[0-9]+){1,2}$ ]] || fail "unexpected version '$v'"
done
# Soubor musí být 64bitový program / knihovna pro Windows (PE32+, x86-64)
expect_pe64() {
  local f="$1" d
  [ -f "$f" ] || fail "$(basename "$f") is missing"
  d="$(file -b "$f")"
  [[ "$d" == PE32+*x86-64* ]] || fail "$(basename "$f") is not a 64-bit Windows binary ($d)"
}
# DLL, které program načítá. Povolené jsou jen systémové knihovny Windows – žádné knihovny MinGW (lib*.dll)
# ani zlib / iconv / bzip2 jako DLL (musí být uvnitř .exe, jinak by na workeru chyběly).
check_imports() {
  local f="$1" bad
  bad="$("$HOST-objdump" -p "$f" | sed -n 's/^[[:space:]]*DLL Name: //p' | grep -Ei '^(lib.*|zlib.*|.*iconv.*|.*bz2.*)\.dll$' || true)"
  [ -z "$bad" ] || fail "$(basename "$f") needs DLLs that are not part of Windows: $bad"
}

mkdir -p "$DL" "$DEPS/include" "$DEPS/lib" "$BIN" "$LOGS"
rm -rf "$WORK/src" "$WORK/ffmpeg-deps.txt"; mkdir -p "$WORK/src"

group "Base packages ($SUITE)"
apt-get update
# gcc + libc6-dev: configure FFmpeg při křížovém překladu potřebuje i překladač pro stroj, na kterém běží
# („Host compiler lacks C11 support“ – Tools #2, 3. 12.)
apt_install ca-certificates python3 xz-utils bzip2 unzip file make meson nasm ninja-build pkg-config gcc libc6-dev \
  gcc-mingw-w64-x86-64 binutils-mingw-w64-x86-64
endgroup

# 7-Zip pro Linux (statický 7zzs z téhož vydání) rozbalí instalátor 7-Zip i archiv MKVToolNix
SZ_LNX="7z$SZ_ND-linux-x64.tar.xz"
fetch "https://github.com/ip7z/7zip/releases/download/$SEVENZIP_VERSION/$SZ_LNX" "$DL/$SZ_LNX" --gh-asset ip7z/7zip "$SEVENZIP_VERSION"
mkdir -p "$WORK/7zl"
tar -xJf "$DL/$SZ_LNX" -C "$WORK/7zl" 7zzs
SZ="$WORK/7zl/7zzs"

# ------------------------------------------------------------------------------
if want hb; then
  group "HandBrakeCLI $HB_VERSION (official Windows release)"
  HB_ZIP="HandBrakeCLI-$HB_VERSION-win-x86_64.zip"
  fetch "https://github.com/HandBrake/HandBrake/releases/download/$HB_VERSION/$HB_ZIP" "$DL/$HB_ZIP" \
    --gh-asset HandBrake/HandBrake "$HB_VERSION"
  unzip -o -j "$DL/$HB_ZIP" HandBrakeCLI.exe -d "$BIN" > /dev/null
  expect_pe64 "$BIN/HandBrakeCLI.exe"
  endgroup
fi

# ------------------------------------------------------------------------------
if want mkvtoolnix; then
  group "MKVToolNix $MKVTOOLNIX_VERSION (official portable release)"
  MKV_7Z="mkvtoolnix-64-bit-$MKVTOOLNIX_VERSION.7z"
  fetch "https://mkvtoolnix.download/windows/releases/$MKVTOOLNIX_VERSION/$MKV_7Z" "$DL/$MKV_7Z"
  run_logged mkvtoolnix-extract "$SZ" e -y -o"$WORK/src/mkv" "$DL/$MKV_7Z" mkvmerge.exe mkvpropedit.exe -r
  for t in mkvmerge mkvpropedit; do
    install -m 644 "$WORK/src/mkv/$t.exe" "$BIN/$t.exe"
    expect_pe64 "$BIN/$t.exe"
  done
  endgroup
fi

# ------------------------------------------------------------------------------
if want 7z; then
  group "7-Zip $SEVENZIP_VERSION (official Windows installer)"
  SZ_EXE="7z$SZ_ND-x64.exe"
  fetch "https://github.com/ip7z/7zip/releases/download/$SEVENZIP_VERSION/$SZ_EXE" "$DL/$SZ_EXE" --gh-asset ip7z/7zip "$SEVENZIP_VERSION"
  run_logged 7zip-extract "$SZ" e -y -o"$WORK/src/7z" "$DL/$SZ_EXE" 7z.exe 7z.dll
  for f in 7z.exe 7z.dll; do
    install -m 644 "$WORK/src/7z/$f" "$BIN/$f"
    expect_pe64 "$BIN/$f"
  done
  endgroup
fi

# ------------------------------------------------------------------------------
if want ffmpeg; then
  group "FFmpeg $FFMPEG_VERSION for Windows (LGPL, MinGW-w64, static)"
  # Knihovny pro FFmpeg (zlib, bzip2, GNU libiconv) Debian pro MinGW nemá (bookworm nemá ani win-iconv) -> malé statické
  # knihovny ze zdrojů. Stejné archivy (a SHA-256), jaké při sestavení stahuje HandBrake (contrib/*/module.defs);
  # zapíšou se do build-info.json a sources.py je přidá do archivu zdrojů sady.
  DEP_LIST="$WORK/ffmpeg-deps.txt"
  : > "$DEP_LIST"
  dep() {   # dep NÁZEV-ARCHIVU SHA256 URL [ZRCADLO]
    local name="$1" sha="$2" url="$3" mirror="${4:-}"
    if [ -n "$mirror" ]; then
      fetch "$url" "$DL/$name" --mirror "$mirror" --sha256 "$sha"
    else
      fetch "$url" "$DL/$name" --sha256 "$sha"
    fi
    printf '%s\t%s\t%s\n' "$name" "$sha" "$url" >> "$DEP_LIST"
    rm -rf "$WORK/src/${name%%.tar.*}"
    mkdir -p "$WORK/src/${name%%.tar.*}"
    tar -xf "$DL/$name" -C "$WORK/src/${name%%.tar.*}" --strip-components=1
  }
  HBC="https://github.com/HandBrake/HandBrake-contribs/releases/download"
  dep zlib-1.3.2.tar.gz bb329a0a2cd0274d05519d61c667c062e06990d72e125ee2dfa8de64f0119d16 \
    "$HBC/contribs/zlib-1.3.2.tar.gz" "https://www.zlib.net/fossils/zlib-1.3.2.tar.gz"
  run_logged zlib-make make -C "$WORK/src/zlib-1.3.2" -f win32/Makefile.gcc PREFIX="$HOST-" libz.a
  cp "$WORK/src/zlib-1.3.2/libz.a" "$DEPS/lib/"
  cp "$WORK/src/zlib-1.3.2/zlib.h" "$WORK/src/zlib-1.3.2/zconf.h" "$DEPS/include/"

  dep bzip2-1.0.8.tar.gz ab5a03176ee106d3f0fa90e381da478ddae405918153cca248e682cd0c4a2269 \
    "$HBC/contribs/bzip2-1.0.8.tar.gz" "https://sourceware.org/pub/bzip2/bzip2-1.0.8.tar.gz"
  run_logged bzip2-make make -C "$WORK/src/bzip2-1.0.8" CC="$HOST-gcc" AR="$HOST-ar" RANLIB="$HOST-ranlib" \
    CFLAGS="-O2 -D_FILE_OFFSET_BITS=64" libbz2.a
  cp "$WORK/src/bzip2-1.0.8/libbz2.a" "$DEPS/lib/"
  cp "$WORK/src/bzip2-1.0.8/bzlib.h" "$DEPS/include/"

  dep libiconv-1.18.tar.gz 3b08f5f4f9b4eb82f151a7040bfd6fe6c6fb922efe4b1659c66ea933276965e8 \
    "$HBC/contribs2/libiconv-1.18.tar.gz" "https://ftp.gnu.org/pub/gnu/libiconv/libiconv-1.18.tar.gz"
  cd "$WORK/src/libiconv-1.18"
  run_logged libiconv-configure ./configure --host="$HOST" --prefix="$DEPS" --enable-static --disable-shared --disable-nls
  run_logged libiconv-make make -j"$JOBS"
  run_logged libiconv-install make install
  cd /

  # Dekodér AV1 (dav1d) – stejná verze jako v sestavení pro Linux (pins.sh). Vlastní popis překladače pro Windows: ten
  # přibalený v dav1d si zkušební programy zkouší pouštět přes Wine, je-li zrovna nainstalovaný
  dep "dav1d-$DAV1D_VERSION.tar.bz2" "$DAV1D_SHA256" "$DAV1D_URL" "$DAV1D_MIRROR"
  DAV1D_SRC="$WORK/src/dav1d-$DAV1D_VERSION"
  cat > "$WORK/mingw.meson" <<EOF
[binaries]
c = '$HOST-gcc'
cpp = '$HOST-g++'
ar = '$HOST-ar'
strip = '$HOST-strip'
windres = '$HOST-windres'

[properties]
needs_exe_wrapper = true

[host_machine]
system = 'windows'
cpu_family = 'x86_64'
cpu = 'x86_64'
endian = 'little'
EOF
  run_logged dav1d-setup meson setup "$DAV1D_SRC/build" "$DAV1D_SRC" --buildtype=release --prefix="$DEPS" --libdir=lib \
    --cross-file="$WORK/mingw.meson" -Ddefault_library=static -Denable_tools=false -Denable_tests=false
  run_logged dav1d-build ninja -C "$DAV1D_SRC/build" -j"$JOBS" install

  FF_TAR="ffmpeg-$FFMPEG_VERSION.tar.xz"
  fetch "https://ffmpeg.org/releases/$FF_TAR" "$DL/$FF_TAR"
  mkdir -p "$WORK/src/ffmpeg"
  tar -xJf "$DL/$FF_TAR" -C "$WORK/src/ffmpeg" --strip-components=1
  cd "$WORK/src/ffmpeg"
  # Stejné volby jako pro Linux (build_linux.sh), knihovny z $DEPS staticky.
  # --extra-libs=-liconv: s --disable-autodetect hledá configure FFmpeg iconv jen v knihovně C (MinGW ho nemá) a -liconv
  # pak sám nepřidá – bez toho skončí linkování chybou „undefined reference to iconv_open“ (mpegts, titulky).
  # PKG_CONFIG_LIBDIR: knihovny jen z $DEPS, ne z Debianu, na kterém sestavení běží
  export PKG_CONFIG_LIBDIR="$DEPS/lib/pkgconfig"
  run_logged ffmpeg-configure ./configure --target-os=mingw32 --arch=x86_64 --cross-prefix="$HOST-" \
    --pkg-config=pkg-config --pkg-config-flags=--static --enable-libdav1d \
    --disable-autodetect --enable-w32threads --enable-zlib --enable-bzlib --enable-iconv \
    --disable-doc --disable-ffplay --disable-network --disable-debug \
    --disable-indevs --enable-indev=lavfi --disable-outdevs \
    --extra-cflags="-I$DEPS/include" --extra-ldflags="-L$DEPS/lib -static" --extra-libs=-liconv
  run_logged ffmpeg-make make -j"$JOBS"
  for t in ffmpeg ffprobe; do
    "$HOST-strip" -o "$BIN/$t.exe" "$t.exe"
    expect_pe64 "$BIN/$t.exe"
    check_imports "$BIN/$t.exe"
  done
  unset PKG_CONFIG_LIBDIR
  for c in GPL ZLIB BZLIB ICONV LIBDAV1D; do
    want_v=1; [ "$c" = "GPL" ] && want_v=0
    grep -q "^#define CONFIG_$c $want_v\$" config.h || fail "FFmpeg for Windows: CONFIG_$c is not $want_v"
  done
  cd /
  endgroup
fi

group "build-info.json"
# Hodnoty jdou do Pythonu přes prostředí, ne do textu skriptu (2.16.0-dev.29, AUD-6.4a)
BI_SUITE="$SUITE" BI_HOST="$HOST" BI_HB="$HB_VERSION" BI_FF="$FFMPEG_VERSION" BI_MKV="$MKVTOOLNIX_VERSION" BI_SZ="$SEVENZIP_VERSION" \
python3 - "$OUT/build-info.json" "$WORK/ffmpeg-deps.txt" <<'PY'
import json, os, subprocess, sys
env = os.environ
# knihovny přeložené do ffmpeg.exe / ffprobe.exe (název, sha256, adresa) – sources.py je přidá do archivu zdrojů
deps = []
if os.path.isfile(sys.argv[2]):
    for ln in open(sys.argv[2], encoding="utf-8"):
        name, sha, url = ln.rstrip("\n").split("\t")
        deps.append({"name": name, "sha256": sha, "url": url})
def first_line(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.splitlines()[0].strip()
    except Exception:
        return ""
info = {
    "platform": "windows",
    "arch": "x64",
    "debian": env["BI_SUITE"],
    "versions": {"handbrake": env["BI_HB"], "ffmpeg": env["BI_FF"], "mkvtoolnix": env["BI_MKV"], "7zip": env["BI_SZ"]},
    "compiler": first_line([env["BI_HOST"] + "-gcc", "--version"]),
    "repackaged": ["HandBrakeCLI.exe", "mkvmerge.exe", "mkvpropedit.exe", "7z.exe", "7z.dll"],
    "ffmpeg_deps": deps,
}
json.dump(info, open(sys.argv[1], "w", encoding="utf-8"), indent=2, sort_keys=True)
print(json.dumps(info, indent=2))
PY
ls -la "$BIN"
endgroup
