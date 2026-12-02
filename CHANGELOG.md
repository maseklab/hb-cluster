# Changelog
All notable changes to HB Cluster (HB Manager and HB Workers) are documented in this file. The format is based on Keep a Changelog and the project uses Semantic Versioning.

## [2.14.0] - Unreleased
### Added
- **Graphics card encoding (beta, Windows workers):** jobs you prepare in HandBrake with a graphics card encoder – NVIDIA NVENC, Intel Quick Sync or AMD – now run in the cluster too. Such a job goes only to a worker that has tested exactly that encoder; it never switches to another encoder or to the CPU, and CPU jobs below it in the queue are not held up. The job is converted the same way as the HandBrake GUI does it, including two HandBrake preferences that the exported queue does not contain (*decode the source on the graphics card* and *Intel QSV Low Power mode*, both on by default) – set them in Settings → Video Processing as in your HandBrake. Linux workers do not encode on graphics cards yet (their HandBrakeCLI is built without it); this is planned for the next version.
- **Graphics card test on every worker:** a worker finds its NVIDIA, Intel and AMD graphics and briefly tries each graphics card encoder its HandBrakeCLI offers (a 2-second test video). The worker card shows the cards, the encoders that work and those that do not (hover for the reason), and a *Test again* button, for example after a driver update. The test repeats by itself when HandBrakeCLI, the graphics card or its driver changes, and never runs while a job is using the card. When HandBrake itself fails with a graphics card encoder, the worker gets no jobs for that encoder until it has tested it again – it does so by itself as soon as the card is free (at most 30 minutes; *Test again* ends the pause right away). Other failures do not pause the encoder: copying the source, saving the result, the output check, or a job that fails on two workers (then the job is at fault, not the encoder). On Linux the row also shows a graphics card the container cannot use. The Manager log notes when a worker gains or loses a graphics card encoder.
- **Graphics card slots:** graphics card jobs do not take the worker's CPU slots – every graphics card has its own slots, set separately for each card in the *Graphics* part of the worker card (default 1 job per card; 0 = that card takes no jobs). A worker with NVIDIA and Intel graphics can encode on both cards and on the CPU at the same time; the worker's header shows how many graphics card jobs are running. The worker's *Resolution* setting and the 4-slot rule for 4K apply to CPU encoding only: a graphics card job of any resolution can go to any worker that tested its encoder.
- **Where each job runs:** every job shows a *CPU*, *NVIDIA*, *Intel* or *AMD* badge (hover it for the exact encoder, click it to filter), and the filter panel can show only jobs for one kind of hardware. While no worker can take it, a job says why: *No worker for …* when no worker has tested the encoder, otherwise which worker it waits for and what stops it (asleep, offline, job intake off, 0 graphics card slots, encoder paused, waiting to update). The quality badge shows the right scale for each encoder (RF, CQ, ICQ).
- **Graphics card load in Monitoring:** next to CPU and RAM, each worker card shows the load of every graphics card – how busy the whole card is (its busiest part, as in Windows Task Manager) and how much of it HB Cluster jobs use – as a bar and a 5-minute graph; hover it for the video encoder load and video memory. Windows workers measure NVIDIA, Intel and AMD; Linux workers measure NVIDIA (`nvidia-smi`) and AMD, and for Intel only the share of HB Cluster jobs (the total load cannot be read inside a container without extra permissions). Every job in *Now encoding* shows where it runs – *CPU*, *NVIDIA*, *Intel* or *AMD* – and its encoder.
- **Estimate for every waiting job:** a waiting job shows its estimated encoding time (≈); the tooltip says on which worker it will probably run, how many similar finished jobs the estimate is based on and when the job should start. A dashed badge means a rough estimate. Monitoring shows how accurate the estimates have been. A worker that is waiting to update counts only after it finishes its running jobs and updates.

### Changed
- **Time estimates learn from finished jobs:** every finished job records how fast the worker really encoded it (the encoding itself, without copying and pauses). Estimates use the most similar finished jobs on that worker – same encoder, encoder preset, filters, resolution, RF and power mode – and count with jobs running at the same time. Jobs slowed down by the network or a disk count very little. A worker that has not encoded a similar job yet is estimated from the other workers (adjusted by how fast it is compared with them); default values are used only without any data. After the update, the finished jobs already in the history are used as a starting point. Graphics card and CPU speeds are never mixed.
- **The queue knows how long a partial job is:** a job that encodes only part of a film shows that length (for example *00h 05m of 01h 35m*), and the time estimate counts only that part.
- **A job that encodes only part of a film never copies the whole film:** with *Copy source to local disk* on, a job limited to seconds, frames or some chapters reads just that part from the shared folder instead of copying the whole source first.
- **Clearer worker card:** the settings are in two parts. *CPU* shows the CPU and memory load (moved there from the card's header) and holds the CPU slots, *Resolution*, power mode and *Prefer 4K* (the core selection appears there when you choose CUSTOM); *Graphics* lists every graphics card with its load, its video memory (cards with their own memory), its own slots and tested encoders. A badge shows the manufacturer of the processor and of each card, and the card header shows CPU and graphics card slots with their icons. Hover *Power mode* to see what each mode does. A Linux worker explains that it does not encode on graphics cards yet (no need to pass the graphics card into its container) instead of showing a warning.
- **Clearer local disk settings of a worker:** *Use local disk* is now *Output to local disk first* (the finished video is written to the worker first and copied to Outputs at the end) and *Local Staging* is *Copy source to local disk*, both with a short explanation. When Smart Pre-Mux is on, a worker without *Output to local disk first* shows that it will not use Pre-Mux.
- **Live Logs keep their history** after a Manager restart or update: the Manager now also stores worker logs in its data folder and shows the last lines again after it starts.
- **One timeline in Live Logs:** times from the Manager (a container without `TZ` runs in UTC) and from the workers are shown in your browser's time zone, so lines from all sources are in the right order – on the screen and in the downloaded log file.
- **A failed job is retried on another worker first:** when a job fails on a worker, another worker that can encode it gets it first; the same worker takes it again only when no other one is available or after 15 minutes. After a failed output check the job gets at most one more attempt, always on another worker – on the same computer it would fail the same way. Without another worker it stops with an error right away and the error says why.
- **Deleted jobs are written to the Manager log**, so the log shows why a job disappeared from the queue.

### Fixed
- **Job numbers are never reused:** after you deleted the last jobs in the queue and imported new ones, the new jobs got the same numbers. A worker that was offline at that moment could then attach its finished file of a deleted job to a new job, or finish its interrupted encode as the new job – the new film was never encoded and the queue showed a wrong file. The Manager converts its job table once when it starts (after a database backup); job numbers jump by 1000 once.
- **Partial jobs by chapters:** a job for chapters 1 to N of a film (for example the first episode on a TV series disc) could be treated by the worker as the whole film when the queue from HandBrake did not include the title details – the output check then failed the job on every attempt, and with *Copy source to local disk* on the worker first copied the whole film. The worker now gets the length of the part from the Manager, and the output check compares the encode with that length (before, partial jobs were not checked for length at all).
- **Speed statistics of partial jobs:** a finished job that encoded only part of a film was counted as the whole film, so its speed (fps) came out many times higher. New jobs are counted correctly and the existing statistics are corrected automatically when the Manager starts.
- **Queue estimate for 4K films encoded to 1080p:** such a job takes 2 slots, as the Manager counts it; the estimate counted it as 4K (4 slots) and left out workers with 2 slots.
- **No new job for a worker that is waiting to update:** while it finishes its running jobs before the update, the Manager no longer assigns it another job – the worker would not start it and the job stayed assigned until it was returned to the queue.
- **Shift-click selects a range in Completed too:** as in the queue, Shift + click on a checkbox selects (or clears) every job between it and the last one you clicked.
- **Long windows keep their close button:** in *Add worker*, job details and duplicates the header with ✕ stays at the top while you scroll.
- **Header buttons:** after you turn job intake off or pause running jobs, the button no longer keeps its label open over the page; the amber button shows the state and the label appears on hover.
- **Video encoder from the queue is never replaced:** a queue that names the video encoder only by its display name (without the short name) was converted with HandBrake's default encoder instead.

## [2.13.0] - 2026-12-01
### Added
- **ARM (arm64) support is in beta.** The Manager and the Linux worker run on 64-bit ARM (Raspberry Pi 4 / 5, ARM NAS); see [Workers → ARM](docs/workers.md#arm-arm64--beta). 32-bit ARM is not supported.
- **ARM (arm64) support, part 1 – workers and tools:** workers report their processor architecture, and the Workers tab shows an *ARM64* badge on ARM workers together with their board and cores (for example *Raspberry Pi 5 Model B (4× Cortex-A76)*). ARM workers get their own set of central tools (HandBrakeCLI, FFmpeg, MKVToolNix, 7-Zip): an ARM worker in your cluster builds it automatically, and the x86 tools are never touched – an ARM worker can no longer replace them with versions your x86 workers cannot run. Settings → Tools shows the ARM builder; *build all* builds the x86 tools first and the ARM set right after. A Manager running on ARM uses the ARM set for its own work (disc scans, FFprobe, 7-Zip).
- **ARM (arm64) support, part 2 – Docker images:** `ghcr.io/maseklab/hb-manager` and `ghcr.io/maseklab/hb-worker` are now published for both x86-64 and ARM64 under the same tags (`:dev`, `:latest`, version); Docker picks the right one on each device, nothing changes in your compose files – so the Manager itself can now run on a Raspberry Pi or an ARM NAS too. The ARM worker image leaves out the Windows launcher build tools, so it is smaller. Both architectures are built natively (no emulation), and every development build is tested automatically on a real ARM machine: Manager and worker start, the ARM tools are built (including HandBrakeCLI) and a short test video is encoded.

### Changed
- **Windows tools are ready in advance:** when no x86 Linux worker is online to build them (for example a cluster with only ARM workers), the Manager downloads the Windows tools by itself right away instead of reporting them as missing, so the first Windows worker can start immediately.
- **No needless re-downloads:** when the Manager downloads Windows tools, other workers no longer delete and re-download all their own tools – they only fetch what actually changed. A full re-download still happens after *Force complete reinstall*.
- **ARM workers encode with the same HandBrake as the rest of the cluster:** a new ARM worker gets no films until HandBrakeCLI is built for ARM, so it never encodes with the older HandBrake from its system packages (the result could differ from your other workers). The Workers tab shows *Waiting for tools* meanwhile. It waits only while a build for ARM is running or about to start, and at most 1 hour; if the build fails or is cancelled, the worker starts with its own tools right away.
- **Tools overview for ARM:** Monitoring → Tools shows the ARM64 tool set next to the x86 and Windows sets; the x86 Linux set is greyed out when no x86 Linux worker is in the cluster (it is not needed). The tool cards in Settings → Tools show the ARM64 version too, and *Upload a tool manually* offers the ARM64 set.
- **Build that can never start is cancelled:** a tool build waiting for a worker of a certain architecture (for example an ARM device switched off right after it joined) is cancelled after 10 minutes with a clear message, instead of blocking all further builds and updates.
- **Safer releases:** Docker images are published only when all four images (Manager and worker, x86-64 and ARM64) are built and tested; until then no tag moves. Releases are never cancelled halfway by a newer push.

### Fixed
- **Uploaded tools must match their set:** the Manager now refuses an uploaded tool that does not fit the set (an ARM program in the x86 set, a Linux program in the Windows set and so on), both from builder workers and from manual upload.
- **The Manager no longer uses a central tool it cannot run:** it tries each central tool once (again after every change) and falls back to its own built-in one when the tool does not run on it.
- **Button labels no longer stay shown without the mouse:** after the page changed under a resting mouse (for example after deleting a worker), a button label in the header could stay visible until you hovered it again.

## [2.12.3] - 2026-11-30
### Important
- **"Start before sign-in" on Windows workers is temporarily switched off.** It ran as a Windows scheduled task of the "S4U" type, and Windows has a known bug that deletes saved passwords while such a task exists: apps and browsers sign you out, and mapped network drives stop reconnecting after a restart. Workers that used it switch to "After sign-in" on their own after updating and remove the task (Windows asks for permission once). If you used this mode, sign in to your apps again and re-save your network drive password once; after that it stays. The mode will come back when there is a safe replacement.

### Fixed
- **Button labels:** no thin dividing line between the label and a pulsing button (for example the red *Stop?* confirmation or a paused job's *Resume*). While a confirmation is waiting, hovering a neighbouring button no longer draws its label over the confirmation: the confirmation steps aside and comes back when you move away.
- **Windows worker icon:** no orange warning on the taskbar for a while after start-up or an update. The first storage check often runs before Windows finishes the network connection; a short delay and the HTTP relay fallback no longer count as a problem.
- **HTTP relay is not an error:** a Windows worker that works through the Manager's HTTP relay (relay switched on, no NAS folders set, or chosen by the Manager) now shows a blue "Online (HTTP Relay)" state without a warning icon. Orange stays only for NAS folders that are set but cannot be reached.
- **Windows taskbar icon follows the state again:** the large taskbar icon now always shows the HB Worker logo, and the state appears as a small badge in its corner (like unread counts in other apps): orange or red `!` for a problem, green with the number of running jobs (for example `2` for two parallel encodes), an amber pause sign when you pause the running encode. Turning off job intake no longer looks like a pause: running encodes stay green (the tooltip says intake is off), and the amber pause sign appears only once nothing is running. No badge when the worker is idle. Windows 11 often ignored changes of the whole icon, so it could stay orange after the connection had recovered.
- **Windows worker and your own network drives:** when you have drives mapped to the same NAS with a different account, the worker no longer blocks them after Windows sign-in. It connects to the NAS under another name (its IP address, or the NAS name found in the network) and never disconnects your own connections. If no other name is found, the log says exactly what to change.

## [2.12.2] - 2026-11-30
### Changed
- **Setup wizard, step 3 (Video processing):** two simple choices instead of a long comparison: *Recommended* (as before) or *Exactly like HandBrake* (all extras off, the output matches desktop HandBrake). The detailed options are still there under *Show details*. Settings → Video Processing has the same quick switch, including *Revert to HandBrake behavior*.
- **NAS paths on Windows:** a missing `\\` at the start of a folder path is added automatically (`NAS\Video` → `\\NAS\Video`, also `//NAS/Video` and `smb://NAS/Video`), with a short format hint next to the fields.
- **Button labels:** pressing a button with its label shown lights up the whole shape at once, and the label above the button now also appears when Windows animations are off (for example over Remote Desktop) instead of the text sliding out sideways.

### Fixed
- **Windows worker icon:** the large taskbar icon could stay on a red `[!]` although everything was fine (for example after an update). A short storage check after start-up now shows an orange warning, like the status line in the window, instead of a red error.
- **FAQ:** how to keep your own mapped network drives working when they point to the same NAS as HB Cluster (Windows error 85 / 1219).

## [2.12.1] - 2026-11-27
### Changed
- **First-run wizard security:** Web sign-in and worker approval are now recommended and enabled by default in Step 1 of the onboarding wizard, with a single toggle to turn them off for a trusted home LAN (and still configurable anytime in Settings → Security).
- **Documentation & repository:** Local SVG README badges, clarified queue distribution vs. planned Turbo mode, clarified that `/var/run/docker.sock` is optional (recommended for zero-interruption self-updates), enabled GitHub Sponsors, and added structured GitHub issue templates.

## [2.12.0] - 2026-11-26
The biggest update since 2.11: optional web sign-in with worker approval, safe self-updates with automatic rollback, a Windows worker that starts before you sign in to Windows, and a reworked web interface for desktop and mobile.

### Highlights
- **Web sign-in (optional):** password, remembered devices and passkeys (fingerprint or face over HTTPS), optional access without sign-in from your home network, and support for reverse proxies and Cloudflare Tunnel.
- **Worker approval:** a new worker gets no jobs, settings or SMB credentials until you approve it. The setup wizard can pre-approve a new worker with a one-time code, and you can open a 15-minute window that approves new workers automatically.
- **Workers stay with their Manager:** every worker binds to its Manager and ignores any other Manager, including a spoofed one on the network.
- **Safe updates:** every update is checked with SHA-256, the new version is test-started first and the previous version comes back automatically if it fails. Each worker has an "Update now" button and waits longer after repeated failed attempts.
- **Windows worker before sign-in:** starts right after the PC boots, under your own Windows account, without a stored Windows password and without administrator rights.
- **New setup wizard in 4 steps:** language and shared folders, first worker, video processing options and optional web sign-in.

### Video processing
- **DTS-HD MA and DTS core:** a new option keeps only the DTS-HD MA track when the same language also has a separate DTS core track (Plex extracts the core on the fly when needed).
- **Burned-in subtitles:** HB Cluster can follow HandBrake's burn-in choice or keep all subtitles as separate tracks.
- **Smart Pre-Mux (BETA):** more reliable playlist detection on BDMV folders and ISO images, correct pairing of several tracks in the same language, and an automatic fallback to a direct encode when Pre-Mux fails.
- **Safer post-processing:** subtitles are never removed when FFmpeg cannot read them, an unreadable output fails the stream check instead of passing it, and MP4 / M4V outputs skip Matroska-only steps.
- HandBrake settings are passed through much more faithfully: multi-pass encoding, padding, Bwdif / Decomb / Comb Detect presets, custom denoise/sharpen/deblock/detelecine, Foreign Audio Scan, external SRT/SSA subtitles, audio sample rates/mixdowns/quality, WebM/MOV outputs, and queue breakpoints.
- Audio exactly as in HandBrake: "Auto Passthru" copies only the codecs ticked in HandBrake, and a passthru track that cannot be copied from its source is encoded with the fallback encoder instead of being dropped.

### Web interface
- Redesigned queue, completed jobs, workers, monitoring and settings, with tips shown once.
- Mobile layout with bottom navigation, working Back button and gesture, and "Add to Home Screen" support.
- Two-click confirmation for every action that cannot be undone, plus keyboard and screen-reader support.
- Duplicate detection in the queue, import of several queue files at once, database backups and faster history.
- All web libraries are bundled with the Manager, so the web interface works without internet access.

### Reliability and performance
- Stays smooth with more than 1,000 jobs in the queue.
- Finished or almost finished work is no longer lost after an outage, a cancelled job stays cancelled, and a late error report can no longer send a finished movie back to the queue.
- Existing output files are never overwritten and the Manager never writes into the Inputs folder.
- The Linux worker reconnects by itself after Docker restarts and respects Docker CPU limits (`--cpus`).
- **One installation per worker:** a second copy of the Windows worker offers to open the existing one, and uninstalling an old copy leaves the autostart and shortcuts of the new one alone. Two Linux containers can no longer share one data folder, and the Manager warns when two installations report under the same worker name.
- After a self-update, Docker Compose, Arcane and Portainer see the new image of the container again (they used to show a bare `sha256` instead of the version).
- After an update the Windows worker window comes back as it was – in the tray, minimized or open – instead of always opening.
- Workers connected through Cloudflare Tunnel or WARP no longer fill the Manager log with address changes.
- The write test in the Outputs folder no longer leaves `.hb_storage_test_*.tmp` files behind; old leftovers are removed automatically.
- The Manager uses its mounted data folder whether it is mounted at `/data` or `/app/data`, and warns in the log when the data folder is not a Docker volume (the database would be lost with the next update).

### Upgrade notes (from 2.11)
- Keep `/var/run/docker.sock` mounted on the Manager and on Linux workers: it enables one-click and automatic updates that never interrupt running jobs.
- Files in the Manager's `/data` folder now have strict permissions, and secrets are readable only by the Manager.
- Linux workers on 2.11 update automatically (through `docker.sock`) and bind to your Manager after the update.
- Windows workers on 2.11 cannot update themselves to 2.12: uninstall them once (`Uninstall_Worker.bat`) and install the new package from **Workers → +**.
- If you installed a Windows worker with version 2.11.3 to 2.11.4L, remove the old "MasekLab HB Cluster" certificate from Trusted Root Certification Authorities and Trusted Publishers (run `certmgr.msc`). The current version does not need it.

## [2.11.4] - 2026-11-16
Summary of the 2.11 series (2.11.0 to 2.11.4).

### Added
- **Two Docker images:** separate `hb-manager` and `hb-worker` images on GHCR with release channels `:latest` and `:dev`.
- **Cluster updates in two phases:** the Manager updates first and workers follow once their running jobs finish. Containers update themselves through `docker.sock`.
- **Add Worker wizard:** a ready-to-run Windows package or a Docker Compose file for Linux, with shared folders and SMB credentials taken from the Manager.
- **Windows worker package:** a clean folder layout, a small native launcher `HBWorker.exe`, a first-run wizard, desktop and Start menu shortcuts and an uninstaller.
- **Windows worker settings from the web:** autostart mode and shortcuts.
- **CPU control:** custom cores and threads (P-cores, E-cores, SMT), separate ECO and HYBRID ECO power modes and weighted job slots by resolution.
- **Linux workers:** one `/data` folder for everything, with automatic migration of older layouts.
- **Central tools** (HandBrakeCLI, FFmpeg, MKVToolNix, 7-Zip) stored on the Manager and built automatically, plus a real SMB connection test.
- New README, logos and commented Docker Compose examples.

### Fixed
- Lossless DTS core extraction and audio track pairing for Blu-ray ISO images with Smart Pre-Mux.
- Self-updates of Windows workers, recovery of jobs waiting for disk space or being copied, and no false "online" state when the NAS or VPN is down.
- Container detection on Synology (cgroup v2), a shutdown deadlock in the Linux worker and several race conditions in workers.
- Windows taskbar icon, sharp display across monitors with different scaling and CPU spikes while an update was postponed.

## [2.10.8] - 2026-11-10
### Added
- **Full `locales.js` Unification & OTA Worker Distribution:** Migrated all 267 remaining backend/worker strings (`manager_core.py`, `main.py`, `worker_core.py`, `worker.pyw`, `worker_linux.py`) and frontend notifications (`app.js`) into `locales.js` (525 keys across `en` and `cs`). Workers now download, verify, and store `locales.js` locally on disk during initial bootstrap and transactional OTA updates (`verify_and_stage_two_file_update`), allowing instant offline translation loading before network connection is established.
- **Sub-Version OTA Testing Support (`2.10.8-A`, `2.10.8-B`):** Extended version synchronization, regex stamping, and OTA update comparisons to support alphanumeric sub-version suffixes (`-A`, `-B`, etc.) for rapid iterative testing while keeping release notes consolidated under the base version.
- **Header Quick-Navigation Shortcuts:** Clicking the **HB Cluster Manager** title in the top header jumps directly to the *Queue* tab, and clicking the version badge (`v2.10.8`) opens the *Changelog* tab.
- **Video Stream Size & File Size Hover Tooltips (`videoStreamSizeTooltip`, `fileSizeTooltip`):** Hovering over the video bitrate badge or `%` savings badge in *Completed Jobs*, *Queue*, or *Global Search* displays the exact original vs. encoded video stream size in GB/TB alongside bitrates and stream-level storage savings; hovering over the file size badge displays original vs. encoded container size and total disk space saved.

### Fixed
- **Watchdog Queue Import Cleanup (`process_watchdog_file`):** Fixed an issue where `queue*.json` files placed in `/watch_dir` were not removed or archived after import, which could cause `poll_directory()` to re-import completed jobs. Processed files are now deleted (or renamed to `.imported` / `.error` on read-only mounts).
- **Cluster Intake Gate Log Messages (`api_v2_cluster_action`):** Fixed swapped `PAUSED` and `RESUMED` log entries when toggling job intake across all workers.
- **Database Models & GitHub OTA Coverage (`models.py`, `database.py`, `perform_github_self_update`):** Added `Job.is_paused` statically to `models.py`, added `HB_DATA_DIR` fallback support in `database.py`, included `models.py`, `database.py`, and `repair_premux_movies.py` in GitHub OTA self-updates, and stripped JS `//` comments before `ast.literal_eval()` when parsing `locales.js`.
- **Linux Binary Builder Container Cleanup (`process_system_build_job_thread`):** Added automatic cleanup of `/tmp/hb_staticx_venv` and `apt-get clean` / `/var/lib/apt/lists` in the `finally` block after compiling binaries.
- **Accurate Stream Bitrate Probing (`probe_media_bitrates`):** Added fallback calculation from MKV stream tags (`NUMBER_OF_BYTES` / `DURATION`) and codec-aware audio bitrate estimation for lossless/untagged audio tracks (`TrueHD`, `DTS-HD MA`, `FLAC`, `E-AC-3`, `PCM`) so container bitrate subtraction never inflates source video bitrate.
- **Smart Pre-Mux Multi-Track Audio Matching (`match_premux_audio_stream`):** Added `(hb_track, mode)` tracking so multiple audio tracks of the same language and channel layout (e.g., main track + commentary) bind to distinct streams in `premux_source.mkv` while still allowing dual passthrough + `AC3` compatibility encodes from a single lossless source track.
- **Exact Track Order & Language Preservation for LPCM 1:1 Passthrough (`build_postproc_ffmpeg_cmd`):** LPCM/PCM tracks muxed in post-processing now interleave at their exact original HandBrake queue position (`hb_audio_idx`) instead of being appended at the end, preserving language tags, track titles, chapter markers (`-map_chapters 0`), and `verify_output_stream_contract` ordering, including when combined with Smart Pre-Mux.
- **Restored Rich Worker Cards in Sidebar Mode:** Fixed the sidebar worker panel (`workersPlacementMode === 'sidebar'`) so it displays the full interactive worker cards (status dot, active/paused/idle badges, intake toggle, pause/resume button, and quick `All` filter reset) stacked vertically, matching the header worker bubbles.
- **Restored Settings UI Controls & Live Path Preview:** Restored the Left/Right sidebar position selector (`⬅ Left` / `Right ➡`), live output path preview (`ineffectiveExamplePath`) under *Ineffective Compression Detection*, and section descriptions from `v2.8.1`.
- **Streamlined Header Intake Button Label:** Removed redundant `(Gate Open)` / `(Gate Closed)` suffix from the header intake control button.
- **Persistent Worker Intake & Settings Across Updates/Restarts (`load_manager_config`, `save_manager_config`, `worker.pyw`):** Prioritized `/data/manager_config.json` over `/app/manager_config.json` so copying update files into `/app` never resets `smart_premux` or other user settings. Added automatic backup/restore of all worker policies (`is_enabled`, `power_mode`, `max_slots`, etc.) and `maintenance_mode` in `/data/manager_config.json`, plus local `accept_jobs` persistence and `pending_accept_override` synchronization in `worker.pyw`.
- **Outer Side-Docked Sidebar & Responsive Completed Jobs Layout (`index.html`):** Docked the worker sidebar in the outer side gutter (`max-w-[2160px]`) so `<main>` keeps its full `1600px` centered width on wide monitors. Redesigned the *Completed Jobs* list to dynamically reflow and stack metadata on narrower windows/monitors without clipping the right-hand action buttons or wrapping bitrate pills.
- **3-Row `Bitrate & Size` Display with File Icon & Separate `%` Badges (`index.html`):** Standardized the *Bitrate & Size* column into three distinct rows: (1) Video stream bitrate (`🎞 Mb/s → Mb/s`) + separate `%` badge, (2) File size (`📄 GB → GB`) + separate `%` badge, and (3) technical/status badges (`MKV Stats`, `LPCM 1:1`, `Pre-Mux OK/OFF`, subtitle status) on the third line.

## [2.10.7] - 2026-11-08
### Added
- **Unified Single-Source Localization (`/api/locales` & `locales.js`):** Consolidated all UI and worker translations into a single dictionary, eliminating duplicate bilingual strings across Python scripts.
- **3-Island Navigation & Expandable Header Controls:** Renamed the main tab to *Queue*. Both header action buttons (*Pause Running Encodes* and *Job Intake Gate*) now use compact monochrome vector icons that change color by state and smoothly expand with text labels on hover.
- **3-State Central Tool Manager Button & Relocated Clean Reinstall:** The main tool build button now accurately reflects three states: *All Tools Up to Date ✓*, *Update Outdated / Missing Tools*, and *Waiting for Workers to Finish Active Jobs to Sync*. Moved the *Force Complete Reinstall of All Tools* button into the *Expert Settings* section.
- **Direct Pause Button in Windows Worker GUI (`worker.pyw`):** Added a live *Pause / Resume* button directly inside the Windows Worker window and System Tray menu to freeze/unfreeze `HandBrakeCLI` in RAM without opening the web UI.

### Fixed
- **Strict AMD/Intel Multi-Core `ECO` Mode Enforcement (22/24 Threads):** Fixed an issue where `x265` / `HandBrakeCLI` ignored initial process affinity on high-core-count AMD CPUs. `ECO` mode now continuously enforces the `(cores - 2)` bitmask (`0x3FFFFF` on 24-thread CPUs) across the entire process tree (including `staticx` child PIDs on Linux and all worker handles on Windows) and injects `pools=N-2` when starting in `ECO` mode.
- **Enhanced Laptop Wake-Lock & Instant Reconnect (laptop workers):** Added `ES_AWAYMODE_REQUIRED` execution state flags and immediate heartbeat recovery after Windows sleep/wake events.
- **Codebase Optimization & Refactoring:** Streamlined database session handling, JSON payload parsing, and header manifests across `manager_core.py`, `main.py`, `worker_core.py`, and frontend assets while preserving 100% of existing features.

## [2.10.6] - 2026-11-07
### Added
- **3-Island Navigation Bar:** Grouped navigation tabs into *Video Jobs* (`Queue`, `Completed`, `Queue Import`), *Compute Nodes* (`Workers`, `Monitoring`), and *System* (`Live Logs`, `Settings`, `Changelog`).
- **Global Search Across Queue & Completed Jobs:** The top search bar now filters both the active/waiting queue and completed job history simultaneously, showing live match counters (`Queue: X | Completed: Y`) and an inline *Found in Completed Jobs* section.
- **Interactive Per-Tool Update Cards & Auto-Update Toggle (`auto_update_binaries`):** Added 4 dedicated tool cards (`HandBrakeCLI`, `MKVToolNix`, `FFmpeg & FFprobe`, `7-Zip`) showing installed vs. online versions with amber update highlights.

### Fixed
- **Smart Differential Tool Updates (`get_outdated_or_missing_build_targets`):** Updating tools now compiles/downloads only the specific outdated or missing binaries instead of rebuilding all tools.
- **Fixed `7-Zip` (`sevenzip_latest`) version forwarding** in system build tasks.

## [2.10.5] - 2026-11-05
### Added
- **Live Running-Job Freeze / Unfreeze (`⏸/▶` in RAM) & Local Temp Disk Guard (`check_live_pause_and_disk_guard`):** Individual and cluster-wide pause/resume of running `HandBrakeCLI` processes via `NtSuspendProcess` (Windows) and `SIGSTOP` (Linux). Automatically freezes encoding if local `HB_Temp` drops below `3.5 GB` and resumes once `5.0 GB` is available.
- **Dynamic 32-bit RGBA System Tray & Window Status Icon (`render_tray_status_icon`)** with active job counter and state color coding.
- **Combined All-Workers Live Log Stream (`ALL`)** with automatic `[WorkerName]` prefixing.

### Fixed
- **Leak-Proof SQLite Session Management (`QueuePool` expansion to 60 connections):** Wrapped all database sessions in `try ... except ... finally` blocks with automatic rollback.

## [2.10.4] - 2026-11-01
### Added
- **Native Win32 Kernel Copy (`CopyFileExW`) with SMB3 Pipelining:** Replaced Python chunk loops on Windows with native `kernel32.CopyFileExW` and non-blocking progress callbacks for maximum NAS throughput.
- **Output Stream Contract Verification (`verify_output_stream_contract`):** Verifies output audio/subtitle track counts, codecs, languages, and duration via `ffprobe` before uploading to target storage.

### Fixed
- **Binary Blu-ray `.MPLS` `STN_table` Parser (`parse_mpls_stn_table_streams`):** Eliminates track index shifts and duplicate embedded AC3/DTS core tracks during `mkvmerge` Pre-Mux.

## [2.10.3] - 2026-10-28
### Added
- **Smart Disk Space Strategy (`evaluate_disk_space_strategy` with 85 GB 4K reserve) & Post-Processing Rescue (`[RESCUE]`):** Automatically falls back to direct network I/O when local temp space is insufficient and rescues finished encodes into `WAITING_DISK` if space runs out during post-processing.

### Fixed
- **Preserved tail of `HandBrakeCLI` error output (`str(e)[-250:]`)** so the actual failure reason is always visible in tooltips and logs.

## [2.10.2] - 2026-10-24
### Added
- **Real-Time Disk-Based Pre-Mux Progress (`Pre-Mux 1/2` & `Pre-Mux 2/2`):** Measures actual byte growth of extracted `.M2TS` clips and `premux_source.mkv` on disk every second, displaying live `%`, `MB/s`, and `GB / GB`.
- **Expandable 5-Minute CPU & RAM History SVG Graphs** on worker cards in *Monitoring*.
- **Collapsible Expert Settings & GitHub OTA Self-Updater (`os.execv`)** with syntax verification.

### Fixed
- **Smart Retry Counter (`1/3`) with Failure Reason Tooltip:** Worker restarts no longer penalize `attempt_count`.
- **Unified `inputs` and `outputs` directory naming** across Manager and Workers.

## [2.10.1] - 2026-10-19
### Added
- **Dynamic Browser Tab Favicon (`#hb-favicon`):** Renders a live 256×256 canvas badge with remaining job count and status color.
- **Direct `.M2TS` Concatenation Fallback for UHD Blu-ray Pre-Mux:** Automatically merges extracted `.M2TS` clips in playlist order if `mkvmerge` returns exit code `2` on Dolby Vision UHD discs.

### Fixed
- **1:1 Source Audio Track Title Preservation:** Reads original audio track names via `ffprobe` and writes them via `mkvpropedit`, stripping synthetic HandBrake `"Stereo"` / `"Surround"` labels.
- **Fixed `.ISO` Input Bitrate Detection (`parse_mpls_header_info` offsets `pos+14` / `pos+18`)** and enabled SQLite WAL mode.

## [2.10.0] - 2026-10-14
### Added
- **Bidirectional Cluster Language Sync (`CZ` <-> `EN`)** across web UI, Windows/Linux workers, and live logs.
- **16MB Streaming HTTP Relay Mode (`/relay_download` & `/relay_upload`)** for remote workers without direct NAS mounts.
- **Passive UDP Manager Discovery (`UDP 8383`)** via the *Find* button in Windows Worker and `MANAGER_URL=AUTO` on Linux.

## [2.9.3] - 2026-10-08
### Added
- **Live Log Filtering (Search, Errors & Warnings Only, Hide % Progress)** and smart Forced subtitle extraction status (`FORCED_OK`).
- **Automatic Version Synchronizer (`ensure_workers_subdir_and_migrate`)** across all Manager and Worker scripts.

### Fixed
- **Accurate HandBrake Title-to-`.MPLS` Playlist Matching (`--previews 1:0 --scan`)** for multi-title Blu-ray discs.

## [2.9.2] - 2026-10-03
### Fixed
- **Fixed `4K` resolution & duration detection during batch queue imports**, added binary probe caching (`_bin_probe_cache`), deduplicated log progress lines, and enforced `0777` file permissions.

## [2.9.1] - 2026-09-27
### Added
- **Target Storage Protection (`Storage Guard`) with Atomic Upload Reservations & Local Hold (`WAITING_DISK` / `held_job_meta.json`)**.
- **Central *Live Logs* Tab** and modular backend/frontend architecture (`/app/workers/`).

### Fixed
- **Accurate Linux CPU & RAM Telemetry for `staticx` Child Process Trees (`/proc/<pid>/task/*/children`)** and automatic UTF-8 BOM stripping.

## [2.9.0] - 2026-09-21
### Added
- **Shared `worker_core.py` Engine with Immortal Bootstrap Guard** and transactional two-file OTA updates.
- **9-Step System Compilation Checklist & Live Build Console**.

## [2.8.4] - 2026-09-14
### Added
- **Live CPU & RAM Mini-Bars and 4× Supersampled Anti-Aliased Icons in Windows Worker (`worker.pyw`)**.
- **Expandable Changelog Accordion** and HandBrake Preset badges in *Completed* and *Job Detail*.

### Fixed
- **Eliminated synthetic `2500 kb/s` fallback bitrate (`In: Unmeasured`)** and excluded unmeasured jobs from `EncodingStats`.
- **Window-level Drag & Drop `.json` queue import** and locked worker trash button tooltips.

## [2.8.3] - 2026-09-08
### Added
- **Unified Monochrome Vector SVG Icons**, Worker Stop button with two-click confirmation, and dark Windows 11 title bar (`DwmSetWindowAttribute`).

### Fixed
- **Full Windows `7z.exe` + `7z.dll` distribution** for UDF `.ISO` extraction.

## [2.8.2] - 2026-09-02
### Added
- **Native Win32 System Tray Icon (`Shell_NotifyIconW`)**, dark Windows Worker theme, universal `ECO` CPU affinity mode, and laptop sleep prevention.

## [2.8.1] - 2026-08-26
### Added
- **`Manager Engine` Status Badge & Multi-Line Tooltips** in *Monitoring*, plus automatic 2 MB log rotation (`cluster_debug.log`).

### Fixed
- **Eliminated 5-minute Storage Handshake log spam (`handshake_lock`)** and capped TrueHD audio bitrate deduction on Blu-ray `.ISO` images.

## [2.8.0] - 2026-08-19
### Added
- **Unified `/app/binaries/{linux,windows}` & Worker `bin/` Directories**, forced clean binary rebuilds (`binary_generation`), 6-hour upstream version watcher, two-phase `.ISO` Pre-Mux with `CLIPINF/*.clpi` metadata preservation, and torrent-style `#1..N` queue numbering.

## [2.7.0] - 2026-08-11
### Added
- **`Pri:MAX` System Build Task (`SYSTEM_BUILD`)** for automated Linux source compilation (`HandBrakeCLI` + `staticx`) and official Windows binary downloads (`MKVToolNix`, `FFmpeg`, `7-Zip`), plus full `.ISO` Pre-Mux support.

## [2.6.0] - 2026-08-03
### Added
- **Local NVMe `mkvmerge` Pre-Mux (`PREMUX` state)** for `BDMV` folders, bulk worker controls, pure-Python UDF 2.50 `.ISO` playlist reader, and central `mkvmerge` distribution.

## [2.5.0] - 2026-07-26
### Added
- **Complete 1:1 Linux (`libhb`) & Windows (`Task`) HandBrake JSON Translator**, ineffective compression detection (`[VYSSI_BITRATE]_` / `_VYSSI_BITRATE_NEZ_ZDROJ`), and instant source metadata prefill on import.

## [2.4.0] - 2026-07-18
### Added
- **Native Linux HandBrake GUI JSON Support**, live pending binary sync badges, and on-the-fly helper tool downloads during active jobs.

## [2.3.0] - 2026-07-10
### Added
- **Per-Title `.ISO` / `BDMV` Resolution & Bitrate Scanning (`HandBrakeCLI --scan`)**, packet-level subtitle analyzer & deduplicator (`framemd5`), and `--subtitle-forced=` syntax fix.

## [2.2.0] - 2026-07-02
### Added
- **Smart Recursive Path Resolver (`resolve_input_path_smart`)**, universal `inputs`/`outputs` mounts, and bidirectional Storage Handshake (`/api/workers/handshake`).

## [2.1.0] - 2026-06-24
### Added
- **Input/Output Video & Audio Bitrate Measurement**, `mkvpropedit` track statistics tagging, lossless 1:1 LPCM/PCM audio passthrough, and persistent `EncodingStats` analytics table.

## [2.0.0] - 2026-06-15
### Added
- **Decoupled FastAPI + Vue 3 + Tailwind CSS SPA Architecture (`/api/v2/*`)**, structured numeric database columns, automatic history migration, Drag & Drop queue reordering (`SortableJS`), and Job Inspector modal.

## [1.12.5] - 2026-06-06
### Added
- **Plex-Style Live CPU & RAM Telemetry**, central binary distribution, Windows 11 Hybrid CPU Power Manager (`AUTO` / `FULL` / `ECO`), and Linux in-place auto-update (`os.execv`).

## [1.12.0] - 2026-05-28
### Added
- **Permanent Worker Version Stamping**, MD5 duplicate job detector, resilient network copy with seek resume, extended `HandBrakeCLI` error tail logging, and background `ffprobe` resolution cache.

## [1.11.0] - 2026-05-19
### Added
- **Full-Text Queue Search**, chronological Completed history sorting, resolution conversion badges, and GUI toggles for Forced subtitle extraction.

## [1.10.0] - 2026-05-11
### Added
- **Missing Source File Detection (`ERR_SOURCE_MISSING`)**, SD resolution classification (`480p` / `576p`), automated empty subtitle cleanup, strict 4K FIFO reservation, and built-in Changelog viewer.

## [1.9.0] - 2026-05-02
### Added
- **Local NVMe Staging Mode** with format filters (`Never`, `ISO Only`, `ISO & BDMV`, `All Formats`) and automatic OTA worker script updates.

## [1.8.0] - 2026-04-23
### Added
- **Automatic `ASS/SSA -> SRT` Subtitle Conversion** and `/watch_dir` folder watchdog for automatic `queue*.json` imports.

## [1.5.0] - 2026-04-14
### Added
- **Multi-Slot Worker Execution**, resolution capability routing (`1080p` vs. `4K`), and persistent SQLite database via SQLAlchemy.

## [1.0.0] - 2026-04-04
### Added
- **Initial Release of HB Cluster Manager & Multi-Platform Workers (Windows Tkinter GUI & Linux Headless CLI)** with live heartbeat telemetry.