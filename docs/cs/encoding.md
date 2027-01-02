# Kódování a funkce

[← README](../../README.cs.md) · [English](../encoding.md)

## Odkud se berou úlohy

**Příprava (beta)** – v Manageru vyberete filmy, složky a Blu-ray nebo DVD disky (složky nebo `.iso`) ze složky Inputs. Manager je načte stejným HandBrake, jaký mají workery, a každý film hned dostane úlohu: preset z tabulky *Který preset kdy* (Nastavení → Příprava), zvuk a titulky podle vašich pravidel stop, odstranění prokládání u prokládaného zdroje a název výstupu podle šablony pro Plex, Jellyfin, Emby nebo Kodi. Disk ukáže své tituly jako MakeMKV – hlavní film, jiné střihy, bonusy, díly seriálu. Úlohy označené *Zkontrolovat* projděte, změňte, co chcete – u víc úloh najednou, nebo u jedné v editoru úlohy s volbami HandBrake GUI – a pošlete je do fronty. Seriál jde do fronty celý nebo po sériích a každá série může mít svůj preset. Řádek série ukazuje zvuk a titulky všech jejích dílů dohromady: stopa, která někde chybí, má počet, třeba *5/6*, a *Jinak* vypíše díly, které se od ostatních liší. U filmu, který už je převedený, třeba i z jiného souboru nebo jiného vydání, to Příprava napíše a počká na kontrolu, aby se omylem nepřeváděl podruhé. Čekající úlohy, i ty z HandBrake, otevře stejný editor tlačítkem *Upravit* ve frontě.

**HandBrake** – HB Cluster si nevymýšlí vlastní nastavení kódování. Úlohy můžete připravit i v desktopovém **HandBrake** – film po filmu s vlastním presetem, RF, ořezem, filtry, zvukovými stopami a titulky, nebo celou složku s jedním presetem – a frontu vyexportujete jako `.json`. Každá úloha si nese přesně tohle nastavení.

Frontu importujete přetažením souboru `.json` kamkoli na stránku Manageru, tlačítkem **+** nad frontou, nebo automaticky z volitelné sledované složky (`/watch_dir`). Manager umí ve frontě najít duplicitní úlohy a uklidit je.

### Preset podle zrna filmu

Film plný zrna potřebuje preset *Analog*, čistému digitálnímu obrazu stačí *Digital*. Rok v názvu je jen odhad: některé filmy z roku 2013 jsou plné zrna a některé z roku 1995 skoro žádné nemají. Příprava ho proto změří. Po načtení filmu přečte worker pět snímků na 12 místech rovnoměrně z celého filmu a spočítá, jak silné je v nich zrno nebo šum; platí prostřední hodnota, takže jedna neobvyklá scéna nerozhodne. Když výsledek vyjde těsně u hranice, změří se dalších 12 míst. Trvá to pár sekund až minutu a zdroj se jen čte. Filmů se měří víc najednou: každý worker, který může pomáhat, vezme až dva, při převodu jeden.

- Sloupec *Preset* ukazuje sílu zrna, například *zrno 1,5 – střední*. V tooltipu je, jak se měřilo a co by vyšlo podle roku. Stejný štítek zůstane u filmu i ve Frontě, v Dokončených a v detailu úlohy.
- Dokud film změřený není, má stav *Měří se zrno* a místo presetu *podle zrna…*. Úloha, kterou pošlete do fronty dřív, na výsledek počká a pak odejde sama (*Do fronty po změření*); když ji otevřete v editoru, odeslání se zruší. Když měření 15 minut nepostupuje, třeba protože jsou všechny workery vypnuté, odejde s presetem podle roku a řekne to log.
- Preset, který jste vybrali sami, se nezmění; tooltip řekne, co by vyšlo podle obrazu.
- Když úloze změníte preset nebo v ní něco upravíte, je v nabídce presetu jako první **Doporučený**. Vrátí preset podle zrna, jeho RF i stopy podle vašich pravidel – v seznamu, v editoru, u vybraných úloh i u celé série.
- U seriálu rozhodnou čtyři díly za celou sérii.
- Film, který změřit nejde, třeba skoro černý, zůstane podle roku.

Pět stupňů najdete v **Nastavení → Příprava → Rozšířené možnosti → Druh obrazu podle zrna**. Každý má svou hranici, druh obrazu a změnu RF, která se přičte k RF presetu (x265 a x264). Změna platí hned pro všechny úlohy v Přípravě, na které jste nesáhli. Stejným přepínačem se měření vypne. Místo *Analog* nebo *Digital* může mít stupeň i **Podle roku**: film do roku, který máte v *Analog do roku*, pak dostane *Analog* a novější *Digital*. Od začátku je tak nastavené jemné zrno, aby ho u starších filmů zůstalo co nejvíc.

| Stupeň | Síla | Typický film |
|---|---|---|
| Čistý obraz | do 0,5 | animace, počítačová grafika |
| Jemné | do 1,0 | většina digitálně natočených filmů |
| Střední | do 1,8 | většina filmů natočených na film |
| Silné | do 3,0 | starší a málo osvětlené filmy |
| Velmi silné | nad 3,0 | nejhrubší zrno, film 16 mm |

Síla je odchylka šumu ve stupních osmibitového jasu, u 4K po zmenšení na 1080p.

### Odhad velikosti

Pod názvem výstupu Příprava ukazuje, jak velký výsledek asi bude. Manager se to učí z vašich hotových úloh – rozlišení, preset, RF, datový tok zdroje a zrno filmu. *Malá úspora* znamená, že výsledek bude mít nejspíš přes tři čtvrtiny zdroje; tooltip pak řekne, s jakým RF by byl výrazně menší. Odhad je přibližný: do rozsahu v tooltipu se vejde osm výsledků z deseti. Otazník u velikosti znamená, že s takovým nastavením kodéru se ještě nepřevádělo – po třech filmech už Manager ví, co to nastavení dělá.

Když v Přípravě vyberete víc filmů, ukáže lišta dole, kolik místa zaberou dohromady. V tooltipu je rozmezí a kolik je v Outputs volno.

### Vyzkoušet nastavení na jednom místě filmu

V editoru úlohy na kartě *Rozměry* zapněte **Skutečný převod**. Worker převede pět vteřin kolem zobrazeného snímku s tím, co je v editoru právě nastavené, a náhled *Po převodu* pak ukáže opravdový výsledek místo jen oříznutého zdroje. Přepněte na *100 %* a podržením obrázku ho porovnejte se zdrojem – hned je vidět, kolik zrna a detailů zůstane. Pod náhledem je datový tok v tomhle místě a po vyzkoušení více míst i průměr. *Vyzkoušet všech 10 míst* je projde samo.

Na zkoušku můžete převést i jen kousek filmu (**Rozsah** v editoru úlohy). Zdroj se pak nepočítá jako převedený: Příprava u něj převedenou část nechá vidět a přidá novou úlohu na celý film se stejným nastavením.

Když změníte RF nebo předvolbu kodéru, místo se převede znovu, a k hodnotám, které už jste zkusili, se vrátíte bez čekání. Ukázku převádí vždycky worker, Manager nikdy, a smí to i během převodů (podle volby *Pomáhat s přípravou úloh*).

### Jak velký bude soubor

Tlačítko **Velikost souboru** na kartě *Video* to změří přímo na tomhle filmu. Worker převede 23 krátkých ukázek z celého filmu, i ze začátku a ze závěrečných titulků, a podle nich se spočítá, kolik zabere obraz celého filmu. Zvuk a titulky se přičtou podle stop, které úloha opravdu ponese – u spousty filmů dělají skoro polovinu souboru. Uvidíte velikost, rozmezí, do kterého se nejspíš trefí, a kolik z toho je obraz, zvuk a titulky. Rozmezí platí aspoň u osmi filmů z deseti, *Zpřesnit* ho zúží. Víc filmů najednou změří **Změřit velikost** v liště pod vybranými filmy v Přípravě, každý na 12 ukázkách.

Ve stejném okně porovnáte i jiná nastavení: nižší a vyšší RF jedním kliknutím, jinou předvolbu kodéru nebo celý preset HandBrake. Každé dostane řádek s velikostí, rozdílem a dobou převodu na nejrychlejším workeru a **Použít** ho převezme do editoru. Měří se dál i po zavření okna a i během převodů, výsledky zůstanou u filmu uložené a Příprava pak místo odhadu ukazuje změřenou velikost. Až bude film hotový, napíše log, jak přesně to vyšlo.

**Co to udělá s obrazem.** Každá ukázka se zároveň porovná se zdrojem. Výrazné hrany a detaily zachová každé rozumné nastavení; první, co převod vyhladí, je slabá kresba – jemná struktura látek, pleti a pozadí. Snadno se to přehlédne, hlavně v tmavých scénách, dokud to neuvidíte na velké televizi. Sloupec *Obraz* říká, kolik jí zůstane v celém filmu a kolik v tmavých místech. Započítá se i jemný šum: film, který ho má hodně, má čísla nižší, i když skutečné detaily zůstaly – porovnávejte proto řádky téhož filmu mezi sebou. U filmů s HDR sloupec řekne i to, na jaké části obrazu zmizí i jemný šum. Ten drží pohromadě plynulé přechody; bez něj se na obloze, v kouři nebo na tmavé stěně může objevit pruhování, hlavně na velké televizi. Nižší RF ho zmírní. Když porovnáte jinou předvolbu kodéru nebo jiné volby, řádek napíše i to, jakému RF současného nastavení se jeho obraz zhruba vyrovná – soubor, který je menší jen proto, že vypadá hůř, vás tak nezmate. Číslo chybí u nastavení, která obraz mění schválně: presety AV1, které zrno odstraní a přehrávač ho přidá zpátky, jiné barvy nebo jiný počet snímků.

### Ukázka se zvukem

Tlačítko ▶ u zvukové stopy, u titulků a v liště náhledu pustí 25 sekund filmu přímo v prohlížeči. Hodí se na rychlé ověření jazyka, komentáře, vynucených titulků nebo ořezu. Místo ve filmu, zvukovou stopu i titulky změníte pod obrazem. U disku má **Ukázku** každý titul v seznamu titulů, takže poznáte, který bonus je který, a úlohu kvůli tomu zakládat nemusíte.

Ukázku připraví worker, a když žádný není, Manager. Obraz je nejvýš 1280×720 a převedený rychlou předvolbou, HDR v běžných barvách – kvalitu výsledku posuďte podle *Skutečného převodu*. Ukázky se ukládají do mezipaměti náhledů, takže podruhé se pustí hned.

## Vážené sloty

Každý worker má počet **slotů**; úloha zabere sloty podle cílového rozlišení – **4K = 4**, **1080p = 2**, **SD / 720p = 1**. Worker pro 4K (4 sloty) tak naráz převádí 1× 4K, 2× 1080p, 1× 1080p + 2× SD nebo 4× SD. Manager rozděluje úlohy podle pořadí ve frontě, volných slotů a volby *Upřednostnit 4K*, takže silné stroje dostanou náročné tituly, nebo podle plánu [chytré fronty](#chytrá-fronta). Úlohy pro kodér grafiky tyto sloty nezabírají – viz [Převod na grafické kartě](#převod-na-grafické-kartě-beta).

## Chytrá fronta

Bez ní si volný worker vezme první úlohu ve frontě, kterou smí převést. Dlouhý film pak snadno skončí na nejpomalejším stroji a krátké filmy čekají za ním. **Chytrá fronta** se z dokončených úloh učí, jak rychlý který worker opravdu je, a naplánuje, který film poběží kde a kdy, aby byla celá fronta hotová co nejdřív – a nikdy později, než by byla bez plánu. Krátké filmy při tom jdou napřed, takže většina z nich je hotová o hodně dřív.

Vyberete v **Nastavení → Obecné**:

- **Vypnuto** – úlohy se rozdělují podle pořadí ve frontě jako dosud.
- **Jen plán** (výchozí) – úlohy se dál rozdělují popořadě, záložka *Fronta* k tomu ale ukáže, jak by je rozdělil plán.
- **Zapnuto** – workery dostávají úlohy podle plánu. Když se plán nepodaří spočítat, platí do té doby pořadí ve frontě.

Jakmile se za posledních 7 dní dokončí aspoň 5 filmů, porovná stejná stránka oba způsoby na vašich filmech: za jak dlouho od přidání byl průměrný film hotový a za jak dlouho by byl druhým způsobem.

Když je zapnutá:

- **U každé čekající úlohy je napsané,** kdy začne, na kterém workeru, kdy bude hotová a proč. U úloh, které začnou za víc než 3 hodiny, je jen přibližný čas, protože plán se ještě může změnit. Pohled *Plán* ukazuje totéž jako časovou osu po strojích.
- **Kratší filmy jdou před delšími**, podobně dlouhé si nechají pořadí ve frontě. Čím déle film čeká, tím větší má váhu, takže žádný nečeká donekonečna.
- **Worker může stát záměrně,** i když něco čeká: čekající filmy budou na jiných strojích hotové dřív. Počítač s Windows pak může usnout.
- **4K jde tam, kde se to vyplatí.** Rozhoduje o tom plán podle toho, jak je který worker rychlý, proto se *Rozlišení* a *Upřednostnit 4K* na kartě workeru nepoužijí. Na workeru s méně než 4 sloty běží film ve 4K sám. Počítač s méně než 12 GB paměti 4K nedostane a nový worker se řídí svým *Rozlišením*, dokud nedokončí první převod.
- **Žádný film ve 4K se nepřevádí celé dny na pomalém počítači.** Když by převod ve 4K trval na stroji přes 24 hodin a jiný ho zvládne rychleji, film na rychlejší počká. Když by trval déle všude, dostane ho nejrychlejší z nich. Hranici změníte v *Nastavení → Obecné → Rozšířené možnosti* (0 = bez omezení).
- **Další film je připravený předem.** Ke konci převodu si worker už kopíruje zdroj filmu, který přijde na řadu, nebo ho skládá Pre-Muxem, a převádět ho začne hned, jak ten předchozí skončí – i když se ještě ukládá. Na konec předchozího převodu čeká worker sám, takže se kvůli tomu nikdy nepřevádějí dva filmy najednou. Dopředu se film připravuje, jen když se vedle toho současného vejde na disk workeru, a když worker čeká na aktualizaci nebo mu vypnete příjem úloh, vrátí se do fronty. Vypnete to v *Nastavení → Obecné → Rozšířené možnosti*.
- *Sloty*, příjem úloh a sloty grafiky platí dál jako pevná pravidla.
- **Rada nad plánem** – když by hodně pomohl počítač, který spí, je vypnutý nebo má vypnutý příjem úloh, *Plán* napíše, o kolik dřív by bylo všechno hotové, a nabídne ho [probudit](workers.md#probuzení-počítače) nebo mu zapnout příjem.

**Zařazení ve frontě** – ikona u čekající úlohy, i pro víc vybraných úloh najednou – nahrazuje šipky. Nabídka u každé volby ukáže, kdy by byl film hotový:

- **Hned teď** – úloha se spustí na stroji, kde bude hotová nejdřív. Ostatní převody tam se pozastaví a potom pokračují.
- **Jako další** – první volné místo na stroji, kde bude hotová nejdřív.
- **Až nakonec** – po všech ostatních.
- **Hotovo do…** – vyberete den a hodinu, u jednoho filmu i u víc najednou (třeba celá série do víkendu). Film půjde na řadu tak, aby byl včas, i s malou rezervou, protože odhady nikdy nesedí přesně; ostatní kvůli němu počkají jen, když je to potřeba. Kdyby to vedle dalšího převodu nestihl, dostane stroj jen pro sebe. Když se to stihnout nedá, nabídka to řekne předem a film půjde na řadu co nejdřív.
- **Jen na… / Kromě…** – vybrané workery. Platí to, i když chytrou frontu později vypnete.

## Kódování na procesoru do `.mkv`

HB Cluster je stavěný na softwarové kódování (**x265, x264, SVT-AV1**), kde nejvíc záleží na kvalitě vzhledem k velikosti. Po dokončení HandBrake umí volitelné dodatečné zpracování přes FFmpeg / MKVToolNix:

- **LPCM** – bezztrátově zkopírovat původní LPCM zvuk.
- **DTS-HD MA a DTS jádro** – ve výchozím stavu ponechá stopy přesně podle HandBrake (v Pre-Muxu vyextrahuje DTS jádro); volitelně sloučí duplicitní dvojici DTS jádro + DTS-HD MA téhož jazyka do jedné DTS-HD MA stopy (beta; úspora ~1,3 GB na dvouhodinový film, Plex si jádro vytáhne za běhu).
- **Čištění titulků** – analyzovat pakety titulků a odstranit prázdné nebo duplicitní stopy.
- **Vynucené titulky** – při kódování vytvořit samostatnou stopu forced a odstranit ji, pokud zůstane prázdná. Vynucené titulky mají v MKV vždy příznak *vynucené* – i ty, které ho mají ve zdroji nebo jsou v souboru s názvem `Film.cs.forced.srt` –, takže je přehrávač zapne sám; samotný HandBrake ho nezapisuje. Stejně se zachovají i příznaky *pro neslyšící* (SDH), *původní jazyk*, *komentář* a *popis pro nevidomé* ze zdrojového souboru.
- **Zvuk, který začíná pozdě** – když zvuková stopa začíná víc než půl sekundy po obrazu, doplní se na začátek ticho; bez toho Plex takový soubor nepřekóduje. AC3, E-AC3, FLAC a PCM se doplní beze ztráty, AAC a MP3 se převedou znovu; DTS, TrueHD a Atmos zůstanou, jak jsou, a jazyk, který AC3 nemá, dostane vedle nich AC3 od začátku (*Compatibility Track*). Obraz a všechny ostatní stopy se porovnají s původním souborem; když něco nesedí, film se uloží beze změny a s poznámkou. Výchozí stav je zapnuto, volba je v *Rozšířených možnostech*. Opravu dělá jádro programu [TrackForge](https://github.com/maseklab/trackforge).
- **Mezera uvnitř zvuku** – v některých filmech kus zvukové stopy uprostřed chybí: dabing složený z kusů nebo disk z klipů, které mají zvuk kratší než obraz. Takovou stopu HandBrake neumí zkopírovat, aniž by vynechal stejně dlouhý kus filmu. Worker ji proto vynechá a přidá ji ze zdroje až po převodu, beze změny a na své místo, takže film zůstane celý. Mezeru pozná z údajů o stopách v MKV, i po Pre-Muxu; u souboru bez těchto údajů se ukáže až při převodu, který pak začne ještě jednou. Výstup musí být MKV. Při převodu přímo z disku bez Pre-Muxu, u části filmu, která nezačíná jeho začátkem, a u MP4 úloha jen upozorní, že snímky chybí a kolik.
- **ASS / SSA → SRT** – pro přehrávače, které ASS neumí a vypalují ho do obrazu (např. Plex na televizi). *Ponechat ASS a přidat SRT* dá SRT na první místo a převezme původní příznaky výchozí / vynucené; *Nahradit* ponechá jen SRT.
- **Statistiky MKV** – zapsat přesné statistiky stop do hlavičky MKV (`mkvpropedit`).

**Vypalované titulky** (zaškrtnuté *Burn In* v HandBrake) se ve výchozím stavu vypálí do obrazu přesně jako v HandBrake; můžete je ale přepnout tak, aby zůstaly jako samostatná vypínatelná stopa. Úloha s těmito titulky má ve frontě štítek **Burn-in**.

Vše se nastavuje v **Nastavení → Zpracování videa**. Každá stránka Nastavení ukáže nejdřív volby, které potřebuje většina lidí; zbytek zobrazí *Rozšířené možnosti* pod nabídkou a stránka řekne, když se některá z nich liší od výchozí. Otazník za názvem volby ji vysvětlí, *Podrobná nápověda* ukáže všechna vysvětlení najednou.

## Jazyky zvuku a titulků

Úlohy připravené ve webu se řídí vašimi jazyky. Vyberete je v průvodci prvním spuštěním nebo kdykoli v **Nastavení → Příprava** – je to jediné místo pro presety HB Clusteru (i při exportu do HandBrake) a pro vlastní presety.

- **Nic nevybráno** – zůstanou všechny zvukové stopy i titulky, jazyky v pořadí zdroje.
- **Vybrané jazyky** – zůstanou ve vašem pořadí, první je váš, za nimi stopy bez uvedeného jazyka. Ostatní jazyky se vynechají, nebo zůstanou na konci. Film, který nemá žádný z vašich jazyků, si nechá nejlepší zvukovou stopu z každého jazyka, který má, a čeká na kontrolu.
- **Komentáře a zvukový popis** – zůstanou na konci svého jazyka, nebo se vynechají. Poznají se podle názvu stopy, a protože disky Blu-ray názvy nemají, i podle zvuku: když má film v jednom jazyce víc stop, worker je na několika místech porovná s hlavní. Komentář je ztlumený film, přes který někdo mluví, zvukový popis je tentýž film s hlasem navíc v tichých místech. Stopa dostane název a v MKV příznak *komentář* nebo *pro nevidomé* a nikdy neposlouží jako záložní AC3. Porovnání jde vypnout v Nastavení → Příprava.
- **Záložní AC3** – pro zařízení, která nepřehrají TrueHD, DTS-HD MA, LPCM nebo FLAC: pro každý jazyk, jen pro první, nebo vypnuto. Dokud to nenastavíte, dostane ji každý vybraný jazyk; bez vybraných jazyků jen první jazyk filmu. Stopa se jmenuje *Compatibility Track*, název jde změnit v editoru úlohy (*Zvuk → Název*).

Preset může mít vlastní pravidla (ozubené kolečko u presetu v okně *Presety*) – např. japonština první pro anime. Když změníte jeho jazyky nebo pořadí zvuku, HB Cluster se zeptá, jestli je změnit i v ostatních presetech.

## H.265, nebo AV1

Presety HB Clusteru jsou v obou kodecích. *Nastavení → Příprava → Kodek* je přepne všechny najednou. Který preset film dostane, určuje tabulka *Který preset kdy* (*Rozšířené možnosti*) – do každého políčka jde dát jakýkoli jiný preset a u každé úlohy ho jde změnit.

| | Presety H.265 | Presety AV1 |
|---|---|---|
| Kodér | x265 10 bitů, *slow* | SVT-AV1 10 bitů, předvolba 3 |
| Obraz v kvalitě presetu | základ | malinko lepší |
| Velikost souboru | základ | asi o pětinu menší; u filmů natočených na film podle zrna (níže) |
| Doba převodu | základ | zhruba stejná, často kratší |
| Přehrávání | prakticky každá televize a přehrávač | jen novější zařízení – pro ostatní musí film převádět mediální server |

Čísla jsou z měření krátkých scén skutečných filmů (VMAF NEG, XPSNR a SSIMULACRA2); u konkrétního filmu se výsledek může hodně lišit oběma směry.

**Filmové zrno – dva presety Analog.** Zrno je náhodné, proto zabírá u filmů natočených na film většinu místa. AV1 umí dvě cesty:

- ***AV1 … Analog*** (doporučeno): kodér zrno z obrazu odstraní, uloží jen jeho popis a přehrávač ho při přehrávání přidá zpátky (*film grain synthesis*). Soubor bývá poloviční až třetinový proti H.265. Zrno vypadá podobně, není to ale to původní a u 4K filmů s hrubým zrnem je o něco slabší; přehrávač, který popis přeskočí, ukáže obraz vyhlazený.
- ***AV1 … Analog Original Grain***: zrno se převádí s obrazem, je to tedy skutečné zrno z filmu, jen kompresí trochu zjemní. Soubor je o 10 až 20 % menší než H.265.

Kdo chce zrno co nejvěrnější, ať zůstane u presetů H.265 – drží ho ze všech tří nejlépe.

## Převod na grafické kartě (beta)

V clusteru běží i úlohy připravené v HandBrake s kodérem grafické karty – **NVIDIA NVENC**, **Intel Quick Sync (QSV)** nebo **AMD (VCE / VCN)**. Kodéry grafiky jsou mnohonásobně rychlejší než x265 na procesoru, ale při stejné velikosti souboru mají obvykle horší obraz; hodí se spíš na rychlé nebo kompatibilní převody než do archivu.

- **Jen přesně ten kodér.** Úloha jde jen na worker, který si vyzkoušel přesně kodér z úlohy. Nikdy se nepřepne na jiný kodér ani na procesor a úlohy pro procesor pod ní ve frontě nečekají. Každá úloha má štítek *CPU*, *NVIDIA*, *Intel* nebo *AMD*; dokud ji žádný worker nemůže vzít, štítek řekne proč – *Není worker pro …* (kodér si nevyzkoušel žádný worker), nebo na který worker čeká a co mu brání, např. *Pracovni-PC spí* nebo *Desktop má 0 slotů grafiky*.
- **Workery si grafiku vyzkouší.** Každý worker najde své grafické karty a každý kodér grafiky, který jeho HandBrakeCLI nabízí, zkusí na 2sekundovém zkušebním videu. Část **Grafika** na kartě workeru (záložka Workery) ukazuje karty a kodéry, které fungují nebo nefungují (po najetí myší důvod). Test se sám zopakuje po změně HandBrakeCLI, grafiky nebo ovladače a na počítači s grafikou Intel i po změně *Intel QSV Low Power* (Quick Sync se zkouší stejně, jak poběží úlohy); **Otestovat znovu** ho spustí hned. Když HandBrake během testu spadne, worker to zkusí ještě jednou, než kodér označí jako nefunkční. Když HandBrake s kodérem selže, worker na ten kodér nedostane další úlohu, dokud ho znovu neotestuje – udělá to sám, jakmile bude grafika volná (nejdéle za 30 minut; Otestovat znovu pauzu ukončí hned). Nepovedené kopírování, uložení nebo kontrola výstupu kodér nezastaví, stejně jako úloha, která selže na dvou workerech – tehdy je chyba v úloze, ne v kodéru.
- **Přesně jako HandBrake.** Úloha se převede stejně jako v HandBrake GUI. Dvě předvolby HandBrake se do exportované fronty neukládají – *dekódovat zdroj na grafické kartě* a *Intel QSV Low Power* – nastavte je proto v **Nastavení → Zpracování videa** (*Rozšířené možnosti*) stejně jako ve svém HandBrake (obě jsou jako v HandBrake ve výchozím stavu zapnuté).
- **Předvolba kodéru AMD.** Úlohy z HandBrake GUI předvolbu kodéru mají vždycky. Když ji úloha nemá, worker doplní tu, kterou by použil sám HandBrake – *balanced* pro H.264, *quality* pro H.265, *high quality* pro AV1. Test grafiky používá *balanced*, výchozí předvolbu HandBrake.
- **Sloty grafiky.** Úlohy pro grafiku nezabírají sloty procesoru: každá grafická karta má vlastní sloty, nastavíte je u každé karty zvlášť v části *Grafika* na kartě workeru (výchozí 1 úloha na kartu, 0 = karta úlohy nebere). Worker s grafikou NVIDIA i Intel tak může najednou převádět na každé kartě jednu úlohu a k tomu úlohy na procesoru. Nastavení *Rozlišení* na kartě workeru a pravidlo 4 slotů pro 4K platí jen pro úlohy na procesoru – úlohu pro grafiku v jakémkoli rozlišení dostane každý worker, který si její kodér vyzkoušel.
- **Monitoring** ukazuje vedle CPU a RAM i vytížení každé grafické karty (celá karta a úlohy HB Cluster, graf za 5 minut).
- **Kde to teď funguje:** Windows workery – NVIDIA, Intel, AMD (AMD zatím vyzkoušené na jednom počítači). Linux workery na x86-64 (beta) – NVIDIA a Intel, když je grafika předaná do kontejneru (viz [Linux worker → Grafika](workers.md#grafika-beta)). AMD na Linuxu podporované není: HandBrake potřebuje AMF z proprietárního ovladače AMD. ARM workery převádějí jen na procesoru.

Rychlý kodér grafiky často čeká na zdroj: HandBrake čte film z NASu jen tak rychle, jak převádí, takže na pomalém nebo vzdáleném připojení (VPN, jiná budova) určuje rychlost síť. U takového workeru zapněte **Kopírovat zdroj na lokální disk**, nebo se podívejte na vytížení grafiky v Monitoringu – téměř nevytížený video kodér znamená, že brzdí zdroj.

## Blu-ray složky a `.iso`

Zdrojem může být jeden video soubor, **Blu-ray složka (`BDMV`)** nebo **obraz `.iso`**. Worker čte vybraný playlist (`.MPLS`). Se **Smart Pre-Mux** (beta, ve výchozím stavu vypnuté) worker nejdřív vyjme vybraný playlist a jeho informace o klipech (z `.iso` přes 7-Zip), spojí je přes `mkvmerge` na svém lokálním disku a teprve výsledek převede.

Některá vydání mají `.iso` s nestandardním souborovým systémem, který HandBrake ani 7-Zip neotevřou, i když ho Windows přečtou. HB Cluster si takový obraz přečte sám; Příprava ho označí *Před převodem se vybalí*. Worker vybraný titul nejdřív z obrazu vybalí do svého Tempu a dál s ním pracuje jako s Blu-ray ve složce, se Smart Pre-Mux i bez něj. Trvá to pár minut navíc a v Tempu je potřeba asi o čtvrtinu víc volného místa, než kolik má film na disku (se Smart Pre-Mux dvojnásobek). Takové úlohy berou jen workery od verze 2.17.0.

Dolby Vision je na UHD Blu-ray ve druhé obrazové stopě. HandBrake ji při převodu přímo z disku nevidí, film tak má jen HDR10. Smart Pre-Mux obě stopy spojí do jedné a HandBrake z ní udělá Dolby Vision profil 8.1, který přehraje každá televize s Dolby Vision. Disková úloha převedená bez Pre-Muxu to má na kartě napsané.

## HDR a Dolby Vision

Worker po každém převodu porovná obraz hotového souboru se zdrojem a s tím, co HandBrake slíbil: HDR10, HLG, HDR10+, Dolby Vision, barevný prostor a bitovou hloubku. Výsledek je v detailu úlohy v řádku *Obraz*.

- **Film se neuloží**, když z HDR vzniklo SDR, změnil se barevný prostor nebo ubyly bity, nebo když film s Dolby Vision profil 5 (bez základu HDR10, např. některé WEB-DL) přišel o její metadata – měl by špatné barvy na každé televizi. Úlohu pak dostane jiný worker.
- **Film se uloží se štítkem**, když přišel o Dolby Vision nebo HDR10+, ale HDR10 má v pořádku, nebo když HDR převedl kodér, který zapisuje jen 8 bitů (H.264, část grafických karet). Štítek po najetí myší řekne proč.
- Příprava dopředu napíše *Dolby Vision nezůstane*, když má zdroj profil 8.1 bez údajů o mastering displeji – HandBrake u něj Dolby Vision vynechá a výsledek je HDR10.
- Dolby Vision a HDR10+ zapíše jen x265 a SVT-AV1 v 10 bitech. Sady nástrojů od verze 2.16.0 je zachovají na Windows i na Linuxu.
- Volba *Video → HDR* v editoru úlohy vypne HDR10+, Dolby Vision nebo obojí. HandBrake GUI tuto volbu do fronty uloží, ale při převodu ji nepoužije – úloha z HandBrake GUI se proto převede jako v GUI, dokud volbu v editoru nezměníte.

## Úložiště: cesty na NAS a HTTP relay

- Workery s přístupem ke sdíleným `/inputs` a `/outputs` čtou zdroj přímo z NASu, převádějí na rychlém lokálním disku (temp) a hotový soubor nahrají zpět.
- Worker bez sdílených složek (např. notebook jinde) dostává zdroj a posílá výsledek **přes Manager (HTTP relay)**. Nic se nezapíná: jeho složky Inputs a Outputs nechte prázdné (Linux: bez svazků `/inputs` a `/outputs`). Worker, který složky zadané má, ale minutu je nevidí (odpojená sdílená složka, notebook mimo domov), přejde na přenos přes Manager sám, a až je zase uvidí, vrátí se k přímému přístupu. Po výpadku sítě přenos naváže tam, kde skončil, a výsledek se posílá po částech, takže nevadí ani reverse proxy, která omezuje velikost požadavku. Ze složky Blu-ray nebo DVD si takový worker stáhne jen vybraný titul, ne celý disk.
- Karta workeru, který své složky nevidí, ukazuje oranžově *Přes Manager* a co zkontrolovat. *Nevidí složky* znamená, že je nevidí ani Manager (vypnutý NAS) – úlohy počkají, než se složky vrátí.
- Co worker ukládá na svůj lokální disk, řídí dvě nastavení workeru: **Výstup nejdřív na lokální disk** (hotové video se zapíše u workeru a na konci se zkopíruje do Outputs; potřebuje ho Smart Pre-Mux) a **Kopírovat zdroj na lokální disk** (*Nikdy*, *Jen ISO*, *ISO a BDMV*, *Všechny formáty* – před převodem se zkopíruje celý zdroj). Úlohy na jednom workeru se stejným zdrojem sdílejí jednu kopii: zdroj se zkopíruje jen jednou a ostatní úlohy na ni počkají. Úloha jen na část filmu (sekundy, snímky nebo některé kapitoly) nikdy nekopíruje celý zdroj; HandBrake si ze sdílené složky přečte jen potřebný úsek.
- Když je lokální temp na úlohu malý, worker čte nebo zapisuje přímo přes síť.
- **Ochrana místa** – když na výstupním disku klesne volné místo pod minimum, workery si hotové filmy nechají u sebe (dokud mají v temp aspoň 25 GB volno) a nahrají je, jakmile místo uvolníte. Když místo dojde i workeru, jeho hotové filmy převezme jiný, který ho má dost, a první může převádět dál. Kopie se před smazáním původního souboru ověří přes SHA-256.

## Kódovací nástroje

Manager rozdává všem workerům **HandBrakeCLI, FFmpeg / FFprobe, MKVToolNix a 7-Zip** jako jednu **sadu nástrojů**:

- Sady staví z oficiálních zdrojových kódů a testuje GitHub Actions v tomto repozitáři a vydává je jako vydání `tools-…`: archiv pro Linux x86-64, Linux ARM64 a Windows x64, `tools.json` se SHA-256 každého souboru a kompletní zdrojové kódy.
- Manager stáhne jen platformy, které cluster používá (svoji a platformu každého workeru), ověří SHA-256 archivu i každého souboru a rozdá nástroje workerům. Když se připojí worker jiné platformy, Manager stáhne tuto platformu téže sady; dokud worker nástroje nemá, ukazuje *Čeká na nástroje*.
- **Všechny workery převádějí stejnými verzemi:** worker dostane filmy jen s nástroji ze sady. Obraz workeru ani Windows worker jiné nainstalované kopie HandBrake nebo FFmpeg nepoužijí.
- **Která sada:** vydání Manageru používá sadu, se kterou bylo otestované. Když je na GitHubu novější sada několik dní, obvykle následuje malé vydání, které mění jen sadu nástrojů (např. 2.15.1), takže kanál `:latest` dostane nové verze nástrojů bez čekání na další verzi HB Cluster. Vývojový kanál (`:dev`) sleduje nejnovější sadu na GitHubu – automaticky, nebo jedním klepnutím, když je vypnuté *Přecházet na nové sady nástrojů automaticky* (**Nastavení → Nástroje**). Přechod nic nepřeruší: workery si novou sadu stáhnou hned, i když převádějí; rozběhnuté převody doběhnou s nástroji, se kterými začaly (všechny kroky jednoho filmu z jedné sady), a nové už poběží s novou sadou.
- **Bez internetu** nahrajte archiv každé platformy ručně v **Nastavení → Nástroje** (*Rozšířené možnosti*) (z vydání `tools-…` na GitHubu); s `tools.json` téže sady ho Manager ověří.

## Fronta, monitoring a statistiky

- Řazení přetažením, posun na začátek / konec (se zapnutou [chytrou frontou](#chytrá-fronta) místo nich *Zařazení ve frontě*), odložení, vrácení do fronty, zrušení – u nevratných akcí s potvrzením dvojím klepnutím.
- **Odhad času** u každé čekající úlohy i pro celou frontu. Učí se z dokončených úloh: jak rychle který worker skutečně převáděl úlohy se stejným kodérem, předvolbou kodéru, filtry, rozlišením a RF (kopírování a pauzy se nepočítají; úlohy brzděné sítí mají malou váhu). Po najetí na štítek ≈ uvidíte workera a z kolika podobných úloh odhad vychází. Monitoring ukazuje, jak přesné odhady byly.
- **Šířka stránky** (*Nastavení → Vzhled*): na velkém monitoru může stránka využít větší část okna nebo celé. Workery zobrazené po straně mají svoje místo.
- Živé FPS a průběh, **živé logy** Manageru i každého workeru v jedné časové ose (v čase vašeho prohlížeče, zachované i po restartu Manageru).
- **Statistiky**, které přežijí i promazání historie: celková úspora místa a rychlostní profily každého workeru podle rozlišení, kodéru, presetu, RF a datového toku.
- Souhrn `GET /api/stats` (online workery, běžící / čekající úlohy) pro dashboardy jako Homepage, Homarr nebo Dashy.
