# Third-party software

HB Cluster (HB Manager and HB Worker) is released under the [MIT License](LICENSE). It uses, downloads or redistributes the following third-party software. Each component remains the property of its authors and is covered by its own license.

HB Cluster is an independent project. It is **not affiliated with, endorsed by or sponsored by** the HandBrake, FFmpeg, MKVToolNix or 7-Zip projects. All product names and trademarks belong to their respective owners.

## Encoding tools

The encoding tools are built by GitHub Actions in this repository from their unmodified official sources (the Windows HandBrakeCLI, MKVToolNix and 7-Zip are the official releases, repackaged) and published as **tool sets** – the `tools-…` releases of this repository. Every release contains an archive for Linux x86-64, Linux ARM64 and Windows x64 (each with `LICENSES.md` listing the licenses of all included parts), `tools.json` with the SHA-256 of every file, and the **complete corresponding source code** (`hb-tools-…-sources.tar`: the tools, the libraries built into them and the Debian source packages of the libraries packed into the Linux tools). The Manager downloads the tool set from there and hands the tools to the workers **unmodified**. When you include them in the Windows worker package, the package redistributes them as well.

| Tool | Used for | License | Source code |
|---|---|---|---|
| [HandBrake / HandBrakeCLI](https://handbrake.fr/) | video encoding | GPL-2.0 | sources archive of the tool set release; [github.com/HandBrake/HandBrake](https://github.com/HandBrake/HandBrake) |
| [FFmpeg / FFprobe](https://ffmpeg.org/) | analysis, subtitles, audio post-processing | LGPL-2.1+ (own build without GPL and non-free parts; includes the AV1 decoder dav1d, zlib and bzip2, the Windows build also GNU libiconv) | sources archive of the tool set release; [ffmpeg.org/download.html](https://ffmpeg.org/download.html) |
| [MKVToolNix](https://mkvtoolnix.download/) (`mkvmerge`, `mkvpropedit`) | Pre-Mux, track fixes | GPL-2.0 | sources archive of the tool set release; [mkvtoolnix.download/source.html](https://mkvtoolnix.download/source.html) |
| [7-Zip](https://www.7-zip.org/) (`7zz`, `7z.exe`) | unpacking `.iso` images | LGPL-2.1+ with the unRAR restriction; some parts BSD-3-Clause | sources archive of the tool set release; [7-zip.org/download.html](https://www.7-zip.org/download.html) |
| [libdovi](https://github.com/quietvoid/dovi_tool) (part of HandBrakeCLI) | Dolby Vision metadata | MIT; its Rust packages MIT, Apache-2.0 or Zlib | sources archive of the tool set release; [github.com/quietvoid/dovi_tool](https://github.com/quietvoid/dovi_tool) |
| [staticx](https://github.com/JonathonReinhart/staticx) | packs the Linux HandBrakeCLI and MKVToolNix with their libraries into single files (its bootloader is part of these files) | GPL-2.0-only | sources archive of the tool set release; [github.com/JonathonReinhart/staticx](https://github.com/JonathonReinhart/staticx) |

**Docker images** (`hb-manager`, `hb-worker`) are based on Debian (`python:3.11-slim-bookworm`). The Manager image also contains the Debian packages `handbrake-cli`, `ffmpeg`, `mkvtoolnix` and `p7zip-full` – only for its own scanning of discs and `.iso` images until it has the tool set for its platform. The x86-64 worker image also contains `intel-media-va-driver-non-free` (the Intel media driver from Debian's *non-free* section – it includes precompiled graphics kernels that encoding needs) and `libmfx-gen1.2` (the Intel oneVPL GPU runtime) for Intel Quick Sync. The source code of every Debian package is available from [sources.debian.org](https://sources.debian.org/) and [snapshot.debian.org](https://snapshot.debian.org/); the license of each package is listed in `/usr/share/doc/<package>/copyright` inside the image.

## Manager and Linux worker (Python)

| Library | License |
|---|---|
| [Python](https://www.python.org/) | PSF License |
| [FastAPI](https://fastapi.tiangolo.com/) | MIT |
| [Uvicorn](https://www.uvicorn.org/) | BSD-3-Clause |
| [SQLAlchemy](https://www.sqlalchemy.org/) | MIT |
| [Pydantic](https://docs.pydantic.dev/) | MIT |
| [python-multipart](https://github.com/Kludex/python-multipart) | Apache-2.0 |
| [Requests](https://requests.readthedocs.io/) | Apache-2.0 |
| [psutil](https://github.com/giampaolo/psutil) | BSD-3-Clause |
| [smbprotocol](https://github.com/jborean93/smbprotocol) | MIT |
| [py_webauthn](https://github.com/duo-labs/py_webauthn) (passkeys) | BSD-3-Clause |
| [osslsigncode](https://github.com/mtrojnar/osslsigncode) (signs `HBWorker.exe` on Manager) | GPL-3.0 |

Their own dependencies are installed by `pip` from PyPI (or `apt` from Debian) under their respective licenses.

**TrackForge core** in `workers/trackforge_core.zip` (fills the start of the audio in finished films) is an unmodified copy of a part of [TrackForge](https://github.com/maseklab/trackforge), released under the MIT License; the version, the commit and the license text are inside the file.

**Graphics card names** in `workers/gpu_names.json` (the Linux worker shows the model of an Intel, AMD or NVIDIA graphics card by its device ID) come from the [PCI ID Repository](https://pci-ids.ucw.cz/) (`pci.ids`), licensed under GPL-2.0-or-later or BSD-3-Clause; the file is generated by `scripts/gpu_names.py`.

## Windows worker

| Component | License |
|---|---|
| [Python](https://www.python.org/) – installed from python.org only if it is missing | PSF License |
| [Requests](https://requests.readthedocs.io/), [psutil](https://github.com/giampaolo/psutil), [Pillow](https://python-pillow.org/) – installed with `pip` on first start | Apache-2.0, BSD-3-Clause, MIT-CMU (HPND) |
| `HBWorker.exe` launcher – built with [MinGW-w64](https://www.mingw-w64.org/) | MinGW-w64 runtime: ZPL-2.1 / public domain; GCC runtime library exception |

## Web interface

| Library | License |
|---|---|
| [Vue.js](https://vuejs.org/) | MIT |
| [SortableJS](https://sortablejs.github.io/Sortable/) | MIT |
| [Tailwind CSS](https://tailwindcss.com/) (build-time, generated CSS) | MIT |
| [Simple Icons](https://simpleicons.org/) (Intel, AMD, NVIDIA, Arm hardware badges) | CC0-1.0 (trademarks belong to their respective owners) |
| [Heroicons](https://heroicons.com/) and [Tabler Icons](https://tabler.io/icons) (icons in the web interface) | MIT |
| [Inter](https://rsms.me/inter/) and [JetBrains Mono](https://www.jetbrains.com/lp/mono/) (fonts of the web interface, from [Fontsource](https://fontsource.org/), bundled in the Manager with their license files in `static/vendor/fonts/`) | SIL Open Font License 1.1 |

## Build-time only

These tools are used while building the Docker images, the tool sets or bundling web assets. They are not part of what HB Cluster runs or distributes: [Node.js](https://nodejs.org/) (MIT), GitHub Actions, the Debian compilers and build tools, [Rust](https://www.rust-lang.org/) and [cargo-c](https://github.com/lu-zero/cargo-c) (build libdovi for the Linux HandBrakeCLI), [Meson](https://mesonbuild.com/) (Apache-2.0) and [Ninja](https://ninja-build.org/) (Apache-2.0), [SCons](https://scons.org/) (MIT) and [patchelf](https://github.com/NixOS/patchelf) (GPL-3.0+) used by staticx.

## Logo font

The HB Cluster and MasekLab logo files with text use [Inter](https://rsms.me/inter/) by Rasmus Andersson (SIL Open Font License 1.1), converted to outlines.
