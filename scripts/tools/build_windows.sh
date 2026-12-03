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
#   mkvmerge.exe, mkvpropedit.exe – z oficiální přenosné verze MKVToolNix (mkvtoolnix.download), beze změny
#   7z.exe, 7z.dll              – z oficiálního instalátoru 7-Zip (GitHub ip7z/7zip), beze změny
# a $OUT/build-info.json. Spustit ani vyzkoušet se tu nedají (Linux) – zkouší je job na stroji s Windows.
#
# Vstup (proměnné prostředí): HB_VERSION, FFMPEG_VERSION, MKVTOOLNIX_VERSION, SEVENZIP_VERSION, OUT
# Volitelné: JOBS, HBT_DL_CACHE, HBT_ONLY (jako v build_linux.sh)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${HB_VERSION:?}" "${FFMPEG_VERSION:?}" "${MKVTOOLNIX_VERSION:?}" "${SEVENZIP_VERSION:?}" "${OUT:?}"
JOBS="${JOBS:-$(nproc)}"
ONLY=",${HBT_ONLY:-hb,ffmpeg,mkvtoolnix,7z},"
WORK="${WORK:-/tmp/hbt-work-win}"
DL="$WORK/dl"
DEPS="$WORK/deps"                 # statické knihovny pro FFmpeg (bzip2)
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
rm -rf "$WORK/src"; mkdir -p "$WORK/src"

group "Base packages ($SUITE)"
apt-get update
apt_install ca-certificates python3 xz-utils bzip2 unzip file make nasm pkg-config \
  gcc-mingw-w64-x86-64 binutils-mingw-w64-x86-64 libz-mingw-w64-dev win-iconv-mingw-w64-dev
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
  # bzip2 pro MinGW není v Debianu jako balíček -> malá statická knihovna ze zdrojů (stejný archiv, jaký používá
  # HandBrake; je i v archivu zdrojů sady)
  BZ_TAR="bzip2-1.0.8.tar.gz"
  fetch "https://github.com/HandBrake/HandBrake-contribs/releases/download/contribs/$BZ_TAR" "$DL/$BZ_TAR" \
    --mirror "https://sourceware.org/pub/bzip2/$BZ_TAR" \
    --sha256 ab5a03176ee106d3f0fa90e381da478ddae405918153cca248e682cd0c4a2269
  mkdir -p "$WORK/src/bzip2"
  tar -xzf "$DL/$BZ_TAR" -C "$WORK/src/bzip2" --strip-components=1
  run_logged bzip2-make make -C "$WORK/src/bzip2" CC="$HOST-gcc" AR="$HOST-ar" RANLIB="$HOST-ranlib" \
    CFLAGS="-O2 -D_FILE_OFFSET_BITS=64" libbz2.a
  cp "$WORK/src/bzip2/libbz2.a" "$DEPS/lib/"
  cp "$WORK/src/bzip2/bzlib.h" "$DEPS/include/"

  FF_TAR="ffmpeg-$FFMPEG_VERSION.tar.xz"
  fetch "https://ffmpeg.org/releases/$FF_TAR" "$DL/$FF_TAR"
  mkdir -p "$WORK/src/ffmpeg"
  tar -xJf "$DL/$FF_TAR" -C "$WORK/src/ffmpeg" --strip-components=1
  cd "$WORK/src/ffmpeg"
  # Stejné volby jako pro Linux (build_linux.sh); zlib a iconv (win-iconv) z balíčků MinGW v Debianu, staticky.
  # --extra-libs=-liconv: s --disable-autodetect hledá configure FFmpeg iconv jen v knihovně C (MinGW ho nemá) a -liconv
  # pak sám nepřidá – bez toho skončí linkování chybou „undefined reference to iconv_open“ (mpegts, titulky).
  run_logged ffmpeg-configure ./configure --target-os=mingw32 --arch=x86_64 --cross-prefix="$HOST-" \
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
  grep -q '^#define CONFIG_GPL 0' config.h || fail "FFmpeg for Windows is not an LGPL build"
  cd /
  endgroup
fi

group "build-info.json"
python3 - "$OUT/build-info.json" <<PY
import json, subprocess, sys
def first_line(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.splitlines()[0].strip()
    except Exception:
        return ""
info = {
    "platform": "windows",
    "arch": "x64",
    "debian": "$SUITE",
    "versions": {"handbrake": "$HB_VERSION", "ffmpeg": "$FFMPEG_VERSION", "mkvtoolnix": "$MKVTOOLNIX_VERSION", "7zip": "$SEVENZIP_VERSION"},
    "compiler": first_line(["$HOST-gcc", "--version"]),
    "repackaged": ["HandBrakeCLI.exe", "mkvmerge.exe", "mkvpropedit.exe", "7z.exe", "7z.dll"],
}
json.dump(info, open(sys.argv[1], "w", encoding="utf-8"), indent=2, sort_keys=True)
print(json.dumps(info, indent=2))
PY
ls -la "$BIN"
endgroup
