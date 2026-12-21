# shellcheck shell=bash
# shellcheck disable=SC2034  # proměnné čtou build_linux.sh a build_windows.sh
# ==============================================================================
# HB CLUSTER - SADA NÁSTROJŮ: PEVNĚ DANÉ VERZE (scripts/tools/pins.sh)
# ==============================================================================
# Co se při sestavení stahuje navíc k HandBrake, FFmpeg, MKVToolNix a 7-Zip – vždy přesná verze a její SHA-256.
# Nová verze = změnit verzi i otisk (a tím vznikne nová sada nástrojů). Načítají build_linux.sh a build_windows.sh.

# --- staticx: zabalí program i s knihovnami Debianu do jednoho souboru (sestavuje se ze zdrojů) ---
STATICX_VERSION="0.14.2"
STATICX_URL="https://files.pythonhosted.org/packages/73/47/bd8f50b3aeae7ec294aeeb14607951f8971fb3196064dd547f2c513b31df/staticx-0.14.2.tar.gz"
STATICX_SHA256="bf7d5d35d5777a72b2d4c408eb25f9c61049b28b94a388a012122dba00fffa93"

# --- Rust a cargo-c: jen na překlad knihovny libdovi (Dolby Vision) do HandBrakeCLI pro Linux ---
# Debian obrazů má Rust starší, než libdovi potřebuje. Otisky jsou z oficiálního seznamu vydání Rustu
# (channel-rust-1.97.0.toml). cargo-c musí patřit ke stejné verzi carga: Rust 1.97 = cargo 0.98 = cargo-c 0.10.24.
RUST_VERSION="1.97.0"
RUST_DATE="2026-07-09"
RUST_SHA256_amd64="1cf17e4905b841d4c8e3f76467ac148d55fb3f54bf213c86f0d287a36471d904"
RUST_SHA256_arm64="4c88fe30a748a8853c19f4e8876a64b32005bc4cbcde48e93732d06a430e808a"
CARGO_C_VERSION="0.10.24"
CARGO_C_SHA256_amd64="503a6de066897b810051f2944e4157629c580d0e36219cddb39ad45116d0e8f5"
CARGO_C_SHA256_arm64="d1fac5dbecdc5f4c833e815d6d1717cdb762799e15ccfd122b08e5955a138394"

# --- dav1d: dekodér AV1 pro FFmpeg (bez něj FFmpeg zdroj v AV1 na stroji bez grafiky nepřečte) ---
# Stejný archiv, jaký si při sestavení bere HandBrake (contrib/libdav1d/module.defs).
DAV1D_VERSION="1.5.3"
DAV1D_SHA256="e099f53253f6c247580c554d53a13f1040638f2066edc3c740e4c2f15174ce22"
DAV1D_URL="https://github.com/HandBrake/HandBrake-contribs/releases/download/contribs2/dav1d-1.5.3.tar.bz2"
DAV1D_MIRROR="https://code.videolan.org/videolan/dav1d/-/archive/1.5.3/dav1d-1.5.3.tar.bz2"

# --- Klíč, kterým jsou podepsané balíčky z mkvtoolnix.download (https://mkvtoolnix.download/authenticity.html) ---
MKVTOOLNIX_KEY_FPR="D9199745B0545F2E8197062B0F92290A445B9007"
