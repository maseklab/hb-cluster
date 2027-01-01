<p align="center">
  <img src="docs/brand/hb-cluster-logo.png" alt="HB Cluster" width="140" />
</p>

<h1 align="center">HB Cluster</h1>

<p align="center">
  <b>Distribuované kódování v HandBrake pro domácí lab.</b><br/>
  Nastavte si každý film po svém – v prohlížeči nebo v HandBrake – a rozložte převody mezi všechny své počítače.
</p>

<p align="center">
  <a href="https://github.com/maseklab/hb-cluster/actions/workflows/docker-publish.yml"><img src="https://github.com/maseklab/hb-cluster/actions/workflows/docker-publish.yml/badge.svg?branch=main" alt="Sestavení"></a>
  <a href="https://github.com/maseklab/hb-cluster/releases/latest"><img src="docs/badges/release.svg" alt="Poslední vydání"></a>
  <a href="https://github.com/maseklab/hb-cluster/pkgs/container/hb-manager"><img src="docs/badges/docker-manager.svg" alt="Docker obraz Manageru"></a>
  <a href="https://github.com/maseklab/hb-cluster/pkgs/container/hb-worker"><img src="docs/badges/docker-worker.svg" alt="Docker obraz workeru"></a>
  <a href="docs/cs/workers.md#arm-arm64--beta"><img src="docs/badges/platforms.svg" alt="Platformy: amd64, arm64 (beta)"></a>
  <a href="docs/cs/encoding.md#převod-na-grafické-kartě-beta"><img src="docs/badges/gpu.svg" alt="Grafické karty: NVIDIA, Intel, AMD (beta)"></a>
  <a href="docs/cs/encoding.md#kódovací-nástroje"><img src="docs/badges/tools.svg" alt="Verze nástrojů"></a>
  <a href="LICENSE"><img src="docs/badges/license.svg" alt="Licence MIT"></a>
  <a href="https://ko-fi.com/maseklab"><img src="docs/badges/kofi-cs.svg" alt="Ko-fi"></a>
</p>

<p align="center">
  <a href="README.md">English</a> · <b>Česky</b> ·
  <a href="#rychly-start">Rychlý start</a> ·
  <a href="docs/cs/workers.md">Workery</a> ·
  <a href="docs/cs/security.md">Zabezpečení</a> ·
  <a href="docs/cs/faq.md">Časté otázky</a>
</p>

<p align="center">
  <img src="docs/screenshots/queue.png" alt="HB Manager – fronta s běžícími převody" width="900" />
</p>

---

## Co je HB Cluster?

**HB Cluster** spojí vaše počítače s Windows a Linuxem do jednoho kódovacího clusteru pro HandBrake. Úlohy si připravíte přímo ve webovém rozhraní **HB Manageru** (beta) – načtete filmy a Blu-ray disky z NASu, u každého zkontrolujete navržený preset a stopy a pošlete je do fronty – nebo v klasickém desktopovém **HandBrake**, jehož vyexportovanou frontu `.json` přetáhnete do Manageru. Manager práci rozdělí mezi všechny dostupné stroje, pohlídá ji a hotové `.mkv` uloží tam, kam patří.

- 🎯 **Vaše nastavení pro každý film** – nic nerozhoduje jedno společné pravidlo, každá úloha si nese přesně to, co jste nastavili, v prohlížeči nebo v HandBrake. Jde i celá složka s jedním presetem.
- 🧭 **Příprava úloh v prohlížeči (beta)** – tituly disku jako v MakeMKV (hlavní film, jiné střihy, bonusy, díly seriálu), vaše jazyky zvuku a titulků jako pravidla, presety H.265 i AV1 pro filmy *Analog* a *Digital*, názvy pro Plex, Jellyfin, Emby nebo Kodi a editor úlohy s volbami HandBrake GUI včetně filtrů BM3D a Deband a zvukových filtrů z HandBrake 1.12.
- 🖥️ **Všechny stroje najednou** – Windows počítače a notebooky, Linux servery v Dockeru, i na ARM jako Raspberry Pi (beta); fronta se rozděluje mezi workery podle **vážených slotů** (4K = 4, 1080p = 2, SD = 1) a režimy výkonu AUTO / ECO / E-cores / NIGHT nechají počítač použitelný i při práci. Nový worker si za dvě minuty změří rychlost a podle ní si nastaví sloty. *(Rozdělení jednoho filmu na části je v plánu jako režim Turbo.)*
- 🗓️ **Chytrá fronta** – Manager se učí, jak rychlý který stroj opravdu je, a naplánuje, který film poběží kde a kdy, aby byla celá fronta hotová dřív. U každého čekajícího filmu je napsané, kdy začne a kdy bude hotový; jednou ikonou ho dáte na začátek, na konec nebo na vybraný stroj a uspaný počítač probudíte přímo z Manageru. Chytrou frontu můžete zapnout, nebo plán jen sledovat.
- 🎮 **I na grafické kartě (beta)** – NVIDIA NVENC a Intel Quick Sync ve Windows i Linux workerech, AMD ve Windows. Úlohu dostane jen worker, který si přesně její kodér vyzkoušel, a každá grafika má vlastní sloty – worker tak může převádět na procesoru i na grafice zároveň. Když grafika při čtení zdroje vynechá snímky, worker to pozná a film převede znovu s dekódováním na procesoru.
- 🧰 **Stejné nástroje na všech workerech** – HandBrakeCLI, FFmpeg, MKVToolNix a 7-Zip přicházejí jako jedna sada nástrojů, kterou z oficiálních zdrojů sestavuje a testuje GitHub Actions v tomto repozitáři. Manager ji ověří a rozdá workerům, takže celý cluster převádí se stejnými verzemi; nové verze nástrojů můžou přijít i bez čekání na další verzi HB Cluster.
- 💿 **Blu-ray složky a `.iso` (i obrazy, které HandBrake neotevře), HDR a Dolby Vision** – výběr playlistu (`.MPLS`) a volitelný Smart Pre-Mux (beta), bezztrátové LPCM, DTS core, vynucené titulky, které přehrávač zapne sám, zachované příznaky SDH a komentáře, doplněný začátek zvuku, který ve zdroji začíná pozdě (Plex by takový film nepřekódoval); po každém převodu worker porovná HDR10, HDR10+, Dolby Vision, barvy a bitovou hloubku se zdrojem.
- 📱 **Ovládání z jednoho místa** – fronta s odhady času, které se učí z dokončených úloh, monitoring procesoru, paměti i grafik, živé logy, statistiky; funguje i na mobilu a jde nainstalovat jako aplikace. Pět barevných témat: tmavé, světlé, OLED černé, grafit a vysoký kontrast.
- 🔄 **Aktualizuje se sám** – Manager i workery jedním klepnutím (nebo automaticky); workery napřed dokončí rozpracovanou úlohu.
- 🔒 **Přihlášení do webu a schvalování workerů** – heslo, passkeys, schvalování nových workerů. Doporučené v úvodním průvodci (v důvěryhodné domácí síti jde vypnout), viz [Zabezpečení](docs/cs/security.md).

## Jak to funguje

<p align="center"><img src="docs/screenshots/how-it-works.cs.png" alt="Jak HB Cluster funguje: HandBrake → HB Manager → Windows a Linux workery; Manager i workery mají přístup k NASu" width="900"></p>

Workery čtou zdroj přímo z NASu (nebo přes Manager, když na sdílené složky nevidí), převádějí na rychlém lokálním disku a hotový soubor nahrají zpět.

## Jak projekt vznikl

Filmy převádím v HandBrake přímo na procesoru, protože tak dostanu nejlepší kvalitu obrazu při co nejmenší velikosti. Preset, hodnotu RF a další nastavení volím pro každý film zvlášť, podle toho, jak byl natočený – starý film se zrnem potřebuje jiné nastavení než ostrý digitální záznam nebo animace. Automatické nástroje, které převádějí celou knihovnu podle jednoho pravidla, mi proto nevyhovovaly. Kódování na procesoru je ale pomalé a zapojit víc počítačů znamenalo pouštět HandBrake na každém zvlášť, dělit fronty a hlídat, co kde doběhlo. Chtěl jsem nástroj, který převod s mým nastavením rozloží na víc počítačů a dá se ovládat z jednoho místa. Tak vznikl malý soukromý projekt, ze kterého postupně vyrostl celý cluster. Teď ho dávám k dispozici i ostatním – třeba se bude hodit i vám.

<a id="rychly-start"></a>
## Rychlý start (asi 5 minut)

1. **Spusťte Manager** v Dockeru (NAS, domácí server nebo jakýkoli Linux) – compose níže.
2. Otevřete **`http://<server>:8383`** – 4krokový úvodní průvodce nastaví jazyk, přihlášení do webu (doporučené, v důvěryhodné LAN jde vypnout) a sdílené složky, pomůže přidat první worker, zeptá se, které jazyky zvuku a titulků chcete nechat, a umožní nastavit zpracování videa (HandBrake vs. post-processing).
3. **Přidejte worker** – v Manageru **Workery → +** (nebo 2. krok průvodce): stáhněte předvyplněný balíček pro Windows, nebo zkopírujte vygenerovaný Docker compose pro Linux (může obsahovat i řádky pro grafiku NVIDIA nebo Intel).
4. **Přidejte úlohy** – v **Přípravě** vyberte filmy nebo disky ze složky Inputs, zkontrolujte navržené nastavení a klepněte na **Do fronty** (beta). Nebo připravte filmy v desktopovém **HandBrake**, vyexportujte frontu jako `.json` (okno Fronta → **Exportovat frontu**) a **přetáhněte ji kamkoli na stránku Manageru**.
5. Převod začne – sledujte ho ve **Frontě** a v **Monitoringu**.

### Manager – `docker-compose.yml`

```yaml
services:
  hb-manager:
    image: ghcr.io/maseklab/hb-manager:latest
    container_name: hb-manager
    restart: unless-stopped
    # Doporučeno: síť hostitele. Manager pak vidí skutečné adresy vašich zařízení
    # (přihlášení z domácí sítě, reverse proxy, IP workerů) a Windows workery ho v síti najdou
    # samy (TCP + UDP 8383). Port 8383 na hostiteli musí být volný.
    network_mode: host
    # Bez režimu host použijte místo toho mapování portů. Funguje to taky, ale na některých
    # systémech (např. NAS jako Synology, Docker Desktop, rootless Docker/Podman) pak Manager místo
    # vašich zařízení vidí jen bránu Dockeru: „Z domácí sítě bez přihlášení“ a reverse proxy zůstanou
    # zamčené a u Linux workerů se neukáže IP adresa.
    # ports:
    #   - "8383:8383/tcp"
    #   - "8383:8383/udp"
    environment:
      - TZ=Europe/Prague
    volumes:
      - ./data:/data                               # databáze, nastavení, logy, nástroje (NAS/Portainer: absolutní cesta, např. /volume1/docker/hb_manager/data:/data)
      - /mnt/nas/inputs:/inputs:ro                 # zdrojová videa (jen pro čtení)
      - /mnt/nas/outputs:/outputs                  # hotové .mkv
      - /var/run/docker.sock:/var/run/docker.sock  # volitelné, doporučeno: aktualizace jedním klepnutím / automaticky řízené Managerem bez přerušení běžících úloh (vynechte pro ruční aktualizace)
      # - ./watch_dir:/watch_dir                   # volitelné: složka pro automatický import front .json
    labels:
      - "com.centurylinklabs.watchtower.enable=false"  # aktualizace řídí HB Manager
```

Workery pak přidáte z Manageru – viz **[Workery](docs/cs/workers.md)** (balíček pro Windows, compose pro Linux, sloty, režimy výkonu).

## Ukázky

<p align="center"><img src="docs/screenshots/prepare.png" alt="Příprava – filmy z NASu s navrženým presetem, zvukem a titulky" width="900"></p>

<p align="center"><img src="docs/screenshots/plan.png" alt="Chytrá fronta – plán celé fronty pro každý počítač" width="900"></p>

| Monitoring | Workery | Mobil |
|---|---|---|
| <img src="docs/screenshots/monitoring.png" alt="Monitoring" width="420"> | <img src="docs/screenshots/workers.png" alt="Workery" width="420"> | <img src="docs/screenshots/mobile.png" alt="Mobil" width="200"> |

<p align="center"><img src="docs/screenshots/themes.png" alt="Stejná fronta v pěti barevných tématech: tmavé, světlé, OLED černé, grafit a vysoký kontrast" width="900"></p>

<p align="center"><img src="docs/screenshots/demo.gif" alt="Ukázka: fronta s živým průběhem převodů, plán, workery a monitoring (zrychleně)" width="900"></p>

<sub>Snímky ukazují zkušební cluster s otevřenými filmy <a href="https://studio.blender.org/films/">Blender Studia</a> (CC BY) a starými filmy, které jsou volným dílem; animace je zrychlená.</sub>

## Požadavky

| Část | Běží na | Poznámka |
|---|---|---|
| **HB Manager** | Docker na Linuxu (amd64; arm64 v **betě**) – NAS, domácí server, PC, Raspberry Pi | Vyzkoušeno na Debianu a Synology DSM. Doporučený `network_mode: host`. Sadu nástrojů stahuje z GitHubu (bez internetu ji nahrajte v **Nastavení → Nástroje** (*Rozšířené možnosti*)). |
| **Linux worker** | Docker na Linuxu (amd64; arm64 v **betě**) | Compose vygeneruje Manager. Kódovací nástroje dostává od Manageru. Převod na grafické kartě (beta): NVIDIA, Intel (x86-64) – viz [Grafika](docs/cs/workers.md#grafika-beta) a [ARM (beta)](docs/cs/workers.md#arm-arm64--beta). |
| **Windows worker** | Windows 10 / 11 (x64) | Přenosný balíček z Manageru; kódovací nástroje dostává od Manageru. Python se při prvním spuštění doinstaluje sám, jen pokud v počítači chybí. Převod na grafické kartě (beta): NVIDIA, Intel, AMD. |
| **Prohlížeč** | Aktuální Chrome, Edge, Firefox, Safari – počítač i mobil | Jde nainstalovat jako aplikace (PWA). |

## Dokumentace

- **[Kódování a funkce](docs/cs/encoding.md)** – Příprava, vážené sloty, CPU pipeline do `.mkv`, jazyky, H.265, nebo AV1, převod na grafické kartě (beta), Blu-ray / ISO, Pre-Mux, HDR a Dolby Vision, HTTP relay, ochrana místa, sady nástrojů, odhady času.
- **[Workery](docs/cs/workers.md)** – instalace pro Windows a Linux, grafika, ARM, režimy spouštění a výkonu, aktualizace.
- **[Zabezpečení a přístup zvenku](docs/cs/security.md)** – přihlášení do webu, passkeys, schvalování workerů, HTTPS, reverse proxy, režim host.
- **[Časté otázky a řešení potíží](docs/cs/faq.md)**
- **[Historie změn](CHANGELOG.md)**

## Soukromí

HB Cluster **nesbírá žádnou telemetrii**. Manager se připojuje jen ke GitHubu (kontrola aktualizací, Docker obrazy, sady s kódovacími nástroji). Workery komunikují jen s vaším Managerem; Windows worker navíc doinstaluje Python z wingetu nebo python.org, pokud chybí.

## Plánovaný vývoj

- **Příprava bez bety** – až jí projde víc disků a filmů; totéž Smart Pre-Mux.
- **Preset podle obrazu** – navrhnout *Analog*, nebo *Digital* podle samotného filmu (zrno, šum), ne jen podle roku.
- **Doporučené sloty grafiky** – podle krátkého testu, jako to už umí sloty procesoru; vlastní hodnoty zůstanou.
- **TrueNAS a Unraid** – vyzkoušená instalace a hotové šablony.
- **Režim Turbo** – rozdělit jeden dlouhý film na části, převést je na všech workerech najednou a spojit.
- **ARM** – opustit betu po dalším testování na skutečných zařízeních (Raspberry Pi, ARM NAS).

## Podpora

Pokud vám HB Cluster šetří čas, můžete mi koupit kafe (nebo večerní pivo):

[![Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/maseklab)

Našli jste chybu nebo máte nápad? Založte [issue](https://github.com/maseklab/hb-cluster/issues). Bezpečnostní problémy prosím hlaste neveřejně – viz [SECURITY.md](SECURITY.md).

## Licence a nástroje třetích stran

**HB Cluster** (HB Manager a HB Worker) je šířen pod licencí **[MIT](LICENSE)** – © 2026 MasekLab / Petr Mašek.

Software je poskytován **„tak, jak je“**, bez jakékoli záruky. Používáte ho na vlastní riziko; před smazáním originálů vždy zkontrolujte převedené soubory. Autor neodpovídá za ztrátu dat, poškozené soubory ani opotřebení hardwaru při dlouhé a vysoké zátěži.

HB Cluster je samostatný nástroj pro řízení převodů. Kódovací nástroje třetích stran sestavuje z jejich neupravených oficiálních zdrojů GitHub Actions v tomto repozitáři a vydává je jako sady nástrojů (vydání `tools-…` i s kompletními zdrojovými kódy); Manager si je stahuje odtud. Zůstávají majetkem svých autorů a řídí se vlastními licencemi:

- [HandBrake / HandBrakeCLI](https://handbrake.fr/) – GPL-2.0
- [FFmpeg / FFprobe](https://ffmpeg.org/) – LGPL-2.1+ (vlastní sestavení bez částí pod GPL)
- [MKVToolNix](https://mkvtoolnix.download/) (`mkvmerge`, `mkvpropedit`) – GPL-2.0
- [7-Zip](https://www.7-zip.org/) (`7z`, `7zz`) – LGPL-2.1+ / BSD-3-Clause
- Webové rozhraní: [Vue.js](https://vuejs.org/), [SortableJS](https://sortablejs.github.io/Sortable/), [Tailwind CSS](https://tailwindcss.com/) – MIT
- Python a jeho knihovny (FastAPI, Uvicorn, SQLAlchemy, Pydantic, Requests, psutil, Pillow, smbprotocol, py_webauthn …) – PSF / MIT / BSD / Apache-2.0; Windows worker instaluje oficiální [Python pro Windows](https://www.python.org/) (licence PSF)
- Docker obrazy vycházejí z Debianu (`python:3.11-slim-bookworm`); zdrojový kód každého obsaženého balíčku Debianu najdete na [sources.debian.org](https://sources.debian.org/)

Úplný seznam s názvy licencí a odkazy na zdrojové kódy je v souboru **[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)**.

HB Cluster není nijak spojen s projekty HandBrake, FFmpeg, MKVToolNix ani 7-Zip, ani jimi není schválen či sponzorován. Všechny názvy produktů a ochranné známky patří jejich vlastníkům.

---

<sub>**Jak vzniká:** HB Cluster je hobby projekt jednoho člověka. Vznikl s velkou pomocí AI asistentů pro programování (Claude, Gemini) a měsíce ho testuji na vlastním clusteru Windows a Linux počítačů, na kterém jsem převedl stovky filmů. Každé vydání sám kontroluji, testuji a udržuji.</sub>
