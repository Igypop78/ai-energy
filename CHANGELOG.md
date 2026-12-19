# Zmeny

Formát podľa [Keep a Changelog](https://keepachangelog.com/sk/1.1.0/), verzie podľa [SemVer](https://semver.org/lang/sk/).

## [0.22.0] – 2026-12-19

### Pridané
- **Predpoveď FVE z Forecast.Solar a Open-Meteo Solar Forecast** – atribút `watts` (W), inak `wh_period` (Wh za periódu).
  Hodinové periódy predpovede sa rozpočítajú na všetky 15-min úseky.

### Opravené
- **„Bez cien – bežná prevádzka“ po polnoci** pri klasickom pláne a dlhej NT cez polnoc (napr. 22:00–06:00): čas od
  polnoci do začiatku okna (keď sa z min stihne nabiť na max) nepatril do žiadneho okna.

## [0.21.1] – 2026-12-19

### Opravené
- **Optimalizátor zbytočne dobíjal v noci na 100 %** a cez deň potom držal plnú batériu („Dom zo siete, batéria stojí“),
  hoci energia na deň stačila. Nabitie navyše mu vychádzalo nastejno ako nenabitie (hodnota energie na konci plánu =
  cena nákupu v NT) a remízu rozhodol v prospech práve bežiaceho nabíjania. Koncová hodnota je teraz o 3 €/MWh nižšia,
  takže sa nabíja len to, čo sa naozaj využije; batéria ostane voľná aj pre slnko.

## [0.21.0] – 2026-12-17

### Pridané
- **Predaj len do výšky výroby FVE** (`switch.ai_energy_predaj_len_fve`, predvolene vypnuté): za deň sa do siete predá
  najviac toľko, koľko v ten deň vyrobí fotovoltika. Batéria sa môže zo siete nabíjať pre dom, energia zo slnka sa
  predá v najdrahších časoch. Optimalizátor plánuje s limitom (dnes = už vyrobené + predpoveď do konca dňa − už predané,
  zajtra = predpoveď); keď by ho plán prekročil, predaj z batérie povolí len v toľkých najdrahších úsekoch, koľko sa
  zmestí. Pri vyčerpanom limite sa z batérie nepredáva ani pri klasickom pláne. Vyrobené a predané sa merajú
  zo štatistík senzora výkonu FVE a elektromera (krok Istič a elektromer). Atribút plánu `limit_predaja`,
  odhad dňa má `fve_kwh`.

## [0.20.0] – 2026-12-16

### Pridané
- **Profil spotreby domu podľa hodiny a typu dňa:** keď je nastavený senzor spotreby domu, plán (klasický aj
  optimalizátor) už nepočíta s jedným priemerom, ale so spotrebou pre každú hodinu zvlášť pre pracovný deň a víkend
  (so/ne) z posledných 28 dní štatistík. Bez dostatočnej histórie (< 14 dní) ostáva priemer za 7 dní, bez senzora
  odhad kWh/deň. Nič netreba nastavovať. Profil sa premieta aj do odhadu dňa.

## [0.19.0] – 2026-12-16

### Pridané
- **Nastaviteľné opotrebenie batérie** (`number.ai_energy_opotrebenie`, €/MWh vybitej energie, predvolene 45 = doterajšia
  pevná hodnota). Počíta sa z neho min. predajná cena aj rozhodovanie optimalizátora. Aj na karte batérie v Nastaveniach.

### Opravené
- Optimalizátor: energia, ktorá ostane v batérii na konci plánu, má hodnotu nákupu v NT so stratami, **najviac však VT −
  opotrebenie** (čo ušetrí domu). Pri malom rozdiele NT a VT (napr. NT 152,6 / VT 210,5 €/MWh) alebo jednej tarife sa
  batéria predtým šetrila celý deň („dom zo siete“) aj keď bola plná zo slnka. Pri bežnej DD3 (NT 0,12 / VT 0,21) sa nič nemení.

## [0.18.4] – 2026-12-04

### Opravené
- Optimalizátor menil režim aj uprostred 15-min úseku (napr. predaj → VT nabíjanie o 5 minút neskôr), lebo sa
  každú minútu prepočítava s novým SOC. Akcia zvolená na začiatku úseku teraz platí do jeho konca; zmení sa skôr
  len vtedy, keď sa v nej nedá pokračovať (batéria plná / na min SOC, začne nabíjať auto, zmena nastavení).

## [0.18.3] – 2026-12-04

### Opravené
- Plán nabíjania auta skákal (napr. „teraz“ → „od 04:45“ → znova „teraz“): pri rovnakých cenách v NT sa každú minútu
  vyberal nový „najlepší“ blok a po štarte nabíjania sa zmenil plán batérie. Naplánovaný blok teraz ostáva, kým stačí
  na cieľ; nový sa vyberie len pri zmene potrebnej energie / cieľa alebo keď sa do termínu nevojde.

## [0.18.2] – 2026-12-02

### Opravené
- Optimalizátor: keď je batéria na min SOC a dom berie zo siete, plán ukazoval „Dom z batérie“ bez poklesu SOC.
  Teraz je to **Dom zo siete** (menič v režime Grid, aby batériu nevybíjal pod min SOC), dôvod „batéria je na min SOC“.

## [0.18.1] – 2026-12-02

### Opravené
- Rovnaký obsah ako 0.18.0 – nové vydanie, lebo GitHub nezobrazoval vydania 0.17–0.18 v zozname vydaní (Marketplace ich neponúkal).

## [0.18.0] – 2026-12-02

### Zmenené
- **Nabíjanie auta v jednom súvislom bloku:** plán AI podľa SOC vyberie jeden nerozdelený blok s najnižšou cenou
  (tarifa + ušlý predaj batérie). Keď sa do jedného bloku nevojde (napr. NT nestačí), použije čo najmenej
  čo najdlhších blokov. Batéria sa okolo neho prispôsobí (nabíja a predáva v ostatných úsekoch NT).

## [0.17.1] – 2026-12-02

### Opravené
- Nové vydanie s obsahom 0.17.0 – vydanie 0.17.0 sa na GitHube neobjavilo v zozname vydaní, takže ho Marketplace neponúkal.

## [0.17.0] – 2026-12-02

### Pridané
- **Predpokladané nabíjanie auta v pláne:** atribút `auto` senzora `sensor.ai_energy_plan` (úseky s výkonom, SOC auta,
  cieľ, kapacita) – plán AI podľa SOC aj režimy *Hneď* / *Od času* a práve prebiehajúce nabíjanie zo siete.
- Karta cien: modrý pás nabíjania auta pod pásom akcií a riadky **🚗 Nabíjanie auta** v časovej osi
  (čas, výkon, kWh a SOC auta odkiaľ kam). Odhad dňa ráta aj tieto úseky.

## [0.16.0] – 2026-12-02

### Pridané
- **Plán nabíjania auta podľa SOC** (voliteľná entita *SOC auta* + *Kapacita batérie auta* v kroku Nabíjačka auta).
  V režime **AI**:
  - s čipom **Nízka tarifa** sa auto nabíja len v NT a plán úseky rozloží tak, aby bolo na konci hlavnej NT
    (napr. 5:45) na **cieľovom SOC** (`number.ai_energy_auto_ciel_soc`, predvolene 100 %),
  - bez čipu NT AI Energy vyberie najvýhodnejšie úseky (aj VT) do času **Nabité do** (`time.ai_energy_auto_nabite_do`)
    – lacná tarifa, bez ušlého predaja z batérie.
  Plán batérie sa prepočíta s autom: v úsekoch auta sa batéria nevybíja, v ostatných úsekoch NT môže predávať.
  Karta Auto ukazuje cieľ, SOC auta a naplánované úseky.
- **Auto má na spoločnom kábli prednosť**, ak je nastavená entita nabíjacieho prúdu meniča a riadenie batérie je
  zapnuté: batéria zníži nabíjací prúd na zvyšok kábla (aj keď auto na rezervu len čaká). Bez nej ostáva prednosť
  batérie (inak by sa kábel preťažil).
- Režimy **Hneď** a **Od času** majú prednosť – plán batérie so SOC auta počíta presne s časom nabitia.
- Odhad dňa (odber zo siete) zahŕňa aj naplánované nabíjanie auta.

### Zmenené
- Bez SOC auta sa batéria v režime AI s NT šetrí **len keď auto naozaj nabíja** (meraný odber / stav nabíjania),
  nie celú NT dopredu.

## [0.15.0] – 2026-12-02

### Pridané
- **Batéria sa nevybíja do auta:** keď auto nabíja zo siete (NT, lacný spot, ručne / od času), plán batérie v tom čase
  nepredáva ani nebeží v bežnej prevádzke – dom ide zo siete, batéria sa smie len nabíjať. Platí pre klasický plán
  aj optimalizátor a plán s tým ráta dopredu: pri režime AI s nízkou tarifou a pripojenom aute všetky budúce NT,
  pri *Od času* 4 h od štartu, pri nabíjaní práve teraz hodinu dopredu (prepočet každú minútu). Keď auto dobije,
  obmedzenie sa zruší. Nabíjanie z prebytkov FVE batériu neobmedzuje.

## [0.14.0] – 2026-12-02

### Pridané
- **Odhad dňa z plánu:** atribút `dni` senzora `sensor.ai_energy_plan` – pre každý deň odber zo siete (dom + nabíjanie,
  kWh a € podľa tarify NT/VT), predaj (kWh a € podľa čistej predajnej ceny) a bilancia výnos − náklad. Dnešok od aktuálneho času.
  Funguje pre klasický plán aj optimalizátor.
- Karta cien ukazuje pod grafom pre zvolený deň (Dnes / Zajtra): *Odber zo siete*, *Predaj* a *Odhad* (výnos − náklad).

## [0.13.0] – 2026-12-02

### Pridané
- **Optimalizátor plánu** (`switch.ai_energy_optimalizator`, predvolene vypnutý): plán s najvyšším čistým ziskom
  (predaj − nákup NT/VT − opotrebenie − marža) cez dynamické programovanie namiesto pravidiel. Rovnaký výstup
  (sloty, okná, odporúčaný režim), takže karty, menič aj auto fungujú bez zmeny. Malá pokuta za zmenu režimu bráni
  zbytočnému prepínaniu. Prepínač aj na karte batérie (sekcia Batéria).

## [0.12.0] – 2026-12-02

### Pridané
- **Nabíjanie aj vo VT** (`switch.ai_energy_nabijanie_vt`, predvolene vypnuté): keď NT nestihne nabiť batériu na drahý
  predaj, dobije sa zo siete aj vo vysokej tarife – tesne pred NT (alebo po nej, pred predajom). Len ak predajná cena
  pokryje nákup vo VT so stratami, opotrebenie aj maržu. Odporúčaný režim *Nabíjanie zo siete* s dôvodom „VT nabíjanie…“.
- `sensor.ai_energy_min_predajna_cena` – min. predajná cena (z marže) pre energiu z NT, atribút `vt` pre energiu z VT.
- Plán: `nakup_vt_kwh`, `prah_vt`; náklady na nákup rátajú NT aj VT cenu. Karta cien ukazuje pri zapnutom VT nabíjaní
  druhú (bledšiu) čiaru prahu VT.

### Zmenené
- **Min. predajnú cenu nahradila požadovaná marža** (`number.ai_energy_marza`, €/MWh, predvolene 40). Min. predajná cena
  sa z nej dopočíta pre NT aj VT. Ručne nastavený prah z 0.11 sa pri aktualizácii prepočíta na maržu,
  stará entita `number.ai_energy_prah_predaja` sa odstráni. Karta batérie: krok *Požadovaná marža* a prepínač *Nabíjanie aj vo VT*.

## [0.11.0] – 2026-11-23

### Zmenené
- **Nabíjanie auta (AI) pracuje s prúdom, nie s vypínaním:** pri nedostatku rezervy (istič, spoločný kábel s batériou)
  sa najprv ubiera prúd; vypne sa až keď nestačí ani minimum dlhšie ako 1 minútu. Znovu sa zapne, keď rezerva
  vydrží 1 minútu. Prúd sa znižuje hneď, zvyšuje najskôr po minúte – bez skákania hore-dole.
- Rezerva na spoločnom kábli sa počíta z **meraného výkonu batérie** (nový voliteľný senzor v kroku *Istič a elektromer*),
  nie z toho, či plán „nabíja“. Pri balancovaní, keď batéria berie len pár stoviek W, auto nabíja naplno.

### Pridané
- Wallbox nastavovaný **výkonom v kW alebo W** (napr. Huawei): v kroku *Nabíjačka auta* pole *Jednotka nabíjania*
  (automaticky podľa entity / A / kW / W). Integrácia prepočíta prúd na výkon podľa počtu fáz a kroku entity.

## [0.10.0] – 2026-11-21

### Pridané
- **Balancovanie batérie** (`switch.ai_energy_balancovanie`, aj v karte *AI nastavenia → Nastavenia*):
  keď je zapnuté, cieľ nabíjania v NT je **100 %** (bez ohľadu na max SOC) a po nabití ostáva menič v režime
  nabíjania až do konca NT – ak sa práve nepredáva. Platí každú NT, kým ho nevypneš.
  V pláne sa zobrazí ako *Balancovanie batérie* (fialová), dôvod píše „nabíjanie sa drží do konca NT“.

## [0.9.5] – 2026-11-11

### Zmenené
- Igy Price Action Card: pri *Nabíjaní zo siete* a *Dom zo siete* sa v pláne ukazuje **cena nákupu** podľa tarify
  (NT/VT, napr. „nákup 120 €/MWh“) namiesto priemeru spotu. Ostatné akcie ukazujú spot ako doteraz.
- `sensor.ai_energy_plan` má atribúty `cena_nt`, `cena_vt`, `nt_intervaly`.

## [0.9.4] – 2026-11-08

### Opravené
- Plán predával cez deň (lacnejšie) toľko, že poobedná NT už nestihla nabiť batériu na drahší večer.
  Teraz okno vie, koľko energie musí nechať pre ďalšie okno – to, čo jeho NT za svoj čas nenabije
  (mínus slnko, ktoré ešte príde). Túto rezervu smú minúť len predaje drahšie ako v ďalšom okne;
  lacnejšie úseky ju nechajú na večer. Odporúčanie píše „šetrím na drahší predaj po NT“.

## [0.9.3] – 2026-11-08

### Opravené
- Plán nevyužil celú batériu, keď ju pred NT dobilo slnko (napr. večer skončil na 30 % pri min SOC 10 %
  a vysokých cenách). Odhad energie na predaj nezahŕňal, koľko FVE nabije batériu pred NT. Plán teraz po simulácii
  skontroluje každé okno: ak by skončilo nad min SOC aspoň o jeden úsek predaja, pridá ďalšie najdrahšie úseky
  a prepočíta sa znova.

## [0.9.2] – 2026-11-01

### Zmenené
- Posuvníky na kartách sa dajú meniť **len ťahaním guličky** – ťuknutie na dráhu (napr. pri scrollovaní na mobile)
  hodnotu nezmení; gulička je o trochu väčšia.
- Údaje na kartách sú **klikateľné** a otvoria detail entity v HA: režim, SOC, dôvod, výkon batérie, názvy nastavení,
  dôvod nabíjania auta, aktuálna cena, min/max, prah.

## [0.9.1] – 2026-11-01

### Opravené
- Keď boli ceny počas poobednej NT vyššie ako večer, plán vybral na predaj práve úseky v NT – lenže vtedy sa
  batéria nabíja, takže sa takmer nič nepredalo a večer išiel len dom z batérie. Úseky počas vlastnej NT sa už
  do predaja nerátajú; večer sa predá, čo sa v NT nabije (po min SOC s rezervou pre dom).

## [0.9.0] – 2026-10-31

### Zmenené
- Igy Battery Action Card → nadpis **AI nastavenia**.
  - Pri SOC a dôvode **výkon batérie** s ukazovateľom 0–10 kW: zelená nabíja, červená vybíja.
    Senzor sa nájde sám (napr. SmartShunt), dá sa zvoliť v nastavení karty (+ otočenie znamienka, rozsah stupnice).
  - Všetko ostatné (menič, batéria, pokročilé) je pod tlačidlom **Nastavenia**, po načítaní vždy zbalené.
  - Prepínač *Riadiť menič* z karty odstránený (entita `switch.ai_energy_bateria_riadenie` ostáva).

## [0.8.2] – 2026-10-31

### Opravené
- Plán a odporúčanie sa rozchádzali tesne pod cieľom NT: odporúčanie s hysteréziou 3 % nenabíjalo
  (napr. 99 % pri cieli 100 %), ale plán ukazoval nabíjanie. Plán teraz používa rovnakú hysteréziu
  a dôvod píše, že do cieľa chýba menej ako 3 %.

## [0.8.1] – 2026-10-31

### Zmenené
- **Min SOC = kde má batéria skončiť pred ďalšou NT**: predaj z batérie skončí skôr, aby po spotrebe domu
  (mínus slnko) do ďalšieho nabíjania v NT ostala batéria na min SOC. Odporúčanie pri tom píše, koľko kWh
  necháva pre dom.
- Min SOC nie je tvrdá hranica: pri väčšej spotrebe môže dom ísť aj pod ňu, režim sa na „Dom zo siete“ kvôli tomu
  nemení (to z 0.8.0 je zrušené – tvrdú hranicu drží menič).
- Entita `number.ai_energy_min_soc` sa volá „Min SOC na konci dňa“.

## [0.8.0] – 2026-10-31

### Zmenené
- **Min SOC je spodná hranica aj pre dom**: batéria sa pod min SOC nevybije ani spotrebou domu. Po dosiahnutí
  minima ide dom zo siete (v pláne „Dom zo siete, batéria stojí“, do meniča režim *Dom zo siete*);
  späť na batériu až pri SOC ≥ min + 3 % alebo pri prebytku FVE.

### Opravené
- Igy Battery / EV Action Card: po prekreslení (napr. pri prechode myšou) sa strácal vzhľad z témy
  (card-mod, priehľadnosť) – karta sa už nevytvára znova, mení sa len jej obsah.

## [0.7.1] – 2026-10-31

### Opravené
- Pri vysokom min SOC (krátke dobitie) začínalo okno plánu mimo 15-min mriežky (napr. 14:35). Slot pred ním
  nepatril do žiadneho okna, odporúčanie hlásilo „Bez cien – bežná prevádzka“ a batéria sa nenabíjala,
  hoci plán ukazoval nabíjanie. Začiatok okna sa teraz zarovná na slot.

## [0.7.0] – 2026-10-30

### Zmenené
- **Nabíjanie v NT aj na spotrebu domu**: cieľ NT pokryje okrem predajov aj spotrebu domu vo VT do ďalšej NT
  (mínus slnko), ak je to lacnejšie – cena NT / 0,9 + opotrebenie 45 €/MWh < cena VT (pri ZSE DD3 ≈ 178 < 210).
  Predaj má pri obmedzenej kapacite stále prednosť.

### Opravené
- Igy Price Action Card: práve prebiehajúca akcia sa už nezlučuje do susedného bloku
  (napr. 15 min nabíjania sa ukazovalo ako „Dom zo siete“).

## [0.6.2] – 2026-10-30

### Opravené
- Igy Battery / EV Action Card: v tmavom režime bol rozbaľovací zoznam režimu nečitateľný (svetlý text na svetlom pozadí);
  zoznam aj výber času sa teraz riadia témou HA.

### Zmenené
- Manifest: kategórie integrácie (energia – batérie, ceny, nabíjanie áut).

## [0.6.1] – 2026-10-30

### Zmenené
- Igy Battery Action Card pri **Min. predajnej cene** ukazuje, či práve niečo mení: predaj v okne určuje aj
  množstvo energie v batérii (predáva sa len v najdrahších úsekoch, na ktoré energia stačí), takže zmena
  min. ceny pod predajnú hranicu plán nezmení.

## [0.6.0] – 2026-10-30

### Pridané
- **Ovládanie meniča** (nový krok sprievodcu): AI Energy zapisuje režim batérie do tvojho výberu (napr.
  `input_select.deye_operation_mode`); v ďalšom kroku priradíš každému režimu AI Energy možnosť z výberu
  (Predaj z batérie → Export from Battery, …). Samotný menič nastavuje tvoja automatizácia.
- `switch.ai_energy_bateria_riadenie` – predvolene **vypnuté** (len odporúča).
- **Ručný režim** `select.ai_energy_bateria_rezim` (Auto / konkrétny režim) na `select.ai_energy_bateria_rucne_na`
  (1 h, 2 h, 4 h, do ďalšej NT, natrvalo) – potom sa vráti na Auto.
- Voliteľne **nabíjací prúd zo siete** (A): podľa nabíjacieho výkonu, spoločného kábla s autom (batéria má prednosť)
  a ističa; zníženie hneď, zvýšenie o ≥ 10 A najskôr po 2 min.
- `sensor.ai_energy_odporucany_rezim` má atribúty `aplikovany_rezim`, `rucne`, `rucne_do`.
- Igy Battery Action Card: sekcia **Menič** – režim (Auto / ručne), na ako dlho, Riadiť menič.

## [0.5.0] – 2026-10-29

### Pridané
- **Igy Battery Action Card** (`custom:igy-battery-action-card`) – odporúčaný režim, SOC a dôvod, čo príde ďalej;
  posuvníky min/max SOC, min. predajná cena v €/kWh, v *Pokročilých* nabíjací výkon a korekcia FVE.
- **Igy EV Action Card** (`custom:igy-ev-action-card`) – režim nabíjania (Vypnuté / Hneď / Od času / AI), čas štartu,
  prúd (A aj kW), zdroje pre AI ako štítky (NT, prebytky FVE, lacný spot), Riadiť nabíjačku, dôvod.
- Obe karty sa inštalujú s integráciou a netreba ich nastavovať – entity AI Energy si nájdu samé.
- `sensor.ai_energy_auto_dovod` má atribút `fazy`.

## [0.4.1] – 2026-10-29

### Opravené
- Nedokončený (zavretý) sprievodca už neblokuje spustenie nového („This is already being configured“).

## [0.4.0] – 2026-10-29

### Pridané
- **Nový sprievodca** krok po kroku s vysvetlením pri každom poli: Vitaj (čo treba mať, čo mám doma) → Ceny → Nákup →
  Predaj → Batéria a spotreba → FVE → Nabíjačka auta → Istič a elektromer → Hotovo (zhrnutie).
  Kroky pre FVE a auto sa zobrazia len tomu, kto ich má. Konfigurovať = ponuka s rovnakými časťami.
- **Predaj elektriny**: spotová cena mínus poplatok, **pevná výkupná cena** (voliteľne pásmo s inou cenou) alebo **nepredávam**.
  Plánovač počíta s cenou predaja po 15-min úsekoch.
- **Jedna tarifa** (bez NT) – plán ide po dňoch, bez nabíjania zo siete.
- **Spotreba domu v kWh/deň** + voliteľný senzor (energia alebo výkon) – priemer z histórie za 7 dní.
- **Istič v ampéroch** (+ rezerva %, predvolene 10 %); režimy nabíjačky typu select sa vyberajú zo zoznamu.
- Ceny v sprievodcovi v **€/kWh**.
- Nová ikona integrácie (spotové ceny).
- Testy sprievodcu a načítania integrácie v Home Assistant (GitHub Actions).

### Zmenené
- „Spotreba domu teraz“ zrušená – používa sa senzor spotreby domu (ak je výkonový) alebo elektromer.
- Pokročilé polia (min/max prúd, rezerva ističa, spoločný limit, záporný odber) sú v zbalenej sekcii *Pokročilé*.

### Poznámky
- Pri prechode z 0.3 zostávajú nastavenia; staré „Spotreba domu (kW)“ a „Limit odberu (kW)“ platia, kým ich neprepíšeš
  v Konfigurovať (Batéria a spotreba / Istič a elektromer).
- Pri zmene spôsobu predaja skontroluj **Min. predajnú cenu** – drží si poslednú nastavenú hodnotu.

## [0.3.1] – 2026-10-29

### Pridané
- Ikona integrácie (`brand/icon.png`) – zobrazí sa od Home Assistant 2026.3.

### Zmenené
- Nabíjanie auta: pri prepínači typu select sa možnosti „nabíjaj“ / „vypni“ predvyplnia už vo formulári
  (SmartEVSE: Normal / Off).

## [0.3.0] – 2026-10-29

### Pridané
- **Nabíjanie auta** – nový (voliteľný) krok sprievodcu: prepínač nabíjačky (switch / select), prúd, fázy,
  min/max prúd, stav auta, meranie odberu zo siete, limit ističa a spoločný limit batérie + auta.
  SmartEVSE sa predvyplní automaticky.
- Režimy `select.ai_energy_auto_rezim`: Vypnuté, Nabíjať hneď, Nabíjať od času (`time.ai_energy_auto_cas`), AI.
- AI: nabíjanie v NT (prúd podľa ističa, batéria má na kábli prednosť), z prebytku FVE (2 min štart / 3 min stop),
  voliteľne pri lacnom spote.
- `switch.ai_energy_auto_riadenie` – vypnuté = len odporúča; `sensor.ai_energy_auto_dovod` – čo a prečo.
- Nastavenia integrácie (Konfigurovať) rozdelené do ponuky: Ceny a tarifa / Batéria a FVE / Nabíjanie auta.

### Zmenené
- Karta premenovaná na **Igy Price Action Card** (`custom:igy-price-action-card`, verzia 3.0.0).
  Staré `custom:home-price-card` funguje ďalej.

## [0.2.3] – 2026-10-29

### Opravené
- Home Price Card berie aktuálne SOC z entity nastavenej v AI Energy (atribút `soc_entity` plánu),
  nie z prvého nájdeného senzora batérie.

## [0.2.2] – 2026-10-29

### Opravené
- Home Price Card: v zozname kariet sa nekonečne točilo koliesko a v konzole bola chyba
  „Custom element not found: home-price-card“. Karta sa načítala skôr, než HA pripravil register prvkov,
  teraz sa zaregistruje až po štarte aplikácie.

## [0.2.1] – 2026-10-29

### Opravené
- Home Price Card: v zozname kariet sa namiesto nekonečne točiaceho náhľadu zobrazí dlaždica s popisom.

## [0.2.0] – 2026-10-29

### Pridané
- **Plánovač batérie** (`planner.py`): predaj v najdrahších 15-min slotoch okna (predajná hranica), nabíjanie v NT
  len na potrebný cieľ, prenos zostatku energie do ďalšieho okna, nočná arbitráž s kontrolou dobitia na ranný cieľ.
- Okná plánu sa odvodzujú z nastavených intervalov NT – funguje aj pre iné tarify než ZSE DD3.
- Predaj z batérie nikdy pod min SOC; pri batérii na minime a prebytku FVE odporúča predaj len z FVE (Export Now).
- Predpoveď FVE zo Solcastu (`detailedForecast`) s nastaviteľnou korekciou.
- Sprievodca: nový krok **Batéria a FVE** (SOC, kapacita, výkon nabíjania a predaja, spotreba domu, voliteľne Solcast a merania).
- Entity: `sensor.ai_energy_plan`, `sensor.ai_energy_odporucany_rezim`, `sensor.ai_energy_dovod`,
  `sensor.ai_energy_predajna_hranica`, `sensor.ai_energy_ciel_nt`.
- Nastavenia ako entity (`number.ai_energy_*`): min. predajná cena (predvolene z tarify), min SOC, max SOC nabíjania zo siete,
  nabíjací výkon, korekcia FVE – zmena sa hneď prejaví v pláne.
- **Home Price Card** sa registruje automaticky spolu s integráciou (netreba kopírovať súbory ani pridávať zdroj).
- Testy plánovača.

### Poznámky
- Integrácia zatiaľ **len odporúča**, nič neprepína.
- Po aktualizácii z 0.1.0 doplň batériu cez **Nastavenia → Zariadenia a služby → AI Energy → Konfigurovať**
  (inak plán hlási „Chýba SOC batérie“).

## [0.1.0] – 2026-10-29

### Pridané
- Sprievodca nastavením: zdroj spotových cien (OKTE, Nord Pool) a tarifa nákupu (predvolene ZSE DD3).
- Záloha cien dnes + zajtra – prežije výpadok zdroja aj reštart HA (`sensor.ai_energy_ceny`).
- `sensor.ai_energy_aktualna_cena`, `binary_sensor.ai_energy_nizka_tarifa`.
- Preklady sk/en, kontrola HACS a hassfest na GitHube.
