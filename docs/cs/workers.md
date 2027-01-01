# Workery

[← README](../../README.cs.md) · [English](../workers.md)

**Worker** je počítač, který převádí. Můžete kombinovat počítače a notebooky s Windows s Linux servery v Dockeru; každý worker dostává úlohy od Manageru podle svých **slotů** a nastavení.

> **Doporučení:** workery vytvářejte z Manageru – **Workery → +** (nebo 2. krok úvodního průvodce). Manager za vás vyplní svou adresu, jméno workeru, sdílené složky i SMB přihlášení.

## Windows worker

**Z Manageru (doporučeno)**
1. **Workery → +** → *Windows*: zadejte jméno workeru, sdílené složky (UNC cesty, např. `\\nas\video\inputs`; na počítači bez přístupu k NASu je nechte prázdné, přenos pak jde přes Manager) a kdy se má worker spouštět:
   - **Ručně** – poklepáním na `HBWorker.exe`, když chcete převádět.
   - **Po přihlášení** – spustí se po přihlášení do Windows a běží v oznamovací oblasti u hodin.
   - **Před přihlášením – dočasně nedostupné (od 2.12.3).** Běželo jako naplánovaná úloha typu „S4U“ (bez uloženého hesla k Windows). Windows mají známou chybu, kvůli které při takové úloze mizí uživateli uložená hesla: aplikace a prohlížeče vás odhlásí a síťové disky se přestanou připojovat. Workery, které tento režim používaly, se po aktualizaci samy přepnou na *Po přihlášení* a úlohu odstraní (Windows se jednou zeptají na povolení). Vrátí se, až bude bezpečná náhrada bez S4U.
2. **Stáhněte předvyplněný `.zip`**, rozbalte ho kamkoli (např. `C:\HBWorker`) a spusťte `HBWorker.exe` – nebo zkopírujte jednořádkový instalační příkaz do **Příkazového řádku (`cmd`)**.
3. Se zapnutým schvalováním workerů nechte zaškrtnuté **Předschválit tento worker (platí 1 hodinu)** – worker spuštěný do hodiny se schválí sám.

`HBWorker.exe` podepisuje váš vlastní Manager (každý Manager si vytvoří vlastní podpisový klíč v `/data/certs/` – v tomto repozitáři žádný soukromý klíč není). Potřeba je **Python**: spouštěč najde už nainstalovaný, a jen když žádný nenajde, nainstaluje sám nejnovější Python (přes winget, jinak z python.org – spustí se jen instalátor s platným podpisem Python Software Foundation).

**Z GitHub Releases** – stáhněte [`HB-Worker-Windows.zip`](https://github.com/maseklab/hb-cluster/releases/latest/download/HB-Worker-Windows.zip), rozbalte ho a spusťte `HBWorker.exe`. Okno prvního spuštění samo najde Manager v síti (UDP 8383) a jeho adresu ověří – **Najít** hledá znovu, nebo adresu zadejte ručně.

**Okno workeru** vypadá jako Manager v prohlížeči, ve stejném barevném tématu, a má tři záložky. Příjem úloh, režim výkonu, *Pozastavit převody* a *Ukončit* jsou vždy nahoře, vytížení počítače dole.
- **Převody** – každá úloha má kartu: film, zdroj, co worker právě dělá, rychlost a zbývající čas. Když je potřeba něco udělat (složky nejsou dostupné, worker čeká na schválení, odpovídá jiný Manager), pruh nahoře řekne co a má u sebe správné tlačítko.
- **Nastavení** – *Připojení* (adresa Manageru, jméno workeru, složky Inputs a Outputs; *Složky z Manageru* doplní ty nastavené v Manageru; ukládá se tlačítkem *Uložit a ověřit*), *Spouštění a okno*, *Výkon a spánek* (režim výkonu i s vybranými jádry, bránění uspání, buzení), *Příprava* (pomoc se skeny a náhledy) a *Program* (test grafiky, složka workeru, odinstalace). Vše kromě připojení se uloží hned.
- **Log** – stejný log jako *Živé logy* v Manageru, s filtrem na převody a chyby.

**Když počítač vypínáte nebo uspáváte a když worker ukončíte**, řekne to worker nejdřív Manageru. Jeho úlohy se hned vrátí na začátek fronty, může je převzít jiný worker a neúspěšný pokus se nepočítá; karta workeru ukáže důvod. Po probuzení počítače worker v převodu pokračuje, pokud si úlohu mezitím nikdo nevzal. Hotový film, který worker ještě nestihl uložit do Outputs, zůstane na jeho disku a uloží se po příštím spuštění. Stejně se chová Linux worker při zastavení kontejneru. Výpadek proudu nebo sítě worker ohlásit nemůže – tam Manager čeká 5 minut jako dřív.

**Adresa Manageru.** Doma je nejlepší adresa s IP: `http://<IP serveru>:8383`. Přes doménu (reverse proxy, Cloudflare) ji zadejte jako v prohlížeči: `https://hb.example.com`, bez portu 8383 – proxy poslouchá na svém. Když na zadané adrese Manager neodpovídá, worker sám zkusí její druhou podobu a pamatuje si i adresy, přes které už fungoval: notebook tak přejde mezi domovem a jiným místem a worker obejde proxy, která zrovna neběží. Přijme vždy jen váš vlastní Manager (podle jeho ID).

## Linux worker (Docker)

Na počítači s Windows použijte Windows worker – Linux worker v Dockeru na Windows (WSL, Docker Desktop) nepodporujeme.

V Manageru zvolte **Workery → +** → *Linux* a zkopírujte vygenerovaný compose (Portainer, Dockge nebo `docker compose`). Pro představu vypadá takto:

```yaml
services:
  hb-worker-1:
    image: ghcr.io/maseklab/hb-worker:latest
    container_name: hb-worker-1
    restart: unless-stopped
    environment:
      - WORKER_NAME=Linux-Worker-1             # jméno zobrazené v Manageru
      - MANAGER_URL=http://192.168.1.100:8383  # adresa vašeho Manageru
      - TZ=Europe/Prague
    volumes:
      - ./data:/data                           # temp, nástroje a log workeru (NAS/Portainer: absolutní cesta)
      - /mnt/nas/inputs:/inputs:ro             # bez přístupu k NASu oba řádky vynechte –
      - /mnt/nas/outputs:/outputs              # přenos pak jde přes Manager
      # - /mnt/nvme/hb_temp:/temp              # volitelné: samostatný rychlý disk pro dočasné soubory
      - /var/run/docker.sock:/var/run/docker.sock  # volitelné: automatické aktualizace workeru
    labels:
      - "com.centurylinklabs.watchtower.enable=false"
```

**Každý worker potřebuje vlastní datovou složku (`/data`).** Dva kontejnery se stejnou složkou by sdílely klíč workeru, nastavení i Temp – druhý proto 60 s počká, důvod zapíše do `docker logs` a skončí; Docker ho později zkusí spustit znovu. Pro víc workerů na jednom stroji dejte každému vlastní složku, např. `/opt/hb_worker/linux-worker-1` a `/opt/hb_worker/linux-worker-2`. Totéž platí pro samostatný disk na Temp (`/temp`): každý worker potřebuje vlastní podsložku, např. `/mnt/nvme/hb_temp/linux-worker-1` – compose z Manageru to udělá sám.

Worker uklízí jen své vlastní dočasné soubory. Když složka, kterou mu dáte jako Temp (např. `/temp` nebo vlastní složka Temp u Windows workeru), už obsahuje jiné soubory, worker si v ní založí podsložku `HB_Temp` a pracuje jen v ní – ostatní soubory zůstanou netknuté.

Když je složka *Outputs* na stejném počítači jako worker, přidejte `PUID`, `PGID` a `UMASK`, ať hotové filmy patří vám, a ne rootovi – viz [NAS → Komu patří hotové filmy](nas.md#komu-patří-hotové-filmy). Na té stránce je i postup pro Unraid a TrueNAS.

S namapovaným `docker.sock` se worker aktualizuje sám – stáhne nový obraz a znovu vytvoří svůj kontejner. Bez něj aktualizujte ručně: `docker compose pull && docker compose up -d`.

### Grafika (beta)

Linux worker na počítači x86-64 umí převádět na grafice **NVIDIA** (NVENC) nebo **Intel** (Quick Sync). Ve **Workery → +** → *Linux* zvolte *Grafika pro převody* a Manager doplní do compose správné řádky:

- **Intel** – kontejner dostane zařízení grafiky. Obraz workeru obsahuje ovladač Intel media a runtime oneVPL, které HandBrake potřebuje. Nejnovější grafiky Intel (Arc, Core Ultra) mohou potřebovat novější ovladač, než má obraz. Ověření na počítači: `ls /dev/dri` musí vypsat `renderD128`.
  ```yaml
      devices:
        - /dev/dri:/dev/dri
      cap_add:                  # volitelné: celkové vytížení grafiky Intel na kartě workeru – viz níže
        - PERFMON
  ```
- **NVIDIA** – nejdřív na počítač nainstalujte ovladač NVIDIA a [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html). Ověření: `docker run --rm --gpus all ubuntu nvidia-smi` vypíše grafiku. Pak:
  ```yaml
      deploy:
        resources:
          reservations:
            devices:
              - driver: nvidia
                count: all
                capabilities: [gpu]
  ```
  U `docker run` je to `--gpus all`. Obraz workeru si říká o video část ovladače (`NVIDIA_DRIVER_CAPABILITIES=compute,video,utility`) – v compose ji nepřepisujte.
- **AMD** – na Linuxu HandBrake kóduje na AMD jen přes AMF z proprietárního ovladače AMD, který v obrazu workeru není. Zvolte *Žádná*: worker převádí na procesoru a jeho karta i tak ukazuje vytížení grafiky AMD.

Na počítači s grafikou Intel i NVIDIA (třeba notebook) zvolte obě: compose dostane obě části a worker převádí na obou grafikách, každá má vlastní sloty.

Po startu worker vyzkouší kodéry grafiky – viz část *Grafika* na kartě workeru. Znovu je vyzkouší sám, když HandBrakeCLI začne nabízet jiné kodéry, třeba po předání grafiky kontejneru. Když má počítač grafiku, kterou kontejner nemůže použít, ukáže *Jak zapnout* na kartě řádky do compose ke zkopírování; když HandBrakeCLI kodéry grafiky nenabízí, karta ukáže jeho důvod. Bez oprávnění PERFMON ukáže *Jak zapnout* u pruhu vytížení grafiky Intel řádek, který chybí; na Debianu je navíc potřeba jedno nastavení počítače (viz *Celkové vytížení grafiky Intel* níže). Změny v compose platí až po novém vytvoření kontejneru (`docker compose up -d`, v Portaineru nebo Dockge stack znovu nasaďte) – restart nechá staré nastavení.

Když dekódování na grafice selže hned na začátku převodu, worker film převede znovu s dekódováním na procesoru a dál dekóduje procesorem (karta ukazuje *dekóduje procesor*), dokud se nezmění HandBrake nebo ovladač grafiky nebo dokud nekliknete na *Otestovat znovu*. Worker také po každém převodu zkontroluje, jestli grafika nevynechala snímky – některé grafiky to u některých formátů dělají, HandBrake při tom hlásí úspěch a film by se zasekával. Takový film převede znovu s dekódováním na procesoru (úloha má štítek *převedeno znovu*) a tento formát pak na tomhle počítači čte procesorem, třeba *H.265 10-bit: dekóduje procesor*; ostatní formáty čte dál grafika. ARM workery převádějí jen na procesoru.

#### Celkové vytížení grafiky Intel (volitelné)

Bez něj karta workeru ukazuje jen vytížení převody HB Clusteru. Potřeba jsou dva kroky, oba:

1. **Compose:** řádky `cap_add: - PERFMON` z příkladu pro Intel výše – doplní je volba *Ukazovat celkové vytížení grafiky Intel* ve *Workery → +* (jádro Linux 5.8 a novější). Potom kontejner vytvořte znovu (`docker compose up -d`, v Portaineru nebo Dockge stack znovu nasaďte) – restart nechá staré nastavení.
2. **Počítač, jednou:** v terminálu přímo na počítači (ne v kontejneru) spusťte `cat /proc/sys/kernel/perf_event_paranoid`. Když vypíše `3` nebo víc – Debian má `3` –, jádro dá čítače jen procesům s plnými právy správce (CAP_SYS_ADMIN) a PERFMON nestačí. Nastavte `2`, výchozí hodnotu samotného jádra Linux:
   ```bash
   echo 'kernel.perf_event_paranoid = 2' | sudo tee /etc/sysctl.d/60-perf-event-paranoid.conf
   sudo sysctl -p /etc/sysctl.d/60-perf-event-paranoid.conf
   ```
   První příkaz nastavení uloží i pro další starty počítače, druhý ho použije hned. S hodnotou `2` smějí uživatelé bez práv správce měřit jen své vlastní programy, jádro ani celý procesor ne.

Který krok chybí, nemusíte hádat: *Jak zapnout* u pruhu vytížení na kartě workeru ukáže jen to, co je potřeba – řádky do compose, příkazy pro počítač, nebo obojí – připravené ke zkopírování.

Ověření: `cat /proc/sys/kernel/perf_event_paranoid` vypíše `2` (nebo méně) a `docker inspect -f '{{.HostConfig.CapAdd}}' hb-worker-1` (s názvem vašeho kontejneru) vypíše `[CAP_PERFMON]`. Po nastavení počítače worker čítače zkusí znovu do minuty (jinak každých 10 minut), takže se celkové vytížení na kartě workeru pak ukáže samo – nastavení počítače restart nepotřebuje. Vrácení: `sudo rm /etc/sysctl.d/60-perf-event-paranoid.conf` a `sudo sysctl -w kernel.perf_event_paranoid=3`.

## ARM (arm64) – beta

Manager i Linux worker běží také na **64bitovém ARM** (arm64 / aarch64) – například na Raspberry Pi 4 / 5 s 64bitovým systémem nebo na ARM NAS. Obrazy jsou stejné (`ghcr.io/maseklab/hb-manager`, `ghcr.io/maseklab/hb-worker`, stejné značky); Docker si sám vybere ten správný, compose zůstává stejný. ARM a x86 workery jde v jednom clusteru kombinovat.

- **ARM workery mají v sadě nástrojů vlastní platformu** (Linux ARM64). Manager ji stáhne, jakmile se připojí první ARM worker (minuta či dvě); nástrojů pro x86 se to nedotkne. Monitoring → Nástroje ukazuje nástroje ARM64 zvlášť.
- **Dokud nástroje nemá, ARM worker nedostává filmy** (na záložce Workery svítí *Čeká na nástroje*) – stejné pravidlo jako pro každý jiný worker, takže všechny workery převádějí stejnými verzemi.
- **32bitový ARM** (například 32bitový Raspberry Pi OS) podporovaný není.
- **Proč beta:** ARM se automaticky testuje u každého vývojového sestavení na skutečném ARM stroji (Manager, worker, sada nástrojů, zkušební převod), ale na skutečných domácích zařízeních zatím běžel málo. Cokoli, co nefunguje, prosím nahlaste v [Issues](https://github.com/maseklab/hb-cluster/issues).

Počítejte s mnohem nižší rychlostí než u stolního PC: x265 na Raspberry Pi 5 převádí 1080p rychlostí nanejvýš několika snímků za sekundu. ARM zařízení se nejlépe hodí jako další worker nebo jako stále zapnutý Manager.

## Sloty, výkon a priorita

Karta workeru má dvě části: **Procesor** (vytížení procesoru a paměti, sloty, *Rozlišení*, režim výkonu, *Upřednostnit 4K*) a **Grafika** (každá grafická karta s vytížením, s pamětí grafiky, pokud má vlastní, se sloty a s kodéry, které si vyzkoušela). V pruzích vytížení je šedě celý počítač nebo karta a modře převody HB Clusteru.

- **Sloty** – úloha zabere sloty podle cílového rozlišení: **4K = 4**, **1080p = 2**, **SD / 720p = 1**. Worker pro 4K má ve výchozím stavu 4 sloty (1× 4K, 2× 1080p, 4× SD…), worker pro 1080p 2, worker jen pro SD 1. Změníte to na kartě workeru. Nastavení *Rozlišení* určuje, jaké úlohy worker bere pro převod na procesoru; úlohy pro grafiku řídí sloty jednotlivých grafických karet níže. Se zapnutou [chytrou frontou](encoding.md#chytrá-fronta) se *Rozlišení* nepoužije a o tom, kam půjde 4K, rozhoduje plán; na workeru s méně než 4 sloty běží samo.
- **Režim výkonu** (karta workeru v Manageru nebo okno workeru):
  - **AUTO** – na Windows ECO, když s počítačem pracujete, a FULL po 3 minutách nečinnosti; na Linuxu FULL.
  - **FULL** – všechna vlákna, snížená priorita.
  - **ECO** – méně vláken a nižší priorita; počítač zůstane použitelný.
  - **NIGHT** – FULL v noci, jinak ECO (nebo úsporná jádra). Výchozí hodiny jsou 22:00–6:00, změníte je u každého workeru zvlášť na jeho kartě. Platí místní čas workeru, v kontejneru ten nastavený přes `TZ`.
  - **HYBRID ECO** – jen úsporná jádra u procesorů s P- a E-jádry.
  - **CUSTOM** – výběr konkrétních jader (P-jádra / E-jádra / SMT); výběr jader se na kartě workeru ukáže, když CUSTOM zvolíte.
- **Sloty grafiky** – kolik úloh běží najednou na grafické kartě, pro každou kartu zvlášť (výchozí 1, 0 = karta úlohy nebere). Jsou oddělené od slotů procesoru výše – viz [Převod na grafické kartě](encoding.md#převod-na-grafické-kartě-beta).
- **Upřednostnit 4K** – worker bere nejdřív úlohy ve 4K. Se zapnutou [chytrou frontou](encoding.md#chytrá-fronta) se nepoužívá.
- **Příjem úloh** – worker s vypnutým příjmem dokončí rozpracované úlohy a nové už nebere. **Zastavit** jeho rozpracované úlohy hned zruší a příjem vypne.

## Test rychlosti a doporučené nastavení

Kolik převodů naráz se vyplatí a jestli se počítač hodí na 4K, je na každém stroji jiné. HB Cluster to zjistí krátkým testem: worker dvě až čtyři minuty převádí ukázku, kterou si sám vyrobí – napřed jednou, potom dvakrát naráz, na velkém procesoru i třikrát a čtyřikrát a nakonec na každé grafice – a výsledek zahodí. Inputs ani Outputs se nedotkne.

- **Nový worker** se otestuje hned po prvním přihlášení, ještě před prvním filmem, a podle výsledku se mu nastaví *Sloty* a *Rozlišení*. *Nastavím ručně* na jeho kartě test přeskočí, a co mezitím změníte sami, zůstane. Pro všechny ho vypnete v *Nastavení → Obecné → Rozšířené možnosti → Otestovat nový worker*.
- **Workery, které už máte,** se samy nemění. *Otestovat* na kartě workeru změří i je – až doběhnou rozdělané převody – a potom jen nabídne *Použít doporučené*.
- **Na kartě je napsané,** jak rychle by se převáděl běžný film v 1080p, o kolik víc udělají dva převody naráz a proč se počítač nedoporučuje na 4K: má málo paměti (méně než asi 12 GB), nebo by na něm film ve 4K trval déle než hranice chytré fronty (24 hodin).
- **Grafika** dostane doporučené sloty taky: tolik, kolik převodů naráz ještě něco přidá. Grafiku s 0 sloty test vynechá.
- **AVX-512:** mají ho novější procesory AMD Ryzen (od řady 7000) a některé od Intelu, x265 ho ale sám nepoužije, protože starší procesory Intel zpomaloval. Kolik přidá, je různé – na řadě Ryzen 9000 asi 6 %, na řadě 7000 skoro nic – proto ho test vyzkouší, a když je rychlejší, worker s ním od té chvíle převádí H.265 na procesoru. Obraz i velikost zůstanou úplně stejné. Preset, který má v možnostech kodéru vlastní `asm=`, si ho nechá.
- **Odhady času a [chytrá fronta](encoding.md#chytrá-fronta)** s naměřenou rychlostí počítají hned, takže nový worker znají ještě dřív, než dokončí první film.
- Když se změní procesor nebo paměť, karta navrhne otestovat znovu.

## Probuzení počítače

Počítač, který spí nebo je vypnutý, jde z Manageru probudit po síti (Wake on LAN) – ikonou slunce na kartě workeru, v *Monitoringu*, nebo rovnou z rady v *Plánu* chytré fronty. Signál posílá Manager a k němu i workery, které jsou online, takže to funguje i s Managerem v síti bridge Dockeru.

- **Počítač to musí mít povolené:** připojte ho kabelem (přes Wi-Fi to většinou nejde), v BIOSu (UEFI) zapněte *Wake on LAN* a ve Windows otevřete *Správce zařízení → síťová karta → Řízení spotřeby → Povolit tomuto zařízení probouzet počítač*. Nastavení Windows worker kontroluje sám; když je vypnuté, ikona to napíše.
- **Ze spánku** worker pokračuje do minuty. **Vypnutý počítač** se jen zapne, worker se spustí až po přihlášení do Windows. Když se počítač do pár minut neozve, jeho karta to ukáže.
- Manager musel worker od verze 2.19 aspoň jednou vidět; adresu jeho síťové karty si pamatuje.

Windows worker, který nechá počítač usnout, ho také sám každou půlhodinu probudí a podívá se po práci (*Nastavení → Výkon a spánek*).

## Aktualizace

Manager nabídne novou verzi (nebo ji sám nainstaluje), až jsou vydané obrazy Manageru i workeru stejné verze. **Windows workery** si nové soubory stáhnou z Manageru, **Linux workery** se znovu vytvoří z nového obrazu. Worker vždy dokončí rozpracovanou úlohu a aktualizuje se dřív, než si vezme další.

Před přepnutím se nová verze zkusmo načte v samostatném procesu (Linux a Manager: dočasný kontejner bez sítě a svazků). Po přepnutí musí naběhnout: Manager do 60 s odpovídat na portu 8383, Linux worker ohlásit, že běží (nebo 60 s běžet bez pádu), Windows worker do 2 minut otevřít okno. Jinak se automaticky vrátí předchozí verze (Windows ze záloh `app\*.prev`) a další automatický pokus přijde až za 6 hodin. Po úspěšné aktualizaci se smaže předchozí obraz HB, pokud ho nepoužívá jiný kontejner.

Když se aktualizuje Manager, chvíli neodpovídá (obvykle do minuty). Workerům to řekne předem: rozdělané převody běží dál, Windows worker místo chyby ukáže *Manager se aktualizuje* a do logu pak napíše, s jakou verzí se Manager vrátil. Když se Manager neozve ani do 5 minut, worker to hlásí jako výpadek.

Když se aktualizace nepovede z jiného důvodu (žádný novější obraz, chyba stažení), další pokus přijde za 5–15 minut; po druhém neúspěchu stejné verze až za 6 hodin. **Aktualizovat teď** na kartě workeru čekání přeskočí (pracující worker nejdřív dokončí převody). Ruční aktualizace Manageru v Nastavení → O aplikaci a aktualizace funguje také hned.

Linux worker stahuje obrazy jen ze svého kanálu (`:latest` nebo `:dev`) a sám ho nikdy nepřepne. Když se jeho kanál liší od Manageru, karta workeru ukáže **Jiný kanál než Manager**; pro přepnutí změňte tag obrazu ve svém stacku. Používejte `:latest` (stabilní vydání); `:dev` se sestavuje z každé změny ve větvi `dev` a je jen na testování.
