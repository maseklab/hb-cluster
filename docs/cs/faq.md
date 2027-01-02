# Časté otázky a řešení potíží

[← README](../../README.cs.md) · [English](../faq.md)

**Worker se hlásí jako offline.**
Zkontrolujte, že worker dosáhne na adresu Manageru (`MANAGER_URL` u Linuxu, adresa v okně Windows workeru) a že port **8383** neblokuje firewall. Podívejte se do logu workeru – **Živé logy** v Manageru, `docker logs <kontejner>` u Linux workeru nebo log v okně Windows workeru.

**Nový worker nedostává žádné úlohy.**
Pokud je zapnuté přihlášení (a s ním schvalování workerů), čeká na vás – viz oranžový štítek v hlavičce nebo horní část záložky **Workery**. První minuty se také může měřit jeho rychlost, na kartě je to napsané ([test rychlosti](workers.md#test-rychlosti-a-doporučené-nastavení)). Zkontrolujte i to, že má zapnutý **příjem úloh** a volné sloty. *Nevidí složky* na jeho kartě znamená, že se worker nedostane do složek Inputs a Outputs – viz další otázka.

**Worker stojí, i když ve frontě něco čeká.**
Se zapnutou [chytrou frontou](encoding.md#chytrá-fronta) to může být záměr – na kartě workeru je *Stojí záměrně* a čekající filmy budou na jiných strojích hotové dřív. Jinak zkontrolujte na jeho kartě *Rozlišení* a sloty a jestli úlohy nemají nastavené *Jen na…* jiný worker.

**Windows worker nemá přístup ke složkám na NASu.**
Zadejte SMB účet v **Nastavení → Úložiště a síť** (*Nastavit / Změnit SMB účet → Uložit a otestovat*, případně *Otestovat SMB & Uložit cesty*). Složky se zadávají jako UNC cesty, např. `\\nas\video\inputs` (chybějící `\\` na začátku se doplní samo). Worker, který své složky minutu nevidí, zatím pracuje přes Manager, jen pomaleji – na kartě je pak oranžově *Přes Manager*. Když počítač k NASu přístup vůbec nemá, smažte v okně workeru obě složky (**Nastavení → Připojení**, *Uložit a ověřit*) a worker je přestane hledat.

**Hotové filmy přes síť nejdou přejmenovat ani smazat.**
Worker běží v kontejneru jako root, takže na počítači, kde je i složka *Outputs*, filmy patří rootovi. Dejte workeru i Manageru proměnné `PUID`, `PGID` a `UMASK` – viz [NAS → Komu patří hotové filmy](nas.md#komu-patří-hotové-filmy).

**Přestaly mi fungovat vlastní síťové disky na stejný NAS (chyba Windows 85 nebo 1219).**
Windows dovolí k jednomu názvu serveru jen jedno přihlášení. Pokud máte na NAS namapované disky (např. `Z:` → `\\nas\video`) a worker se k témuž serveru přihlásí SMB účtem z Manageru, jedno z obou připojení Windows odmítne. Použijte pro stejný NAS na každém místě jiný název: v HB Clusteru zadejte IP adresu (`\\192.168.1.10\video\inputs`) a pro své síťové disky nechte název serveru (`\\nas\...`), nebo obráceně. Windows je pak bere jako dva různé servery. Windows worker to dělá sám: když najde vaše síťové disky na stejný název NASu s jiným účtem, připojí se k NASu pod jiným názvem (IP adresou, nebo názvem NASu nalezeným v síti) a napíše to do logu.

**Windows SmartScreen varuje před `HBWorker.exe`.**
Balíček z **vašeho Manageru** (*+ Přidat worker*) je podepsaný vlastním (self-signed) certifikátem vašeho Manageru. Protože tento certifikát není ve Windows ve výchozím stavu v důvěryhodných kořenových certifikátech, SmartScreen může u `.zip` staženého prohlížečem stále varovat (*Další informace → Přesto spustit*, nebo před rozbalením u `.zip` přes *Vlastnosti → Odblokovat*). Jednořádková instalace přes `cmd` se tomuto varování prohlížeče vyhne automaticky; případně můžete certifikát `app\maseklab_codesign.cer` naimportovat do důvěryhodných certifikátů Windows.

**Nastavení → Zabezpečení píše, že Manager nevidí skutečné adresy zařízení.**
Manager běží v bridge síti na systému, který adresy klientů skrývá za bránou Dockeru. Spusťte ho s `network_mode: host` – viz [Zabezpečení](security.md#přístup-zvenku--doporučené-nastavení).

**Aktualizace se „ještě připravuje“.**
Nová verze Manageru je vydaná, ale obraz workeru stejné verze zatím ne. Manager aktualizaci nabídne, jakmile budou oba; nemusíte nic dělat.

**Zapomněl jsem heslo do webu.**
Ve složce `/data` Manageru vytvořte prázdný soubor `reset_admin_password` a počkejte 10 sekund – přihlášení se vypne.

**Místo webu vidím „Tenhle název tu neznáme“.**
Bez hesla odpovídá Manager prohlížeči jen na IP adrese, pod názvem z vaší sítě a pod názvy, které povolíte – cizí stránka se k němu tak nedostane. Otevřete ho jednou jako `http://<IP serveru>:8383` a v **Nastavení → Zabezpečení** stiskněte u názvu **Povolit**, nebo zapněte přihlášení do webu. Podrobnosti: [Zabezpečení](security.md#ochrana-před-cizími-weby).

**Co znamenají barvy?**
Ve webu i v okně Windows workeru totéž: **zelená** běží, hotovo nebo online · **tyrkysová** přenos souborů (kopie, Pre-Mux, ukládání) · **oranžová** pozastaveno nebo je potřeba vaše pozornost · **červená** chyba · **modrá** čeká ve frontě, výběr a tlačítka · **indigová** worker spí, nebo hotový film čeká na vypnutý worker · **fialová** aktualizace · šedá jen údaj. Barevná témata v **Nastavení → Vzhled** mění pozadí, význam barev nikdy.

**Běží to na Raspberry Pi?**
Ano, v betě: Manager i Linux worker běží na 64bitovém ARM (Raspberry Pi 4 / 5 s 64bitovým systémem, ARM NAS). Viz [ARM (beta)](workers.md#arm-arm64--beta). Když se připojí první ARM worker, Manager stáhne nástroje pro ARM (minuta či dvě); do té doby worker ukazuje *Čeká na nástroje*.

**Kde najdu logy?**
Na záložce **Živé logy** (Manager i všechny workery, v čase vašeho prohlížeče). Na disku: `cluster_manager.log` a `cluster_workers.log` v `/data` Manageru, `worker.log` v `/data` Linux workeru, `app\cluster_debug.log` ve složce Windows workeru. Manager zapisuje svůj log v UTC, pokud jeho kontejneru nenastavíte `TZ`.

**Úloha pro grafiku čeká se štítkem „Není worker pro …“ (nebo se jménem workeru).**
*Není worker pro …* znamená, že ten kodér si nevyzkoušel žádný worker. Štítek se jménem workeru říká, co tomu workeru brání – spí, je offline, má vypnutý příjem úloh, má 0 slotů té grafiky, má kodér po chybě pozastavený, nebo čeká na aktualizaci – worker nejdřív dokončí rozběhnuté převody, aktualizuje se a teprve pak si vezme další úlohu (podrobnosti po najetí myší). Úlohu dostane jen worker, který si přesně ten kodér vyzkoušel. Podívejte se na část **Grafika** na kartě workeru (záložka Workery): je kodér zelený, má ta karta sloty větší než 0 a má worker zapnutý příjem úloh? Linux worker na grafice zatím převádět neumí. Po aktualizaci ovladače použijte **Otestovat znovu**.

**Úloha pro grafiku není o moc rychlejší.**
HandBrake čte zdroj jen tak rychle, jak převádí. Na pomalém nebo vzdáleném připojení (VPN, jiná budova) brzdí síť, ne grafika – v Monitoringu to poznáte podle téměř nevytíženého video kodéru. U takového workeru zapněte **Kopírovat zdroj na lokální disk**.

**Jde to i bez NASu?**
Ano. Workery bez sdílených složek i ty, které své složky nevidí, dostávají zdroj a posílají výsledek přes Manager (HTTP relay) – nic se nezapíná. Když nechcete, aby notebook stahoval filmy přes pomalé připojení, vypněte na něm *Příjem úloh*.

**Jak zobrazit HB Cluster na dashboardu Homepage?**
Přidejte službu s widgetem `customapi` z Homepage. Čte `GET /api/stats` z Manageru – jen počty online workerů a úloh, čitelné bez přihlášení (viz další otázka). Místo `<manager>` doplňte adresu svého Manageru:

```yaml
- HB Cluster:
    icon: https://cdn.jsdelivr.net/gh/maseklab/hb-cluster@main/docs/brand/icons/hb-cluster.svg
    href: http://<manager>:8383
    description: Distribuované kódování videa
    widget:
      type: customapi
      url: http://<manager>:8383/api/stats
      mappings:
        - field: online_workers
          label: Online workery
        - field: running_jobs
          label: Běží
        - field: waiting_jobs
          label: Ve frontě
```

Další pole: `total_active` (běžící a čekající úlohy dohromady), `jobs_4k` a `jobs_1080p` (kolik z nich je ve 4K / pod 4K).

Ikona se načítá z tohoto repozitáře. V [docs/brand/icons](../brand/icons/) jsou čtyři varianty, každá jako SVG a jako PNG 512 × 512: `hb-cluster` (barevná, na tmavé pozadí), `hb-cluster-on-light` (barevná, na světlé pozadí), `hb-cluster-white` a `hb-cluster-black`. Aby dashboard nezávisel na internetu, zkopírujte soubor do složky s ikonami Homepage (připojené jako `/app/public/icons`) a použijte `icon: /icons/hb-cluster.svg`.

**Po zapnutí přihlášení přestal fungovat widget v Homepage / Homarr.**
`GET /api/stats` je čitelný bez přihlášení, pokud jste v **Nastavení → Zabezpečení** nevypnuli *Souhrn stavu pro dashboardy bez přihlášení*.

**Worker píše „Jiný Manager – nic nepřijímám“.**
Worker je navázaný na jiné ID Manageru, než má Manager, který teď odpovídá na jeho adrese (např. po přeinstalaci Manageru s prázdným `/data`). Je-li tento Manager ten správný, navažte worker znovu – viz [Workery zůstávají u svého Manageru](security.md#workery-zůstávají-u-svého-manageru).

**Můžu film přidat, i když se ještě kopíruje nebo stahuje?**
Ano. HB Cluster pozná, že zdroj ještě není celý: úloha ve frontě počká a začne sama, *Příprava* film znovu načte, až bude celý. Když kopírování skončilo v půlce, karta úlohy řekne, kolik chybí, a nabídne *Převést i tak*. Platí pro MKV, MP4, obrazy ISO a složky Blu-ray a DVD.

**Můžu po převodu smazat zdroj?**
Worker každý hotový film kontroluje: délku, zvukové stopy a titulky, obraz i vynechané snímky. Oranžový štítek u úlohy v *Dokončených* řekne, na co se napřed podívat – třeba *Kratší o 12 min*, když se zdroj nestáhl celý. HB Cluster sám ve složce Inputs nikdy nic nemaže ani nemění.

**Hotový soubor má v názvu `[ID 1234]`.**
V Outputs už byl soubor stejného jména. HB Cluster existující soubor nikdy nepřepíše, nový proto dostal do názvu ID úlohy; skutečné jméno je v logu i v **Dokončených**.

**Jak obnovím databázi ze zálohy?**
Manager drží denní zálohy (posledních 7) a zálohy před každou aktualizací (poslední 3) ve složce `/data/backup` – stáhnout jdou i v **Nastavení → O aplikaci a aktualizace → Zálohy databáze**. Obnova: zastavte kontejner Manageru, ve složce `/data` smažte `cluster.db`, `cluster.db-wal` a `cluster.db-shm`, nakopírujte tam vybranou zálohu jako `cluster.db` a Manager znovu spusťte.
