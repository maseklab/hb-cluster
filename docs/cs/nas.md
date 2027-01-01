# NAS: Synology, Unraid, TrueNAS

[← README](../../README.cs.md) · [English](../nas.md)

Nejčastěji běží **HB Manager na NASu** – je zapnutý pořád a moc výkonu nepotřebuje – a **workery na vašich počítačích**. NAS se silným procesorem může převádět taky.

| Systém | Jak nainstalovat | Vyzkoušeno |
|---|---|---|
| **Synology DSM** | compose v *Container Manageru* nebo Portaineru | ano, běží denně |
| **Unraid** | šablony pro záložku *Docker* – [níže](#unraid) | na skutečném serveru zatím ne |
| **TrueNAS** (24.10 a novější) | *Install via YAML* – [níže](#truenas) | na skutečném serveru zatím ne |
| Jiné systémy s Docker Compose | [compose z README](../../README.cs.md#rychly-start) | Debian |

Když HB Cluster na Unraidu nebo TrueNASu zkusíte, napište prosím do [Issues](https://github.com/maseklab/hb-cluster/issues), jak to dopadlo – i když všechno funguje.

## Komu patří hotové filmy

Kontejnery běží jako root. Když worker běží na stejném stroji, kde je i složka *Outputs*, patřil by hotový film rootovi a z počítače byste ho přes síť nepřejmenovali ani nesmazali. Mění to tři proměnné, které znamenají totéž co u jiných kontejnerů:

| Proměnná | Význam | Unraid | TrueNAS | Jiný Linux |
|---|---|---|---|---|
| `PUID` | vlastník (číslo uživatele) | `99` | `568` | vypíše `id -u` |
| `PGID` | skupina (číslo skupiny) | `100` | `568` | vypíše `id -g` |
| `UMASK` | práva: `000` měnit a mazat smí každý, `002` vlastník a skupina, `022` jen vlastník | `000` | `002` | `022` |

- Nastavte je workeru a také Manageru – ten ukládá filmy workerů, které do složek nevidí.
- Platí jen pro hotové filmy a pro složky, které HB Cluster v *Outputs* založí. Složky, které už tam jsou, a zdrojové filmy se nikdy nemění.
- Bez nich se nemění nic. Na Synology je vynechte: sdílené složky tam mají vlastní seznamy práv a nové soubory se jimi řídí.

## Synology

Nejdřív založte složku pro data (třeba `/volume1/docker/hb_manager/data`). Pak v *Container Manageru* → *Projekt* → *Vytvořit* vložte [compose z README](../../README.cs.md#rychly-start) s celými cestami:

```yaml
    volumes:
      - /volume1/docker/hb_manager/data:/data
      - /volume1/video/inputs:/inputs:ro
      - /volume1/video/outputs:/outputs
      - /var/run/docker.sock:/var/run/docker.sock
```

## Unraid

V *Community Applications* HB Cluster zatím není. Do té doby přidejte šablony ručně – otevřete terminál serveru (ikona `>_` vpravo nahoře) a spusťte:

```bash
cd /boot/config/plugins/dockerMan/templates-user
wget -O my-hb-manager.xml https://raw.githubusercontent.com/maseklab/hb-cluster/main/unraid/hb-manager.xml
wget -O my-hb-worker.xml https://raw.githubusercontent.com/maseklab/hb-cluster/main/unraid/hb-worker.xml
```

1. **Docker → Add Container** → v poli *Template* vyberte *hb-manager*, zadejte *Inputs* a *Outputs* a klikněte na *Apply*.
2. Otevřete web Manageru (klik na jeho ikonu → *WebUI*) a projděte úvodního průvodce.
3. Stejně přidejte *hb-worker*. Se zapnutým schvalováním ho v Manageru schvalte na záložce **Workery**.

*Temp* workeru patří na rychlý disk, třeba `/mnt/cache/hb_temp` – ne na pole disků. Přímá cesta na pool je rychlejší než `/mnt/user/…`.

**Grafika:** pro Intel zadejte `/dev/dri` do pole *Intel graphics* (rozšířené zobrazení). Pro NVIDIA nainstalujte plugin *Nvidia Driver*, pak do *Extra Parameters* přidejte `--runtime=nvidia` a proměnnou `NVIDIA_VISIBLE_DEVICES` s hodnotou `all`. Víc ve [Workery → Grafika](workers.md#grafika-beta).

## TrueNAS

1. V **Datasets** založte místa pro data Manageru a workeru (třeba `apps/hb-manager` a `apps/hb-worker`). Všechny složky musí existovat před spuštěním.
2. **Apps → Discover Apps → ⋮ → Install via YAML**, název `hb-cluster`, a vložte toto s vlastními cestami:

```yaml
services:
  hb-manager:
    image: ghcr.io/maseklab/hb-manager:latest
    restart: unless-stopped
    network_mode: host
    environment:
      - TZ=Europe/Prague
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
      - TZ=Europe/Prague
      - PUID=568
      - PGID=568
      - UMASK=002
    volumes:
      - /mnt/tank/apps/hb-worker:/data
      - /mnt/tank/media/inputs:/inputs:ro
      - /mnt/tank/media/outputs:/outputs
```

3. Otevřete `http://<server>:8383` a projděte úvodního průvodce. Se zapnutým schvalováním worker schvalte na záložce **Workery**.

Uživatelé, kteří mají hotové filmy spravovat přes síť, musí být ve skupině z `PGID`. Grafiku workeru předají stejné řádky jako jinde – viz [Workery → Grafika](workers.md#grafika-beta). `docker.sock` tu chybí schválně: o aplikace se TrueNAS stará sám, nové verze se proto instalují v něm, ne jedním kliknutím v Manageru.
