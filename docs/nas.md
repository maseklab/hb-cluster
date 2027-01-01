# NAS: Synology, Unraid, TrueNAS

[← README](../README.md) · [Česky](cs/nas.md)

The usual setup is **HB Manager on the NAS** – it runs all the time and needs little power – and **workers on your computers**. A NAS with a strong processor can run a worker too.

| System | How to install | Tried |
|---|---|---|
| **Synology DSM** | compose in *Container Manager* or Portainer | yes, used every day |
| **Unraid** | templates for the *Docker* tab – [below](#unraid) | not yet on a real server |
| **TrueNAS** (24.10 or newer) | *Install via YAML* – [below](#truenas) | not yet on a real server |
| Other systems with Docker Compose | [compose from the README](../README.md#quick-start) | Debian |

If you run HB Cluster on Unraid or TrueNAS, please write in [Issues](https://github.com/maseklab/hb-cluster/issues) how it went – even when everything works.

## Who owns the finished films

The containers run as root. When the worker runs on the same machine where *Outputs* is, a finished film would belong to root, and you could not rename or delete it from your computer over the network. Three variables change that; they mean the same as in other containers:

| Variable | Meaning | Unraid | TrueNAS | Other Linux |
|---|---|---|---|---|
| `PUID` | owner (user number) | `99` | `568` | `id -u` prints it |
| `PGID` | group (group number) | `100` | `568` | `id -g` prints it |
| `UMASK` | permissions: `000` everybody may change and delete, `002` the owner and the group, `022` only the owner | `000` | `002` | `022` |

- Set them for the worker, and for the Manager too – it saves films of workers that have no access to the folders.
- They apply only to finished films and to folders that HB Cluster creates in *Outputs*. Folders that are already there and your source films never change.
- Without them nothing changes. On Synology leave them out: shared folders have their own permission lists there, and new files follow them.

## Synology

Create the folder for data first (for example `/volume1/docker/hb_manager/data`), then in *Container Manager* → *Project* → *Create* paste the [compose from the README](../README.md#quick-start) with full paths:

```yaml
    volumes:
      - /volume1/docker/hb_manager/data:/data
      - /volume1/video/inputs:/inputs:ro
      - /volume1/video/outputs:/outputs
      - /var/run/docker.sock:/var/run/docker.sock
```

## Unraid

HB Cluster is not in *Community Applications* yet. Until it is, add the templates by hand – open the terminal of the server (the `>_` icon at the top right) and run:

```bash
cd /boot/config/plugins/dockerMan/templates-user
wget -O my-hb-manager.xml https://raw.githubusercontent.com/maseklab/hb-cluster/main/unraid/hb-manager.xml
wget -O my-hb-worker.xml https://raw.githubusercontent.com/maseklab/hb-cluster/main/unraid/hb-worker.xml
```

1. **Docker → Add Container** → choose *hb-manager* in *Template*, set *Inputs* and *Outputs* and click *Apply*.
2. Open the web page of the Manager (click its icon → *WebUI*) and go through the first-run wizard.
3. Add *hb-worker* the same way. With worker approval on, approve it in the Manager on the **Workers** tab.

*Temp* of the worker should be on a fast disk, for example `/mnt/cache/hb_temp` – not on the array. The folder of a pool is faster than `/mnt/user/…`.

**Graphics card:** for Intel enter `/dev/dri` in *Intel graphics* (advanced view). For NVIDIA install the *Nvidia Driver* plugin, then add `--runtime=nvidia` to *Extra Parameters* and a variable `NVIDIA_VISIBLE_DEVICES` with the value `all`. More in [Workers → Graphics card](workers.md#graphics-card-beta).

## TrueNAS

1. In **Datasets** create places for the data of the Manager and of the worker (for example `apps/hb-manager` and `apps/hb-worker`). All folders must exist before the start.
2. **Apps → Discover Apps → ⋮ → Install via YAML**, name `hb-cluster`, and paste this with your own paths:

```yaml
services:
  hb-manager:
    image: ghcr.io/maseklab/hb-manager:latest
    restart: unless-stopped
    network_mode: host
    environment:
      - TZ=UTC
      - PUID=568
      - PGID=568
      - UMASK=002
    volumes:
      - /mnt/tank/apps/hb-manager:/data
      - /mnt/tank/media/inputs:/inputs:ro
      - /mnt/tank/media/outputs:/outputs
  hb-worker:
    image: ghcr.io/maseklab/hb-worker:latest
    restart: unless-stopped
    network_mode: host
    environment:
      - WORKER_NAME=TrueNAS
      - MANAGER_URL=http://localhost:8383
      - TZ=UTC
      - PUID=568
      - PGID=568
      - UMASK=002
    volumes:
      - /mnt/tank/apps/hb-worker:/data
      - /mnt/tank/media/inputs:/inputs:ro
      - /mnt/tank/media/outputs:/outputs
```

3. Open `http://<server>:8383` and go through the first-run wizard. With worker approval on, approve the worker on the **Workers** tab.

The users who should manage finished films over the network must be in the group from `PGID`. A graphics card is passed to the worker by the same lines as elsewhere – see [Workers → Graphics card](workers.md#graphics-card-beta). `docker.sock` is left out on purpose: TrueNAS looks after its apps itself, so new versions are installed there, not with one click in the Manager.
