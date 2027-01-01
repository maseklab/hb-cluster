<p align="center">
  <img src="docs/brand/hb-cluster-logo.png" alt="HB Cluster" width="140" />
</p>

<h1 align="center">HB Cluster</h1>

<p align="center">
  <b>Distributed HandBrake encoding for your home lab.</b><br/>
  Set up every movie the way you want – in the browser or in HandBrake – and spread the encoding across all your computers.
</p>

<p align="center">
  <a href="https://github.com/maseklab/hb-cluster/actions/workflows/docker-publish.yml"><img src="https://github.com/maseklab/hb-cluster/actions/workflows/docker-publish.yml/badge.svg?branch=main" alt="Build"></a>
  <a href="https://github.com/maseklab/hb-cluster/releases/latest"><img src="docs/badges/release.svg" alt="Latest release"></a>
  <a href="https://github.com/maseklab/hb-cluster/pkgs/container/hb-manager"><img src="docs/badges/docker-manager.svg" alt="Manager Docker image"></a>
  <a href="https://github.com/maseklab/hb-cluster/pkgs/container/hb-worker"><img src="docs/badges/docker-worker.svg" alt="Worker Docker image"></a>
  <a href="docs/workers.md#arm-arm64--beta"><img src="docs/badges/platforms.svg" alt="Platforms: amd64, arm64 (beta)"></a>
  <a href="docs/encoding.md#graphics-card-encoding-beta"><img src="docs/badges/gpu.svg" alt="Graphics cards: NVIDIA, Intel, AMD (beta)"></a>
  <a href="docs/encoding.md#encoding-tools"><img src="docs/badges/tools.svg" alt="Tool versions"></a>
  <a href="LICENSE"><img src="docs/badges/license.svg" alt="MIT License"></a>
  <a href="https://ko-fi.com/maseklab"><img src="docs/badges/kofi.svg" alt="Ko-fi"></a>
</p>

<p align="center">
  <b>English</b> · <a href="README.cs.md">Česky</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="docs/workers.md">Workers</a> ·
  <a href="docs/security.md">Security</a> ·
  <a href="docs/faq.md">FAQ</a>
</p>

<p align="center">
  <img src="docs/screenshots/queue.png" alt="HB Manager – queue with running encodes" width="900" />
</p>

---

## What is HB Cluster?

**HB Cluster** turns your Windows and Linux computers into one HandBrake encoding cluster. You prepare jobs right in the **HB Manager** web interface (beta) – load films and Blu-ray discs from your NAS, check the suggested preset and tracks for each one and send them to the queue – or in the familiar desktop **HandBrake**, whose exported `.json` queue you drop into the Manager. The Manager splits the work across all available machines, watches it, and the finished `.mkv` files end up where they belong.

- 🎯 **Your settings, per title** – nothing is decided by a global rule; every job keeps exactly what you set, in the browser or in HandBrake. A whole folder with one preset works too.
- 🧭 **Prepare jobs in the browser (beta)** – disc titles like in MakeMKV (main film, other cuts, bonuses, TV series episodes), your audio and subtitle languages as rules, H.265 and AV1 presets for *Analog* and *Digital* films, names for Plex, Jellyfin, Emby or Kodi, and a job editor with the options of the HandBrake GUI, including the BM3D, Deband and audio filters of HandBrake 1.12.
- 🖥️ **All your machines at once** – Windows PCs and laptops, Linux servers in Docker, also on ARM such as a Raspberry Pi (beta); your queue is distributed across workers by **weighted slots** (4K = 4, 1080p = 2, SD = 1), with AUTO / ECO / E-core / NIGHT power modes so your desktop stays usable. A new worker measures its speed for two minutes and sets its slots by it. *(Splitting one movie across workers is planned as Turbo mode.)*
- 🗓️ **Smart queue** – the Manager learns how fast each machine really is and plans which film goes where and when, so the whole queue is done sooner. Every waiting film says when it starts and when it will be done; one icon puts it first, last or on a chosen machine, and a sleeping computer can be woken up from the Manager. You can turn it on or only watch the plan.
- 🎮 **Graphics cards too (beta)** – NVIDIA NVENC and Intel Quick Sync on Windows and Linux workers, AMD on Windows. A job goes only to a worker that has tested exactly its encoder, and every card has its own slots – a worker can encode on its CPU and its graphics card at the same time. If a card skips frames while reading the source, the worker notices and encodes the film again with decoding on the processor.
- 🧰 **The same tools on every worker** – HandBrakeCLI, FFmpeg, MKVToolNix and 7-Zip come as one tool set, built from the official sources and tested by GitHub Actions in this repository. The Manager verifies it and hands it out, so the whole cluster encodes with the same versions; new tool versions can come without waiting for the next HB Cluster version.
- 💿 **Blu-ray folders and `.iso` (also images that HandBrake cannot open), HDR and Dolby Vision** – playlist (`.MPLS`) selection and optional Smart Pre-Mux (beta), lossless LPCM, DTS core, forced subtitles that players turn on by themselves, SDH and commentary flags kept, audio that begins late filled so that Plex can transcode the film; after every conversion the worker checks HDR10, HDR10+, Dolby Vision, colors and bit depth against the source.
- 📱 **One place to control it** – queue with time estimates that learn from finished jobs, monitoring of CPU, RAM and graphics cards, live logs, statistics; works on a phone and installs as an app. Five color themes: dark, light, OLED black, graphite and high contrast.
- 🔄 **Updates itself** – Manager and workers update with one click (or automatically); workers finish their current job first.
- 🔒 **Web sign-in & worker approval** – password, passkeys, approval of new workers. Recommended in the first-run wizard (can be turned off for a trusted home LAN), see [Security](docs/security.md).

## How it works

<p align="center"><img src="docs/screenshots/how-it-works.png" alt="How HB Cluster works: HandBrake → HB Manager → Windows and Linux workers; the Manager and the workers access the NAS" width="900"></p>

Workers read the source directly from your NAS (or through the Manager when they cannot see the shared folders), encode on a fast local disk and upload the finished file back.

## How it started

I encode my movies in HandBrake on the CPU, because that gives the best picture quality at the smallest size. I choose the preset, RF value and other settings for each movie separately, depending on how it was shot – a grainy film transfer needs different settings than a crisp digital recording or an animation. Tools that convert a whole library by one rule therefore didn't work for me. CPU encoding is slow, though, and using more computers meant starting HandBrake on each one, splitting queues and checking what had finished where. I wanted a tool that spreads the work with my settings across machines and is controlled from one place. It began as a small personal project and grew into a full cluster. Now I'm sharing it – maybe it will be useful to you too.

<a id="quick-start"></a>
## Quick start (about 5 minutes)

1. **Start the Manager** in Docker (NAS, home server or any Linux machine) – compose below.
2. Open **`http://<server>:8383`** – the 4-step first-run wizard sets the language, web sign-in (recommended, can be turned off for a trusted LAN) and shared folders, helps add your first worker, asks which audio and subtitle languages to keep, and lets you configure Video Processing (HandBrake vs. post-processing).
3. **Add a worker** – in the Manager open **Workers → +** (or step 2 of the wizard): download the pre-configured Windows package, or copy the generated Docker compose for Linux (it can include the lines for an NVIDIA or Intel graphics card).
4. **Add jobs** – in **Prepare** pick films or discs from your Inputs folder, check the suggested settings and click **Add to queue** (beta). Or prepare your movies in desktop **HandBrake**, export the queue as `.json` (Queue window → **Export Queue**) and **drop it anywhere on the Manager page**.
5. Encoding starts – follow it in the **Queue** and in **Monitoring**.

### Manager – `docker-compose.yml`

```yaml
services:
  hb-manager:
    image: ghcr.io/maseklab/hb-manager:latest
    container_name: hb-manager
    restart: unless-stopped
    # Recommended: host network. The Manager then sees the real addresses of your devices
    # (sign-in from the home network, reverse proxy, worker IPs) and Windows workers can find it
    # automatically on the LAN (TCP + UDP 8383). Port 8383 on the host must be free.
    network_mode: host
    # Without host mode, use port mapping instead. Works too, but on some systems
    # (e.g. a NAS like Synology, Docker Desktop, rootless Docker/Podman) the Manager then sees
    # only the Docker gateway instead of your devices: "no sign-in from the home network" and the
    # reverse proxy option stay locked and Linux worker IPs are not shown.
    # ports:
    #   - "8383:8383/tcp"
    #   - "8383:8383/udp"
    environment:
      - TZ=UTC                                     # your timezone, e.g. America/New_York, Europe/London
    volumes:
      - ./data:/data                               # database, settings, logs, tools (NAS/Portainer: absolute path, e.g. /volume1/docker/hb_manager/data:/data)
      - /mnt/nas/inputs:/inputs:ro                 # source videos (read-only)
      - /mnt/nas/outputs:/outputs                  # finished .mkv files
      - /var/run/docker.sock:/var/run/docker.sock  # optional, recommended: Manager-orchestrated 1-click/automatic updates without interrupting running jobs (omit to update manually)
      # - ./watch_dir:/watch_dir                   # optional: folder for automatic .json queue import
    labels:
      - "com.centurylinklabs.watchtower.enable=false"  # updates are handled by HB Manager
```

Then add workers from the Manager – see **[Workers](docs/workers.md)** (Windows package, Linux compose, slots, power modes).

## Screenshots

<p align="center"><img src="docs/screenshots/prepare.png" alt="Prepare – films from the NAS with suggested presets, audio and subtitles" width="900"></p>

<p align="center"><img src="docs/screenshots/plan.png" alt="Smart queue – plan of the whole queue for every computer" width="900"></p>

| Monitoring | Workers | Phone |
|---|---|---|
| <img src="docs/screenshots/monitoring.png" alt="Monitoring" width="420"> | <img src="docs/screenshots/workers.png" alt="Workers" width="420"> | <img src="docs/screenshots/mobile.png" alt="Phone" width="200"> |

<p align="center"><img src="docs/screenshots/themes.png" alt="The same queue in five color themes: dark, light, OLED black, graphite and high contrast" width="900"></p>

<p align="center"><img src="docs/screenshots/demo.gif" alt="Demo: queue with live encoding progress, plan, workers and monitoring (time-lapse)" width="900"></p>

<sub>Screenshots show a demo cluster with the open movies of the <a href="https://studio.blender.org/films/">Blender Studio</a> (CC BY) and classics in the public domain; the animation is sped up.</sub>

## Requirements

| Part | Runs on | Notes |
|---|---|---|
| **HB Manager** | Docker on Linux (amd64; arm64 in **beta**) – NAS, home server, PC, Raspberry Pi | Tested on Debian and Synology DSM. Recommended `network_mode: host`. Downloads the tool set from GitHub (without internet, upload it in **Settings → Tools** (*Advanced options*)). |
| **Linux worker** | Docker on Linux (amd64; arm64 in **beta**) | Compose is generated by the Manager. The encoding tools come from the Manager. Graphics card encoding (beta): NVIDIA, Intel (x86-64) – see [Graphics card](docs/workers.md#graphics-card-beta) and [ARM (beta)](docs/workers.md#arm-arm64--beta). |
| **Windows worker** | Windows 10 / 11 (x64) | Portable package from the Manager; the encoding tools come from the Manager. Python is installed automatically on first start, only if it is missing. Graphics card encoding (beta): NVIDIA, Intel, AMD. |
| **Browser** | Current Chrome, Edge, Firefox, Safari – desktop or phone | Can be installed as an app (PWA). |

## Documentation

- **[Encoding & features](docs/encoding.md)** – Prepare, weighted slots, CPU `.mkv` pipeline, languages, H.265 or AV1, graphics card encoding (beta), Blu-ray / ISO, Pre-Mux, HDR and Dolby Vision, HTTP relay, storage guard, tool sets, time estimates.
- **[Workers](docs/workers.md)** – Windows and Linux installation, graphics cards, ARM, startup and power modes, updates.
- **[Security & remote access](docs/security.md)** – web sign-in, passkeys, worker approval, HTTPS, reverse proxy, host mode.
- **[FAQ & troubleshooting](docs/faq.md)**
- **[Changelog](CHANGELOG.md)**

## Privacy

HB Cluster has **no telemetry**. The Manager connects only to GitHub (update checks, Docker images, tool sets with the encoding tools). Workers talk only to your Manager; a Windows worker also installs Python from winget or python.org if it is missing.

## Roadmap

- **Prepare out of beta** – after more discs and films have gone through it; also Smart Pre-Mux.
- **Presets from the picture** – suggest *Analog* or *Digital* from the film itself (grain, noise), not only from its year.
- **Recommended graphics card slots** – from a short test, as CPU slots already are; your own values stay.
- **TrueNAS and Unraid** – tested installation and ready-made templates.
- **Turbo mode** – split one long movie into segments, encode them on all workers at once and join them.
- **ARM** – leave beta after more testing on real devices (Raspberry Pi, ARM NAS).

## Support

If HB Cluster saves you time, you can buy me a coffee (or an evening beer):

[![Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/maseklab)

Found a bug or have an idea? Open an [issue](https://github.com/maseklab/hb-cluster/issues). Security problems please report privately – see [SECURITY.md](SECURITY.md).

## License & third-party tools

**HB Cluster** (HB Manager & HB Worker) is released under the **[MIT License](LICENSE)** – © 2026 MasekLab / Petr Mašek.

The software is provided **"as is"**, without warranty of any kind. Use it at your own risk; always check the encoded files before deleting the originals. The author is not liable for data loss, damaged files or hardware wear caused by long, heavy encoding load.

HB Cluster is an independent orchestration tool. The third-party encoding tools are built from their unmodified official sources by GitHub Actions in this repository and published as tool sets (`tools-…` releases, together with the complete source code); the Manager downloads them from there. They remain the property of their authors and are covered by their own licenses:

- [HandBrake / HandBrakeCLI](https://handbrake.fr/) – GPL-2.0
- [FFmpeg / FFprobe](https://ffmpeg.org/) – LGPL-2.1+ (own build without GPL parts)
- [MKVToolNix](https://mkvtoolnix.download/) (`mkvmerge`, `mkvpropedit`) – GPL-2.0
- [7-Zip](https://www.7-zip.org/) (`7z`, `7zz`) – LGPL-2.1+ / BSD-3-Clause
- Web interface: [Vue.js](https://vuejs.org/), [SortableJS](https://sortablejs.github.io/Sortable/), [Tailwind CSS](https://tailwindcss.com/) – MIT
- Python and its libraries (FastAPI, Uvicorn, SQLAlchemy, Pydantic, Requests, psutil, Pillow, smbprotocol, py_webauthn …) – PSF / MIT / BSD / Apache-2.0; the Windows worker installs the official [Python for Windows](https://www.python.org/) (PSF License)
- Docker images are based on Debian (`python:3.11-slim-bookworm`); the source code of every included Debian package is available from [sources.debian.org](https://sources.debian.org/)

The full list with license names and links to the source code is in **[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)**.

HB Cluster is not affiliated with, endorsed by or sponsored by the HandBrake, FFmpeg, MKVToolNix or 7-Zip projects. All product names and trademarks belong to their respective owners.

---

<sub>**How it's made:** HB Cluster is a one-person hobby project. It was developed with heavy help from AI coding assistants (Claude, Gemini) and has been tested for months on my own cluster of Windows and Linux machines, encoding hundreds of films. I review, test and maintain every release myself.</sub>
