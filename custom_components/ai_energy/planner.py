"""Plánovač batérie – čistá logika bez závislosti na Home Assistant.

Prenos simulácie „AI plán“ (Jinja) do Pythonu, zovšeobecnený na ľubovoľné intervaly NT.

Princíp:
- Deň sa delí na **okná**. Každé okno začína pri jednom NT (keď sa batéria nabíja lacno)
  a končí, keď začína ďalšie. V okne sa batéria predá v najdrahších 15-min slotoch
  (top N podľa toho, koľko energie bude k dispozícii) – „predajná hranica“.
- **Cieľ NT** = koľko treba nabiť, aby pokrylo predaje v okne (mínus prebytok FVE, ktorý príde pred nimi).
- Energia, ktorá v okne ostane, sa prenáša do ďalšieho okna.
- V noci (NT pred ďalším oknom) sa môžu predať aj ďalšie sloty nad prahom, ak sa batéria
  stihne dobiť na ranný cieľ (nočná arbitráž).
- Predaj z batérie nikdy pod min SOC; keď je batéria na minime a svieti slnko,
  predáva sa len prebytok FVE (Export Now).

Akcie v pláne (1 písmeno – kompaktné pre atribúty a kartu):
  P predaj z batérie, E predaj len z FVE, N nabíjanie zo siete, G dom zo siete (batéria stojí),
  F FVE nabíja batériu, O batéria plná / prebytok do siete, D dom z batérie, B balancovanie

Nabíjanie vo VT (voliteľné): ak NT nestihne nabiť energiu na predaje, ktoré pokryjú aj drahší nákup
vo VT (cena ≥ prah VT = poplatok + VT/účinnosť + opotrebenie + marža), batéria sa dobije zo siete
aj vo VT – tesne pred NT (alebo po nej, pred predajom).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, tzinfo
import math
from typing import Any

SLOT = 900

# odporúčané režimy (stav senzora odporúčaného režimu)
MODE_SELL = "predaj"  # predaj z batérie (Export from Battery)
MODE_SELL_PV = "predaj_fve"  # predaj len z FVE (Export Now)
MODE_CHARGE = "nabijanie"  # nabíjanie zo siete (Charge from Grid)
MODE_GRID = "siet"  # dom zo siete, batéria stojí (Grid Only)
MODE_NO_EXPORT = "bez_pretokov"  # zakázať pretoky (Zero Export)
MODE_NORMAL = "normal"  # bežná prevádzka (Normal)


@dataclass
class PlanConfig:
    capacity_kwh: float = 34.0
    min_soc: float = 15.0
    max_soc: float = 95.0
    charge_kw: float = 8.0  # nabíjanie zo siete
    export_kw: float = 10.0  # predaj z batérie (výkon meniča)
    house_kw: float = 0.8  # priemerná spotreba domu
    house_profile: tuple[float, ...] | None = None  # kW podľa hodiny: 0–23 pracovný deň, 24–47 víkend (z histórie)
    threshold: float = 233.0  # min. predajná cena €/MWh (energia nabitá v NT) – v spotovej mierke
    margin: float = 40.0  # požadovaná marža €/MWh (len informačne – prah ju už obsahuje)
    vt_charge: bool = False  # nabíjať aj vo VT, ak sa to oplatí
    sell_fee: float = 15.0  # výkupca strháva €/MWh
    price_nt: float = 120.0  # €/MWh
    price_vt: float = 210.0  # €/MWh
    nt_intervals: Sequence[tuple[int, int]] = ((1425, 345), (825, 945))  # minúty od polnoci
    pv_correction: float = 0.8
    hysteresis_soc: float = 3.0
    # predaj: "spot" = spot − poplatok, "fixed" = pevná výkupná cena (voliteľne pásma), "none" = nepredáva
    sell_mode: str = "spot"
    sell_fixed: float = 0.0  # €/MWh
    sell_bands: Sequence[tuple[int, int]] = ()  # pásma s inou výkupnou cenou (minúty od polnoci)
    sell_band_price: float = 0.0  # €/MWh
    wear: float = 45.0  # opotrebenie batérie €/MWh
    balancing: bool = False  # balancovanie: v NT nabiť na 100 % a držať nabíjanie do konca NT
    charge_eff: float = 0.9
    ev_blocks: Sequence[tuple[int, int]] = ()  # auto nabíja zo siete – batéria sa vtedy nevybíja (nepredáva, dom zo siete)
    ev_bat_kw: float | None = None  # max. nabíjanie batérie zo siete počas nabíjania auta (zvyšok spoločného kábla)

    @property
    def house_shift(self) -> bool:
        """Oplatí sa v NT nabiť batériu aj na spotrebu domu vo VT (NT so stratami + opotrebenie < VT)?"""
        return self.price_nt / self.charge_eff + self.wear < self.price_vt

    @property
    def threshold_vt(self) -> float:
        """Min. predajná cena pre energiu nabitú vo VT (prah NT + rozdiel taríf so stratami)."""
        return self.threshold + (self.price_vt - self.price_nt) / self.charge_eff

    @property
    def kwh_slot(self) -> float:
        return self.export_kw * SLOT / 3600

    @property
    def house_slot(self) -> float:
        return self.house_kw * SLOT / 3600

    def house_slot_at(self, t: int, tz: tzinfo | None) -> float:
        """Spotreba domu v úseku (kWh) – z profilu podľa hodiny a typu dňa, inak priemer."""
        if not self.house_profile or tz is None:
            return self.house_slot
        d = datetime.fromtimestamp(t, tz)
        return self.house_profile[(24 if d.weekday() >= 5 else 0) + d.hour] * SLOT / 3600


@dataclass
class Window:
    od: int
    do: int
    nt_od: int
    nt_do: int
    nt2: int  # začiatok ďalšieho NT, ak leží vnútri okna (nočná arbitráž), inak 0
    typ: str = ""
    ciel: float = 0.0
    hranica: float = 0.0
    predaj: set[int] = field(default_factory=set)
    fve_kwh: float = 0.0
    kandidati: list = field(default_factory=list, repr=False)  # úseky nad prahom zoradené od najdrahšieho
    rezerva_dalej: float = 0.0  # kWh nad min SOC, ktoré treba nechať pre ďalšie okno (jeho NT ho nestihne nabiť)
    cena_dalej: float = 0.0  # čistá predajná cena, za ktorú by sa táto energia predala v ďalšom okne
    vt_sloty: set[int] = field(default_factory=set)  # sloty vo VT, kedy sa nabíja zo siete pre toto okno
    vt_pred: float = 0.0  # SOC, na ktorý nabiť vo VT pred NT (zvyšok dobije NT)
    vt_ciel: float = 0.0  # SOC, na ktorý nabiť vo VT po NT
    vt_predaj_od: int = 0  # prvý predaj, kvôli ktorému sa nabíja vo VT


@dataclass
class Plan:
    sloty: list[list[Any]]  # [[t, soc, akcia], ...]
    okna: list[Window]
    predaj_kwh: float = 0.0
    trzba: float = 0.0
    nakup_kwh: float = 0.0
    nakup_eur: float = 0.0
    nakup_vt_kwh: float = 0.0
    fve_kwh: float = 0.0
    koniec: int = 0
    dni: list[dict[str, Any]] = field(default_factory=list)  # odhad po dňoch – odber/predaj kWh a €
    auto: dict[str, Any] = field(default_factory=dict)  # predpokladané nabíjanie auta: sloty [[t, kW]], SOC, cieľ


# ---------------------------------------------------------------- vstupy


NO_SELL = -1e6


def sell_price(t: int, spot: float, cfg: PlanConfig, tz: tzinfo | None = None) -> float:
    """Koľko naozaj dostaneš za 1 MWh predanú v slote t (€/MWh)."""
    if cfg.sell_mode == "none":
        return NO_SELL
    if cfg.sell_mode == "fixed":
        if cfg.sell_bands and tz is not None:
            d = datetime.fromtimestamp(t, tz)
            m = d.hour * 60 + d.minute
            for a, b in cfg.sell_bands:
                if (a <= m < b) if a <= b else (m >= a or m < b):
                    return cfg.sell_band_price
        return cfg.sell_fixed
    return spot - cfg.sell_fee


def _sell(x: Mapping[str, float], cfg: PlanConfig) -> float:
    """Čistá predajná cena slotu (zo slotu, alebo spot − poplatok pre staré vstupy)."""
    return x["s"] if "s" in x else x["p"] - cfg.sell_fee


def _ev_blk(t: float, cfg: PlanConfig) -> bool:
    """Nabíja v úseku t auto zo siete? (batéria by sa vybíjala do auta)"""
    return any(a <= t < b for a, b in cfg.ev_blocks)


def _cmp(x: Mapping[str, float], cfg: PlanConfig) -> float:
    """Cena porovnávaná s prahom/hranicou – pri spote v „spotovej“ mierke (ako na karte)."""
    return _sell(x, cfg) + cfg.sell_fee


def build_slots(
    prices: Iterable[Mapping[str, float]],
    pv_forecast: Iterable[tuple[int, float]],
    start_ts: int,
    cfg: PlanConfig,
    tz: tzinfo | None = None,
) -> list[dict[str, float]]:
    """Ceny od aktuálneho slotu + predaj (s) + predpoveď FVE (kWh za slot, s korekciou) a prebytok nad spotrebou domu."""
    pv = sorted(pv_forecast)
    # dĺžka periódy predpovede (Solcast 30 min, Forecast.Solar často 1 h), najviac 1 h
    krok = min(3600, min((b[0] - a[0] for a, b in zip(pv, pv[1:]) if b[0] > a[0]), default=1800))
    out = []
    for slot in sorted(prices, key=lambda s: s["t"]):
        t = int(slot["t"])
        if t < start_ts:
            continue
        # posledná perióda predpovede, ktorá začala najneskôr v t
        kw = 0.0
        for pt, pk in pv:
            if t - krok < pt <= t:
                kw = pk
        e_pv = kw * SLOT / 3600 * cfg.pv_correction
        p = float(slot["p"])
        h = cfg.house_slot_at(t, tz)
        out.append({"t": t, "p": p, "s": sell_price(t, p, cfg, tz), "pv": e_pv, "h": h, "pb": max(0.0, e_pv - h)})
    return out


def nt_windows(now_ts: int, tz: tzinfo, intervals: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """Absolútne NT okná (začiatok, koniec) od predvčera do pozajtra, zoradené.

    Od predvčera: po polnoci v NT cez polnoc (napr. 22:00–06:00) patrí čas pred začiatkom okna do okna,
    ktoré začalo predvčerom – inak by od polnoci do začiatku okna plán nemal okno („Bez cien“).
    """
    day0 = datetime.fromtimestamp(now_ts, tz).date()
    out = []
    for d in range(-2, 3):
        day = day0 + timedelta(days=d)
        for start, end in intervals:
            s = datetime.combine(day, time(start // 60, start % 60), tz)
            e_day = day + timedelta(days=1) if end <= start else day
            e = datetime.combine(e_day, time(end // 60, end % 60), tz)
            out.append((int(s.timestamp()), int(e.timestamp())))
    return sorted(set(out))


def make_windows(now_ts: int, tz: tzinfo, cfg: PlanConfig) -> list[Window]:
    """Okná medzi NT. Okno začína pri NT – pri dlhom NT až v čase, keď sa z min stihne nabiť na max."""
    t_full = (cfg.max_soc - cfg.min_soc) / 100 * cfg.capacity_kwh / max(cfg.charge_kw, 0.1) * 3600
    if cfg.nt_intervals:
        nts = nt_windows(now_ts, tz, cfg.nt_intervals)
    else:  # jedna tarifa: okná po dňoch od polnoci, bez nabíjania zo siete
        day0 = datetime.fromtimestamp(now_ts, tz).date()
        mid = [int(datetime.combine(day0 + timedelta(days=d), time(0), tz).timestamp()) for d in range(-1, 4)]
        nts = [(m, m) for m in mid]
    # začiatok okna zarovnaný na 15-min slot (inak by slot pred začiatkom nepatril do žiadneho okna)
    starts = [max(s, int((e - t_full) // SLOT * SLOT)) for s, e in nts]
    wins = []
    for i in range(len(nts) - 1):
        s, e = nts[i]
        nxt_start = nts[i + 1][0]
        nt2 = nxt_start if nxt_start < starts[i + 1] else 0
        od = int(starts[i])
        hod = datetime.fromtimestamp(od, tz).hour
        wins.append(Window(od=od, do=int(starts[i + 1]), nt_od=s, nt_do=e, nt2=nt2, typ="ráno" if hod < 12 else "večer"))
    return wins


# ---------------------------------------------------------------- plán


def is_nt(t: int, tz: tzinfo, intervals: Sequence[tuple[int, int]]) -> bool:
    """Leží začiatok úseku t v nízkej tarife?"""
    d = datetime.fromtimestamp(t, tz)
    m = d.hour * 60 + d.minute
    return any((a <= m < b) if a <= b else (m >= a or m < b) for a, b in intervals)


def day_totals(
    sloty: Sequence[Sequence[Any]],
    slots: Sequence[Mapping[str, float]],
    soc: float,
    cfg: PlanConfig,
    tz: tzinfo,
    now_ts: float | None = None,
    ev_slots: Mapping[int, float] | None = None,
) -> list[dict[str, Any]]:
    """Odhad po dňoch z plánu: odber zo siete (dom + nabíjanie) a predaj do siete v kWh a €.

    Toky sa dopočítajú z bilancie úseku (FVE − dom − zmena batérie), takže platí pre oba plánovače.
    Nákup = tarifa NT/VT úseku (nabíjanie zo siete so stratami), predaj = čistá predajná cena (pri zápornej sa nepredáva).
    Dnešok sa počíta od aktuálneho času.
    """
    kap = cfg.capacity_kwh
    po_t = {int(x["t"]): x for x in slots}
    dni: dict[str, dict[str, Any]] = {}
    s0 = soc
    for t, s1, a in sloty:
        x = po_t.get(int(t))
        if x is None:
            s0 = s1
            continue
        podiel = 1.0
        if now_ts is not None and t <= now_ts < t + SLOT:
            podiel = (t + SLOT - now_ts) / SLOT  # z aktuálneho úseku už len zvyšok
        pv, d_bat = x["pv"], (s1 - s0) / 100 * kap
        hs = x.get("h", cfg.house_slot)
        if a in ("N", "B"):
            z_fve = min(max(0.0, d_bat), max(0.0, pv - hs))
            odber = max(0.0, d_bat - z_fve) / cfg.charge_eff + max(0.0, hs - pv)
            predaj = 0.0
        else:
            net = pv - hs - d_bat
            odber, predaj = max(0.0, -net), max(0.0, net)
        sell = _sell(x, cfg)
        if sell <= 0:
            predaj = 0.0
        buy = cfg.price_nt if cfg.nt_intervals and is_nt(int(t), tz, cfg.nt_intervals) else cfg.price_vt
        if ev_slots and int(t) in ev_slots:
            odber += ev_slots[int(t)] * SLOT / 3600  # nabíjanie auta zo siete
        den = datetime.fromtimestamp(int(t), tz).date().isoformat()
        r = dni.setdefault(den, {"den": den, "odber_kwh": 0.0, "naklad": 0.0, "predaj_kwh": 0.0, "vynos": 0.0, "fve_kwh": 0.0, "od": int(t), "do": int(t) + SLOT})
        r["fve_kwh"] += pv * podiel
        r["odber_kwh"] += odber * podiel
        r["naklad"] += odber * podiel * buy / 1000
        r["predaj_kwh"] += predaj * podiel
        r["vynos"] += predaj * podiel * sell / 1000
        r["do"] = int(t) + SLOT
        s0 = s1
    out = []
    for r in dni.values():
        out.append({
            "den": r["den"],
            "odber_kwh": round(r["odber_kwh"], 1),
            "naklad": round(r["naklad"], 2),
            "predaj_kwh": round(r["predaj_kwh"], 1),
            "vynos": round(r["vynos"], 2),
            "bilancia": round(r["vynos"] - r["naklad"], 2),
            "fve_kwh": round(r["fve_kwh"], 1),
            "od": r["od"],
            "do": r["do"],
        })
    return out


def plan(
    slots: list[dict[str, float]],
    now_ts: float,
    soc: float,
    tz: tzinfo,
    cfg: PlanConfig,
    current_mode: str | None = None,
) -> Plan:
    """Naplánuje okná (predajné sloty, cieľ NT) a odsimuluje SOC slot po slote."""
    slot0 = int(now_ts - now_ts % SLOT)
    kwh_slot = cfg.kwh_slot
    kap = cfg.capacity_kwh
    windows = [w for w in make_windows(int(now_ts), tz, cfg) if w.do > now_ts]

    # 0) cieľ NT a kandidáti na predaj pre všetky okná – kvôli rezerve pre ďalšie okno
    for w in windows:
        start = max(w.od, slot0)
        psl = [x for x in slots if start <= x["t"] < w.do]
        nad = [x for x in psl if x["t"] >= w.nt_do and _cmp(x, cfg) >= cfg.threshold and not _ev_blk(x["t"], cfg)]
        w.kandidati = sorted(nad, key=lambda x: -_sell(x, cfg))
    for i, w in enumerate(windows[:-1]):
        nx = windows[i + 1]
        _ciel(nx, slots, max(nx.od, slot0), cfg)
        e_ciel_nx = (nx.ciel - cfg.min_soc) / 100 * kap
        nt_nx = max(0.0, (nx.nt_do - max(nx.nt_od, now_ts)) / 3600) * cfg.charge_kw
        # čo NT ďalšieho okna nestihne nabiť, musí zostať v batérii z tohto okna
        w.rezerva_dalej = max(0.0, e_ciel_nx - nt_nx)
        m = math.ceil(e_ciel_nx / kwh_slot - 1e-9)
        w.cena_dalej = _sell(nx.kandidati[m - 1], cfg) if 0 < m <= len(nx.kandidati) else (_sell(nx.kandidati[-1], cfg) if nx.kandidati else 0.0)

    # 1) okná: cieľ NT, koľko energie bude na predaj, ktoré sloty predať
    carry = -1.0
    for w in windows:
        start = max(w.od, slot0)
        psl = [x for x in slots if start <= x["t"] < w.do]
        # počas vlastnej NT sa batéria nabíja – tieto úseky sa do predaja nerátajú (inak by „zjedli“ predaje večer)
        nad = [x for x in psl if x["t"] >= w.nt_do and _cmp(x, cfg) >= cfg.threshold and not _ev_blk(x["t"], cfg)]
        pb_spolu = sum(x["pb"] for x in psl)
        _ciel(w, slots, start, cfg)
        e_ciel = (w.ciel - cfg.min_soc) / 100 * kap
        nt_h = max(0.0, (w.nt_do - max(w.nt_od, now_ts)) / 3600)
        if w.od <= now_ts:
            e_teraz = max(0.0, (soc - cfg.min_soc) / 100 * kap)
            # prebiehajúci predaj: energia už predaná v tomto slote sa zarátava späť
            kredit = kwh_slot * (now_ts - slot0) / SLOT if current_mode == MODE_SELL else 0.0
            e = e_teraz + kredit + max(0.0, min(e_ciel - e_teraz, nt_h * cfg.charge_kw)) + pb_spolu
        else:
            e0 = max(0.0, carry)
            e = max(e0, min(e_ciel, e0 + nt_h * cfg.charge_kw)) + pb_spolu
        e += _plan_vt(w, windows, slots, slot0, e, e_ciel, pb_spolu, nt_h, now_ts, cfg)
        e_sell = e - house_reserve(slots, w, max(start, w.nt_do), cfg)
        # drahšie úseky ako v ďalšom okne smú použiť celú energiu, lacnejšie nechajú rezervu pre ďalšie okno
        top = []
        for x in w.kandidati:
            limit = e_sell if _sell(x, cfg) >= w.cena_dalej else e_sell - w.rezerva_dalej
            if len(top) * kwh_slot < limit - 1e-9:
                top.append(x)
        top_t = {int(x["t"]) for x in top}
        extra = {int(x["t"]) for x in nad if w.nt2 and x["t"] >= w.nt2} - top_t
        w.predaj = top_t | extra
        w.hranica = _cmp(top[-1], cfg) if top else 0.0
        w.fve_kwh = sum(x["pv"] for x in psl)
        vt_od = max(start, w.nt_do)
        vt_do = w.nt2 if w.nt2 else w.do
        vt_h = max(0.0, (vt_do - vt_od) / 3600)
        predane = min(max(0.0, e_sell), len(top) * kwh_slot)
        n = len(top)  # noqa: F841
        carry = max(0.0, e - predane - cfg.house_kw * vt_h)

    # 2) simulácia; odhad energie v kroku 1 je hrubý (napr. nezahŕňa, koľko batériu nabije slnko pred NT),
    #    preto: ak okno skončí s energiou navyše, pridaj ďalšie najdrahšie úseky a simuluj znova
    out = _simulate(slots, windows, soc, cfg, current_mode)
    hotove: set[int] = set()  # okná, kde pridanie úsekov už nič nezmenilo
    konce: dict[int, float] = {}
    for _ in range(20):
        pridane = False
        for w in windows:
            vt_end = w.nt2 if w.nt2 else w.do
            # nabíjanie vo VT pre ďalšie okno už patrí ďalšiemu oknu – koniec tohto okna je pred ním
            vt_end = min([vt_end] + [t for o in windows if o is not w for t in o.vt_sloty if w.od <= t < vt_end])
            pred = [r for r in out.sloty if w.od <= r[0] < vt_end]
            if not pred or w.od in hotove:
                continue
            koniec = pred[-1][1]
            if w.od in konce and koniec >= konce[w.od] - 0.05:
                hotove.add(w.od)  # posledné pridanie nepomohlo (napr. rezerva pre dom) – ďalej nepridávať
                continue
            konce[w.od] = koniec
            navyse = (koniec - cfg.min_soc) / 100 * kap
            nove = []
            for x in (y for y in w.kandidati if int(y["t"]) not in w.predaj and slot0 <= y["t"] < vt_end):
                limit = navyse if _sell(x, cfg) >= w.cena_dalej else navyse - w.rezerva_dalej
                if (len(nove) + 1) * kwh_slot <= limit + 1e-9:
                    nove.append(x)
            if nove:
                w.predaj |= {int(x["t"]) for x in nove}
                w.hranica = min([w.hranica or 1e9] + [_cmp(x, cfg) for x in nove])
                pridane = True
        if not pridane:
            break
        out = _simulate(slots, windows, soc, cfg, current_mode)
    return out


def _simulate(slots: list[dict[str, float]], windows: list[Window], soc: float, cfg: PlanConfig, current_mode: str | None) -> Plan:
    """Simulácia SOC slot po slote podľa okien (predajné úseky, cieľ NT)."""
    kap, kwh_slot = cfg.capacity_kwh, cfg.kwh_slot
    out = Plan(sloty=[], okna=windows)
    s = soc
    posledna = "predaj" if current_mode == MODE_SELL else ("N" if current_mode == MODE_CHARGE else "")
    for x in slots:
        t = int(x["t"])
        hs = x.get("h", cfg.house_slot)
        pool = next((w for w in windows if w.od <= t < w.do), None)
        if pool is None:
            continue
        ntw = next((w for w in windows if w.nt_od <= t < w.nt_do), None)
        je_nt = ntw is not None
        ciel = ntw.ciel if ntw else 0.0
        drz = 0.0
        if pool.rezerva_dalej and _sell(x, cfg) < pool.cena_dalej:
            # nechaj na drahší predaj v ďalšom okne – mínus to, čo do konca okna ešte dobije slnko
            slnko = sum(y["pb"] for y in slots if t < y["t"] < pool.do)
            drz = max(0.0, pool.rezerva_dalej - slnko)
        avail = (s - cfg.min_soc) / 100 * kap - (house_reserve(slots, pool, t + SLOT, cfg) + drz if t in pool.predaj else 0.0)
        out.fve_kwh += x["pv"]
        noc_ok = _night_ok(t, s, avail, pool, ntw, cfg)
        energia_ok = avail >= 0.3 if posledna == "predaj" else (avail >= 0.3 and avail + x["pb"] >= kwh_slot)
        vtw = next((w for w in windows if t in w.vt_sloty), None)
        vt_tgt = (vtw.vt_pred if t < vtw.nt_od else vtw.vt_ciel) if vtw else 0.0

        blk = _ev_blk(t, cfg)
        if t in pool.predaj and energia_ok and noc_ok and not blk:
            akcia = "P"
            z_bat = min(max(0.0, avail), max(0.0, kwh_slot + hs - x["pv"]))
            export = min(kwh_slot, z_bat + x["pv"] - hs)
            s -= z_bat / kap * 100
            out.predaj_kwh += export
            out.trzba += _sell(x, cfg) * export / 1000
        elif t in pool.predaj and not je_nt and x["pb"] >= 0.25 and (s - cfg.min_soc) / 100 * kap >= drz - 0.05:
            akcia = "E"
            out.predaj_kwh += x["pb"]
            out.trzba += _sell(x, cfg) * x["pb"] / 1000
        elif vtw is not None and (s < vt_tgt - cfg.hysteresis_soc or (posledna == "N" and s < vt_tgt)):
            akcia = "N"  # nabíjanie vo VT – predaj neskôr pokryje aj drahší nákup
            kw = min(cfg.charge_kw, cfg.ev_bat_kw) if blk and cfg.ev_bat_kw is not None else cfg.charge_kw
            kwh = min(kw * SLOT / 3600 + x["pb"], (vt_tgt - s) / 100 * kap)
            s += kwh / kap * 100
            out.nakup_vt_kwh += max(0.0, kwh - x["pb"])
        elif je_nt and (s < ciel - cfg.hysteresis_soc or (posledna == "N" and s < ciel)):  # rovnaká hysterézia ako odporúčanie
            akcia = "N"
            kw = min(cfg.charge_kw, cfg.ev_bat_kw) if blk and cfg.ev_bat_kw is not None else cfg.charge_kw
            kwh = min(kw * SLOT / 3600 + x["pb"], (ciel - s) / 100 * kap)
            s += kwh / kap * 100
            out.nakup_kwh += max(0.0, kwh - x["pb"])
        elif je_nt and cfg.balancing:
            akcia = "B"  # balancovanie: batéria plná, menič ostáva v nabíjaní do konca NT
            s = 100.0
        elif je_nt:
            akcia = "G"
            s = min(100.0, s + x["pv"] / kap * 100)
        else:
            net = x["pv"] - hs
            if net > 0:
                nabite = min(net, (100 - s) / 100 * kap)
                pretok = net - nabite
                s += nabite / kap * 100
                out.predaj_kwh += pretok
                if _sell(x, cfg) > 0:
                    out.trzba += _sell(x, cfg) * pretok / 1000
                akcia = "F" if nabite >= 0.1 else ("O" if pretok >= 0.1 else "D")
            elif blk:
                akcia = "G"  # auto nabíja zo siete – batéria stojí, inak by išla do auta
            else:
                akcia = "D"  # dom môže ísť aj pod min SOC (tvrdú hranicu drží menič)
                s = max(5.0, s + net / kap * 100)
        posledna = "predaj" if akcia == "P" else akcia
        out.sloty.append([t, round(s, 1), akcia])
        out.koniec = t + SLOT

    # nákup zo siete vrátane strát nabíjania (~10 %)
    nt_kwh = out.nakup_kwh / cfg.charge_eff
    out.nakup_vt_kwh = out.nakup_vt_kwh / cfg.charge_eff
    out.nakup_kwh = nt_kwh + out.nakup_vt_kwh
    out.nakup_eur = (nt_kwh * cfg.price_nt + out.nakup_vt_kwh * cfg.price_vt) / 1000
    return out


def _plan_vt(
    w: Window,
    windows: Sequence[Window],
    slots: Sequence[Mapping[str, float]],
    slot0: int,
    e: float,
    e_ciel: float,
    pb_spolu: float,
    nt_h: float,
    now_ts: float,
    cfg: PlanConfig,
) -> float:
    """Nabíjanie vo VT pre okno w: koľko kWh navyše (0 = nie).

    Nabíja sa len energia na predaje s cenou ≥ prah VT, ktorú NT (+ zostatok + slnko) nestihne nabiť.
    Sloty: VT tesne pred NT (dozadu), potom VT po NT pred predajom. Nikdy nie v predajných slotoch.
    """
    w.vt_sloty, w.vt_pred, w.vt_ciel, w.vt_predaj_od = set(), 0.0, 0.0, 0
    if not cfg.vt_charge or cfg.sell_mode == "none" or cfg.charge_kw <= 0:
        return 0.0
    vt_kand = [x for x in w.kandidati if _cmp(x, cfg) >= cfg.threshold_vt]
    if not vt_kand:
        return 0.0
    kap, kwh_slot = cfg.capacity_kwh, cfg.kwh_slot
    rez = house_reserve(slots, w, max(slot0, w.od, w.nt_do), cfg)
    chce = min(len(vt_kand) * kwh_slot + rez, e_ciel + pb_spolu)
    chyba = chce - e
    if chyba < 0.5:
        return 0.0
    na_slot = cfg.charge_kw * SLOT / 3600
    n = math.ceil(chyba / na_slot - 1e-9) + 1  # +1 rezerva (dom, straty) – simulácia aj tak skončí na cieli
    prvy = min(int(x["t"]) for x in vt_kand)
    predaje = {t for o in windows for t in o.predaj} | {int(x["t"]) for x in w.kandidati}

    def volny(t: int) -> bool:
        if t < slot0 or t in predaje:
            return False
        return not any(o.nt_od <= t < o.nt_do for o in windows) and not any(t in o.vt_sloty for o in windows)

    vybrane: list[int] = []
    # pred NT – dozadu, najviac po koniec predchádzajúcej NT
    hranica = max([o.nt_do for o in windows if o.nt_do <= w.nt_od] + [slot0 - SLOT])
    t = int(w.nt_od // SLOT * SLOT) - SLOT
    while len(vybrane) < n and t >= hranica and t >= slot0:
        if volny(t):
            vybrane.append(t)
        t -= SLOT
    # po NT – dopredu, do prvého predaja, kvôli ktorému sa nabíja
    t = max(int(w.nt_do), slot0)
    while len(vybrane) < n and t < prvy:
        if volny(t):
            vybrane.append(t)
        t += SLOT
    if not vybrane:
        return 0.0
    nt_kwh = nt_h * cfg.charge_kw
    e_ciel_vt = max(0.0, min(chce - pb_spolu, e_ciel))  # energia nad min SOC na konci nabíjania
    w.vt_sloty = set(vybrane)
    w.vt_ciel = min(cfg.max_soc, cfg.min_soc + max(0.0, e_ciel_vt) / kap * 100)
    w.vt_pred = max(cfg.min_soc, w.vt_ciel - nt_kwh / kap * 100)
    w.vt_predaj_od = prvy
    return min(chyba, len(vybrane) * na_slot)


def _ciel(w: Window, slots: Sequence[Mapping[str, float]], start: int, cfg: PlanConfig) -> None:
    """Cieľ nabitia v NT: na predaje nad prahom + (ak sa oplatí) spotrebu domu, mínus slnko – chronologicky."""
    kap, kwh_slot = cfg.capacity_kwh, cfg.kwh_slot
    psl = [x for x in slots if start <= x["t"] < w.do]
    kum = maxk = 0.0
    vt_end = w.nt2 if w.nt2 else w.do
    for y in psl:
        # spotreba domu vo VT časti okna (čo nepokryje slnko) – ak je lacnejšie nabiť ju v NT
        dom = max(0.0, y.get("h", cfg.house_slot) - y["pv"]) if cfg.house_shift and w.nt_do <= y["t"] < vt_end else 0.0
        kum = max(kum - y["pb"] + dom + (kwh_slot if y["t"] >= w.nt_do and _cmp(y, cfg) >= cfg.threshold else 0.0), -(100 - cfg.min_soc) / 100 * kap)
        maxk = max(maxk, kum)
    w.ciel = min(cfg.max_soc, cfg.min_soc + maxk / kap * 100) if psl else cfg.max_soc
    if cfg.balancing:
        w.ciel = 100.0  # balancovanie článkov: nabiť do plna


def house_reserve(slots: Sequence[Mapping[str, float]], w: Window, t_from: int, cfg: PlanConfig) -> float:
    """Energia (kWh), ktorú treba nechať v batérii pre dom od t_from do ďalšieho nabíjania v NT (mínus slnko).

    Min SOC = kde má batéria skončiť na konci okna po predaji aj spotrebe domu.
    """
    vt_end = w.nt2 if w.nt2 else w.do
    return sum(max(0.0, x.get("h", cfg.house_slot) - x["pv"]) for x in slots if t_from <= x["t"] < vt_end and x["t"] >= w.nt_do)


def _night_ok(t: int, s: float, avail: float, pool: Window, ntw: Window | None, cfg: PlanConfig) -> bool:
    """Predaj v NT, ktoré patrí ďalšiemu oknu: len ak sa batéria potom stihne dobiť na jeho cieľ."""
    if ntw is None or ntw is pool:
        return True
    termin = min([ntw.nt_do, *ntw.predaj])
    soc_po = s - min(cfg.kwh_slot, avail) / cfg.capacity_kwh * 100
    treba_s = max(0.0, ntw.ciel - soc_po) / 100 * cfg.capacity_kwh / max(cfg.charge_kw, 0.1) * 3600
    return t + SLOT + treba_s <= termin


# ---------------------------------------------------------------- odporúčanie pre aktuálnu chvíľu


@dataclass
class Recommendation:
    rezim: str
    dovod: str
    okno: Window | None = None


def recommend(
    p: Plan,
    slots: list[dict[str, float]],
    now_ts: float,
    soc: float,
    cfg: PlanConfig,
    tz: tzinfo,
    current_mode: str | None = None,
    pv_kw: float = 0.0,
    house_kw: float | None = None,
    price_now: float | None = None,
) -> Recommendation:
    """Čo robiť práve teraz – rovnaké pravidlá ako simulácia + hysterézia skutočného času."""
    slot0 = int(now_ts - now_ts % SLOT)
    pool = next((w for w in p.okna if w.od <= slot0 < w.do), None)
    ntw = next((w for w in p.okna if w.nt_od <= slot0 < w.nt_do), None)
    je_nt = ntw is not None
    cur = next((x for x in slots if x["t"] == slot0), None)
    cena = price_now if price_now is not None else (_cmp(cur, cfg) if cur else None)
    c = f"{cena:.0f}" if cena is not None else "?"
    s_txt = f"{soc:.0f} %"
    if pool is None:
        return Recommendation(MODE_NORMAL, "Bez cien – bežná prevádzka", None)

    rezerva = house_reserve(slots, pool, slot0 + SLOT, cfg)
    if pool.rezerva_dalej and cur is not None and _sell(cur, cfg) < pool.cena_dalej:
        # energia pre drahší predaj v ďalšom okne (jeho NT ju nestihne nabiť), mínus slnko do konca okna
        rezerva += max(0.0, pool.rezerva_dalej - sum(y["pb"] for y in slots if slot0 < y["t"] < pool.do))
    avail = (soc - cfg.min_soc) / 100 * cfg.capacity_kwh - rezerva
    pb_teraz = cur["pb"] if cur else 0.0
    v_plane = slot0 in pool.predaj
    noc_ok = _night_ok(slot0, soc, avail, pool, ntw, cfg)
    zvysok = cfg.kwh_slot * (slot0 + SLOT - now_ts) / SLOT
    if current_mode == MODE_SELL:
        energia_ok = avail >= 0.3
    elif je_nt:
        energia_ok = (now_ts - slot0) < 180 and avail >= 0.3 and avail + pb_teraz >= cfg.kwh_slot
    else:
        energia_ok = avail >= 0.3 and avail + pb_teraz >= max(1.0, zvysok) and (slot0 + SLOT - now_ts) >= 300
    predaj = v_plane and energia_ok and noc_ok and not _ev_blk(slot0, cfg)

    dom = house_kw if house_kw is not None else cfg.house_kw
    prebytok = pv_kw - dom
    export_fve = v_plane and not predaj and not je_nt and (prebytok >= 1.0 or (current_mode == MODE_SELL_PV and prebytok >= 0.3))
    ciel = ntw.ciel if ntw else 0.0
    nabijat = je_nt and ((current_mode == MODE_CHARGE and soc < ciel) or soc < ciel - cfg.hysteresis_soc)
    okno = f"{pool.typ} do {datetime.fromtimestamp(pool.do, tz).strftime('%H:%M')}"

    if predaj:
        hr = pool.hranica if pool.hranica > 0 else cfg.threshold
        return Recommendation(MODE_SELL, f"Predaj {c} € ≥ hranica {hr:.0f} € ({okno}, SOC {s_txt} / min {cfg.min_soc:.0f} %)", pool)
    vtw = next((w for w in p.okna if slot0 in w.vt_sloty), None)
    if vtw is not None:
        tgt = vtw.vt_pred if slot0 < vtw.nt_od else vtw.vt_ciel
        if (current_mode == MODE_CHARGE and soc < tgt) or soc < tgt - cfg.hysteresis_soc:
            od = datetime.fromtimestamp(vtw.vt_predaj_od, tz).strftime("%H:%M")
            return Recommendation(
                MODE_CHARGE,
                f"VT nabíjanie: SOC {s_txt} → {tgt:.0f} % – predaj od {od} za ≥ {cfg.threshold_vt:.0f} € pokryje VT aj maržu",
                pool,
            )
    if export_fve:
        return Recommendation(MODE_SELL_PV, f"Predaj len z FVE {prebytok:.1f} kW za {c} € – batéria na minime ({s_txt}), nevybíja sa", pool)
    if nabijat:
        return Recommendation(MODE_CHARGE, f"NT nabíjanie{' (balancovanie)' if cfg.balancing else ''}: SOC {s_txt} → {ciel:.0f} %", pool)
    if je_nt and cfg.balancing:
        return Recommendation(MODE_CHARGE, f"Balancovanie batérie: SOC {s_txt} – nabíjanie sa drží do konca NT", pool)
    if cfg.sell_mode == "none" and pv_kw > 0.5:
        return Recommendation(MODE_NO_EXPORT, "Predaj vypnutý – bez pretokov", pool)
    if cur is not None and _sell(cur, cfg) <= 0 and pv_kw > 0.5:
        return Recommendation(MODE_NO_EXPORT, f"Cena {c} € ≤ {cfg.sell_fee:.0f} € – predaj by bol v strate, bez pretokov", pool)
    if je_nt:
        if soc < ciel:
            return Recommendation(MODE_GRID, f"NT: SOC {s_txt} je od cieľa {ciel:.0f} % menej ako {cfg.hysteresis_soc:.0f} % – nedobíja sa, dom zo siete", pool)
        return Recommendation(MODE_GRID, f"NT: SOC {s_txt} ≥ cieľ {ciel:.0f} % – dom zo siete, batéria sa šetrí", pool)
    if v_plane and not predaj and rezerva >= 0.3 and avail < cfg.kwh_slot:
        do = datetime.fromtimestamp(pool.nt2 or pool.do, tz).strftime("%H:%M")
        if pool.rezerva_dalej and cur is not None and _sell(cur, cfg) < pool.cena_dalej:
            return Recommendation(MODE_NORMAL, f"Nepredávam – {rezerva:.1f} kWh šetrím na drahší predaj po NT ({pool.cena_dalej + cfg.sell_fee:.0f} €; NT ju celú nestihne nabiť) a dom do {do}", pool)
        return Recommendation(MODE_NORMAL, f"Nepredávam – {rezerva:.1f} kWh nechávam pre dom do {do} (aby SOC skončil na min {cfg.min_soc:.0f} %)", pool)
    if v_plane and not noc_ok:
        return Recommendation(MODE_NORMAL, "Nočný predaj vynechaný – nestihlo by sa dobiť na ranný cieľ", pool)
    if pool.hranica > 0 and avail >= 1:
        return Recommendation(MODE_NORMAL, f"Čakám: {c} € < hranica {pool.hranica:.0f} € ({okno})", pool)
    return Recommendation(MODE_NORMAL, f"Dom z batérie, nič na predaj (SOC {s_txt})", pool)
