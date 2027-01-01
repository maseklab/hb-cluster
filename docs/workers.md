# Workers

[← README](../README.md) · [Česky](cs/workers.md)

A **worker** is a computer that encodes. You can mix Windows PCs and laptops with Linux servers in Docker; every worker gets jobs from the Manager according to its **slots** and settings.

> **Recommended:** create workers from the Manager – **Workers → +** (or step 2 of the first-run wizard). The Manager fills in its own address, the worker name, shared folders and SMB credentials for you.

## Windows worker

**From the Manager (recommended)**
1. **Workers → +** → *Windows*: set the worker name, shared folders (UNC paths, e.g. `\\nas\video\inputs`; leave them empty on a computer without access to the NAS, the transfer then goes through the Manager) and when the worker should start:
   - **Manually** – double-click `HBWorker.exe` when you want to encode.
   - **After sign-in** – starts after you sign in to Windows and runs in the system tray.
   - **Before sign-in – temporarily unavailable (since 2.12.3).** It ran as a Task Scheduler job of the "S4U" type (no stored Windows password). Windows has a known bug that deletes the user's saved passwords while such a task exists: apps and browsers sign you out and mapped network drives stop reconnecting. Workers that used this mode switch to *After sign-in* on their own after the update and remove the task (Windows asks for permission once). It will come back once there is a safe replacement without S4U.
2. **Download the pre-configured `.zip`**, extract it anywhere (e.g. `C:\HBWorker`) and run `HBWorker.exe` – or copy the one-line install command into **Command Prompt (`cmd`)**.
3. With worker approval on, keep **Pre-approve this worker (valid 1 hour)** ticked and the worker is approved automatically when started within the hour.

`HBWorker.exe` is signed by your own Manager (each Manager creates its own signing key in `/data/certs/` – no private key is in this repository). **Python** is needed: the launcher finds an existing installation, and only if none is found installs the newest Python automatically (winget, otherwise python.org – only an installer with a valid Python Software Foundation signature is run).

**From GitHub Releases** – download [`HB-Worker-Windows.zip`](https://github.com/maseklab/hb-cluster/releases/latest/download/HB-Worker-Windows.zip), extract it and run `HBWorker.exe`. The first-run window finds the Manager on your LAN (UDP 8383) and checks its address by itself – click **Find** to search again, or enter the address manually.

**The worker window** looks like the Manager in the browser, in the same color theme, and has three tabs. Job intake, the power mode, *Pause encodes* and *Quit* are always at the top, the load of the computer is at the bottom.
- **Jobs** – one card per job: the film, its source, what the worker is doing right now, speed and remaining time. When something needs you (the folders are not available, the worker waits for approval, another Manager answers), a bar at the top says what and has the right button.
- **Settings** – *Connection* (Manager address, worker name, Inputs and Outputs folders; *Folders from the Manager* fills in the ones set in the Manager; saved with *Save and check*), *Startup and window*, *Performance and sleep* (power mode with selected cores, keeping the computer awake, waking it up), *Prepare* (help with scans and previews) and *Program* (graphics card test, worker folder, uninstall). Everything except the connection is saved right away.
- **Log** – the same log as *Live logs* in the Manager, with a filter for encodes and errors.

**When the computer shuts down, goes to sleep or you quit the worker**, the worker tells the Manager first. Its jobs go back to the top of the queue right away, another worker can take them, and no failed attempt is counted; the worker card shows the reason. After waking up the worker continues the encode if nobody has taken the job in the meantime. A finished film that the worker has not saved to Outputs yet stays on its disk and is saved after the next start. The same applies to a Linux worker when its container stops. A power cut or a lost network cannot be reported – there the Manager waits 5 minutes as before.

**Address of the Manager.** At home, the address with the IP works best: `http://<server IP>:8383`. Through a domain (a reverse proxy, Cloudflare) enter it as in the browser: `https://hb.example.com`, without port 8383 – the proxy listens on its own port. When the Manager does not answer at the address you entered, the worker tries the other form of it itself, and it also remembers the addresses that worked before: a laptop then switches between home and elsewhere, or past a proxy that is down. It only ever accepts your own Manager (by its ID).

## Linux worker (Docker)

On a Windows computer use the Windows worker – the Linux worker in Docker on Windows (WSL, Docker Desktop) is not supported.

In the Manager choose **Workers → +** → *Linux* and copy the generated compose (Portainer, Dockge or `docker compose`). For reference, it looks like this:

```yaml
services:
  hb-worker-1:
    image: ghcr.io/maseklab/hb-worker:latest
    container_name: hb-worker-1
    restart: unless-stopped
    environment:
      - WORKER_NAME=Linux-Worker-1             # name shown in the Manager
      - MANAGER_URL=http://192.168.1.100:8383  # address of your Manager
      - TZ=UTC                                 # set your timezone (the NIGHT power mode goes by it)
    volumes:
      - ./data:/data                           # temp, tools and log of the worker (NAS/Portainer: absolute path)
      - /mnt/nas/inputs:/inputs:ro             # without access to the NAS leave out both lines –
      - /mnt/nas/outputs:/outputs              # the transfer then goes through the Manager
      # - /mnt/nvme/hb_temp:/temp              # optional: separate fast disk for temporary files
      - /var/run/docker.sock:/var/run/docker.sock  # optional: automatic worker updates
    labels:
      - "com.centurylinklabs.watchtower.enable=false"
```

**Every worker needs its own data folder (`/data`).** Two containers with the same folder would share the worker key, settings and Temp – the second one waits 60 s, writes the reason to `docker logs` and stops; Docker tries again later. For more workers on one machine give each its own folder, e.g. `/opt/hb_worker/linux-worker-1` and `/opt/hb_worker/linux-worker-2`. The same applies to a separate Temp disk (`/temp`): give each worker its own subfolder, e.g. `/mnt/nvme/hb_temp/linux-worker-1` – the compose from the Manager does this automatically.

The worker cleans up only its own temporary files. If a folder you give it as Temp (e.g. `/temp`, or a custom temp folder of a Windows worker) already contains other files, the worker creates an `HB_Temp` subfolder and works only there – the other files stay untouched.

When *Outputs* is on the same computer as the worker, add `PUID`, `PGID` and `UMASK` so that the finished films belong to you and not to root – see [NAS → Who owns the finished films](nas.md#who-owns-the-finished-films). The page also has the steps for Unraid and TrueNAS.

With `docker.sock` mounted, the worker updates itself by pulling its new image and recreating its own container. Without it, update manually: `docker compose pull && docker compose up -d`.

### Graphics card (beta)

A Linux worker on an x86-64 computer can encode on an **NVIDIA** (NVENC) or **Intel** (Quick Sync) graphics card. In **Workers → +** → *Linux* choose *Graphics card for encoding* and the Manager adds the right lines to the compose:

- **Intel** – the container gets the graphics device. The worker image contains the Intel media driver and the oneVPL runtime that HandBrake needs. The newest Intel graphics (Arc, Core Ultra) may need a newer driver than the image has. Check on the computer: `ls /dev/dri` must list `renderD128`.
  ```yaml
      devices:
        - /dev/dri:/dev/dri
      cap_add:                  # optional: total load of the Intel graphics on the worker card – see below
        - PERFMON
  ```
- **NVIDIA** – first install the NVIDIA driver and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html) on the computer. Check: `docker run --rm --gpus all ubuntu nvidia-smi` lists the graphics card. Then:
  ```yaml
      deploy:
        resources:
          reservations:
            devices:
              - driver: nvidia
                count: all
                capabilities: [gpu]
  ```
  With `docker run` it is `--gpus all`. The worker image asks for the video part of the driver (`NVIDIA_DRIVER_CAPABILITIES=compute,video,utility`) – do not override it in the compose.
- **AMD** – under Linux HandBrake encodes on AMD only with AMF from the proprietary AMD driver, which is not in the worker image. Choose *None*: the worker encodes on the CPU and its card still shows the load of the AMD graphics.

On a computer with both Intel and NVIDIA graphics (for example a laptop) choose both: the compose gets both parts and the worker encodes on both graphics cards, each with its own slots.

After the start the worker tests its graphics card encoders – see the *Graphics* part of the worker card. It tests again by itself when HandBrakeCLI starts offering other encoders, for example after you pass the graphics card to the container. When the computer has a graphics card that the container cannot use, *How to enable* on the card shows the lines for the compose file, ready to copy; when HandBrakeCLI offers no graphics card encoders, the card shows its reason. Without the PERFMON permission, *How to enable* next to the load bar of Intel graphics shows the line to add; on Debian the computer needs one more setting (see *Total load of Intel graphics* below). Compose changes take effect only when the container is created again (`docker compose up -d`, or redeploy the stack in Portainer or Dockge) – a restart keeps the old settings.

If decoding on the graphics card fails right at the start of an encode, the worker encodes the film again with decoding on the processor and keeps decoding on the processor (the card shows *decodes on CPU*) until HandBrake or the graphics driver changes or you click *Test again*. After every encode the worker also checks that the graphics card did not skip frames – some graphics cards do that with some formats, HandBrake reports success and the film would stutter. Such a film is encoded again with decoding on the processor (the job shows *converted again*) and this computer then reads that format on the processor, for example *H.265 10-bit: decodes on CPU*; other formats still go through the graphics card. ARM workers encode on the CPU only.

#### Total load of Intel graphics (optional)

Without it the worker card shows only the load of HB Cluster encodes. Two steps, both are needed:

1. **Compose:** the `cap_add: - PERFMON` lines from the Intel example above – the *Show the total load of the Intel graphics* option in *Workers → +* adds them (Linux 5.8 or newer). Then create the container again (`docker compose up -d`, or redeploy the stack in Portainer or Dockge) – a restart keeps the old settings.
2. **The computer, once:** in a terminal on the computer itself (not in the container) run `cat /proc/sys/kernel/perf_event_paranoid`. If it prints `3` or more – Debian has `3` – the kernel gives the counters only to processes with full administrator rights (CAP_SYS_ADMIN) and PERFMON is not enough. Set `2`, the default of the Linux kernel itself:
   ```bash
   echo 'kernel.perf_event_paranoid = 2' | sudo tee /etc/sysctl.d/60-perf-event-paranoid.conf
   sudo sysctl -p /etc/sysctl.d/60-perf-event-paranoid.conf
   ```
   The first command keeps the setting after a restart of the computer, the second one applies it right away. With `2`, users without administrator rights can measure only their own programs, not the kernel or the whole processor.

You do not have to guess which step is missing: *How to enable* next to the load bar on the worker card shows only what is needed – the compose lines, the commands for the computer, or both – ready to copy.

Check: `cat /proc/sys/kernel/perf_event_paranoid` prints `2` (or less) and `docker inspect -f '{{.HostConfig.CapAdd}}' hb-worker-1` (use your container name) prints `[CAP_PERFMON]`. After the setting of the computer the worker tries the counters again within a minute (otherwise every 10 minutes), so the total load then shows on the worker card by itself – the setting of the computer needs no restart. To undo it: `sudo rm /etc/sysctl.d/60-perf-event-paranoid.conf` and `sudo sysctl -w kernel.perf_event_paranoid=3`.

## ARM (arm64) – beta

The Manager and the Linux worker also run on **64-bit ARM** (arm64 / aarch64) – for example a Raspberry Pi 4 / 5 with a 64-bit system or an ARM NAS. The images are the same (`ghcr.io/maseklab/hb-manager`, `ghcr.io/maseklab/hb-worker`, same tags); Docker picks the right one by itself, so the compose stays the same. ARM and x86 workers can be mixed in one cluster.

- **ARM workers have their own platform in the tool set** (Linux ARM64). The Manager downloads it when the first ARM worker joins (a minute or two); the x86 tools are not affected. Monitoring → Tools shows the ARM64 tools separately.
- **Until it has the tools, an ARM worker gets no films** (the Workers tab shows *Waiting for tools*) – the same rule as for every other worker, so all workers encode with the same versions.
- **32-bit ARM** (for example a 32-bit Raspberry Pi OS) is not supported.
- **Why beta:** ARM is tested automatically on every development build on a real ARM machine (Manager, worker, tool set, test encode), but it has seen little use on real home devices so far. Please report anything that does not work in [Issues](https://github.com/maseklab/hb-cluster/issues).

Expect much lower speed than a desktop PC: x265 on a Raspberry Pi 5 encodes 1080p at a few frames per second or less. An ARM device is best as an extra worker or as an always-on Manager.

## Slots, power and priority

The worker card has two parts: **CPU** (CPU and memory load, slots, *Resolution*, power mode, *Prefer 4K*) and **Graphics** (every graphics card with its load, its video memory if it has its own, its slots and the encoders it tested). In the load bars grey is the whole computer or card and blue the HB Cluster jobs.

- **Slots** – a job takes slots by its target resolution: **4K = 4**, **1080p = 2**, **SD / 720p = 1**. A 4K-capable worker has 4 slots by default (1× 4K, 2× 1080p, 4× SD…), a 1080p worker 2, an SD-only worker 1. You can change it on the worker card. The *Resolution* setting sets which jobs the worker takes for CPU encoding; graphics card jobs follow the slots of each graphics card below. With the [smart queue](encoding.md#smart-queue) on, *Resolution* is not used and the plan decides where 4K goes; on a worker with fewer than 4 slots it runs alone.
- **Power mode** (worker card in the Manager or the worker window):
  - **AUTO** – on Windows ECO while you use the computer and FULL after 3 minutes of inactivity; FULL on Linux.
  - **FULL** – all threads, below-normal priority.
  - **ECO** – fewer threads, lower priority; the computer stays usable.
  - **NIGHT** – FULL at night, otherwise ECO (or E-cores). The hours are 22:00–06:00; you can change them for each worker on its card. The local time of the worker applies, in a container the one set by `TZ`.
  - **HYBRID ECO** – only efficiency cores on CPUs with P- and E-cores.
  - **CUSTOM** – choose exact cores (P-cores / E-cores / SMT); the core selection appears on the worker card when you choose CUSTOM.
- **Graphics card slots** – how many jobs run at once on a graphics card, set separately for each card (default 1, 0 = that card takes no jobs). They are separate from the CPU slots above – see [Graphics card encoding](encoding.md#graphics-card-encoding-beta).
- **Prefer 4K** – the worker takes 4K jobs first. Not used while the [smart queue](encoding.md#smart-queue) is on.
- **Job intake** – a worker with intake off finishes its running jobs and takes no new ones. **Stop** cancels its running jobs immediately and turns intake off.

## Speed test and suggested settings

How many encodes at once pay off, and whether a computer is any good for 4K, differs from one to another. HB Cluster finds out with a short test: for two to four minutes the worker encodes a clip it makes by itself – first once, then twice at a time, on a large processor also three or four times, and then on each graphics card – and the result is thrown away. It does not touch Inputs or Outputs.

- **A new worker** is tested right after it connects for the first time, before its first film, and its *Slots* and *Resolution* are set by the result. *Set up by hand* on its card skips the test, and what you change yourself in the meantime stays. Turn it off for all in *Settings → General → Advanced options → Test a new worker*.
- **Workers you already have** never change by themselves. *Test* on the worker card measures them too – once the running encodes are done – and only offers *Use the suggestion*.
- **The card says** how fast an average film in 1080p would be encoded, how much two encodes at once add, and why the computer is not suggested for 4K: too little memory (less than about 12 GB), or a 4K film would take longer than the limit of the smart queue (24 hours).
- **Graphics cards** get their suggested slots too: as many as the encodes at once that still add something. A card with 0 slots is left out.
- **AVX-512:** newer AMD Ryzen processors (the 7000 series and later) and some from Intel have it, but x265 does not use it by itself, because on older Intel processors it made encoding slower. How much it helps differs – about 6 % on a Ryzen 9000, next to nothing on the Ryzen 7000 series – so the test tries it, and when it is faster, the worker uses it for H.265 on the processor from then on. The picture and the size stay exactly the same. A preset with its own `asm=` in the encoder options keeps it.
- **Time estimates and the [smart queue](encoding.md#smart-queue)** use the measured speed right away, so they know a new worker before it finishes its first film.
- When the processor or the memory changes, the card suggests testing again.

## Waking a computer

A computer that sleeps or is switched off can be woken up from the Manager over the network (Wake on LAN) – with the sun icon on the worker card, in *Monitoring*, or right from the advice in the *Plan* of the smart queue. The signal is sent by the Manager and also by the workers that are online, so it works even when the Manager runs in a Docker bridge network.

- **The computer has to allow it:** connect it by cable (Wi-Fi usually does not work), turn on *Wake on LAN* in its BIOS (UEFI) and in Windows open *Device Manager → network adapter → Power Management → Allow this device to wake the computer*. The worker checks the Windows part itself; when it is off, the icon tells you.
- **From sleep** the worker continues within a minute. **A switched-off computer** only turns on – the worker starts after you sign in to Windows. If the computer does not report within a few minutes, its card says so.
- The Manager needs to have seen the worker at least once since version 2.19; it remembers the address of its network card.

A Windows worker that lets the computer sleep also wakes it up by itself every half an hour to look for work (*Settings → Performance and sleep*).

## Updates

The Manager offers a new version (or installs it automatically) only when both the Manager and the worker images of that version are published. **Windows workers** download the new files from the Manager, **Linux workers** recreate themselves from the new image. A worker always finishes its running job first and updates before taking the next one.

Before switching, the new version is test-loaded in a separate process (Linux and Manager: a temporary container without network or volumes). After switching it has to start: the Manager must answer on port 8383 within 60 s, a Linux worker must report that it runs (or run for 60 s without crashing), a Windows worker must open its window within 2 minutes. Otherwise the previous version comes back automatically (Windows from the `app\*.prev` backups) and the next automatic attempt waits 6 hours. After a successful update the previous HB image is removed if no other container uses it.

While the Manager updates itself, it does not answer for a moment (usually under a minute). It tells the workers beforehand: running encodes go on, the Windows worker shows *Manager is updating* instead of an error, and the worker log says which version the Manager came back with. Without an answer for 5 minutes the worker reports an outage as usual.

If an update fails for another reason (no newer image, download error), the next attempt follows in 5–15 minutes; after a second failure of the same version it waits 6 hours. **Update now** on the worker card skips the wait (a busy worker first finishes its jobs). A manual Manager update in Settings → About & Updates works right away as well.

A Linux worker downloads images only from its own channel (`:latest` or `:dev`) and never switches it on its own. If its channel differs from the Manager's, the worker card shows **Different channel than Manager**; to switch, change the image tag in your stack. Use `:latest` (stable releases); `:dev` is built from every change on the `dev` branch and is meant only for testing.
