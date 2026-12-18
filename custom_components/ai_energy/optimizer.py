"""Optimalizátor plánu batérie – čistá logika bez závislosti na Home Assistant.

Namiesto pravidiel (okná, hranica, rezervy) hľadá plán s najvyšším čistým ziskom dynamickým programovaním:
stav = energia v batérii (po ~0,25 kWh), krok = 15 min, pre každý úsek jedna z akcií

  D bežná prevádzka – FVE pokryje dom, prebytok nabíja batériu / ide do siete, deficit z batérie (po min SOC)
  G dom zo siete – batéria sa nevybíja (prebytok FVE ju nabíja)
  E predaj len z FVE – batéria stojí, celý prebytok FVE do siete
  P predaj z batérie – výkonom meniča
  N nabíjanie zo siete – v NT, vo VT len ak je zapnuté „Nabíjanie aj vo VT“
  B balancovanie – v NT nabiť na 100 % a držať (ak je zapnuté)

Zisk = predaj × (spot − poplatok) − nákup zo siete × tarifa úseku − opotrebenie × vybité kWh − marža × kWh predané z batérie.
Energia, ktorá ostane na konci horizontu, má hodnotu nákupu v NT (so stratami) – inak by sa na konci všetko vypredalo.

Výstup je rovnaký `Plan` ako pri klasickom plánovači (sloty [t, SOC, akcia], okná s cieľom NT a hranicou),
takže karty, menič aj auto fungujú bez zmeny.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, tzinfo
from typing import Any

from .planner import (
    MODE_CHARGE,
    MODE_GRID,
    MODE_NO_EXPORT,
    MODE_NORMAL,
    MODE_SELL,
    MODE_SELL_PV,
    SLOT,
    Plan,
    PlanConfig,
    Recommendation,
    _cmp,
    is_nt,
    make_windows,
)

EPS = 1e-4  # malá pokuta – pri rovnakom zisku radšej bežná prevádzka
END_DISCOUNT = 3.0  # €/MWh – koncová hodnota energie mierne pod cenou nákupu v NT
SWITCH = 0.02  # € za zmenu režimu meniča – bez zbytočného prepínania tam a späť pri takmer rovnakých cenách
MAX_LEVELS = 160
ACTS = ("D", "G", "E", "P", "N", "B")
_MODE_ACT = {MODE_SELL: "P", MODE_SELL_PV: "E", MODE_CHARGE: "N", MODE_GRID: "G"}


_is_nt = is_nt


class Optimizer:
    """Tabuľka hodnôt sa počíta raz za úsek (alebo pri zmene vstupov); SOC len vyberá štartovací bod."""

    def __init__(self) -> None:
        self._key: Any = None
        self._val: list[dict[str, list[float]]] = []
        self._ctx: dict[str, Any] = {}
        self._lock: tuple[int, str] | None = None  # (úsek, akcia) – v rámci 15 min sa akcia nemení

    # ------------------------------------------------------------ model jedného úseku

    def _step(self, i: int, e: float, akcia: str) -> tuple[float, float, dict[str, float]] | None:
        """(zisk €, nová energia kWh, toky) pre akciu v úseku i pri energii e, alebo None ak akcia nedáva zmysel."""
        c = self._ctx
        cfg: PlanConfig = c["cfg"]
        x = c["slots"][i]
        buy, sell, nt = c["buy"][i], c["sell"][i], c["nt"][i]
        emin, egrid, efull = c["emin"], c["egrid"], c["efull"]
        hs, pv = x.get("h", c["hs"]), x["pv"]
        net = pv - hs
        wear, marza = cfg.wear / 1000, cfg.margin / 1000
        b, s = buy / 1000, sell / 1000
        flows = {"exp": 0.0, "dis": 0.0, "grid_bat": 0.0, "pv_bat": 0.0}

        def prebytok(e0: float, do_baterie: bool) -> tuple[float, float]:
            """Prebytok FVE: do batérie (ak smie) a zvyšok do siete (pri zápornej cene sa obmedzí)."""
            ch = min(max(0.0, net), max(0.0, efull - e0)) if do_baterie else 0.0
            exp = max(0.0, net) - ch
            flows["pv_bat"], flows["exp"] = ch, exp if s > 0 else 0.0
            return ch, (exp * s if s > 0 else 0.0)

        if akcia == "D":
            if net >= 0:
                ch, rev = prebytok(e, True)
                return rev, e + ch, flows
            dis = min(-net, max(0.0, e - emin))
            flows["dis"] = dis
            return -(-net - dis) * b - dis * wear, e - dis, flows
        if akcia == "G":
            if net >= 0:
                ch, rev = prebytok(e, True)
                return rev - EPS, e + ch, flows
            return net * b - EPS, e, flows
        if akcia == "E":
            if net < 0.05 or s <= 0 or cfg.sell_mode == "none":
                return None
            _, rev = prebytok(e, False)
            return rev - EPS, e, flows
        if akcia == "P":
            if cfg.sell_mode == "none" or s <= 0 or e - emin < 0.3:
                return None
            z = max(0.0, min(e - emin, c["kwh_slot"] + hs - pv))
            exp = min(c["kwh_slot"], z + pv - hs)
            if exp <= 0:
                return None
            grid = max(0.0, hs - pv - z)
            flows["dis"], flows["exp"] = z, exp
            return exp * s - grid * b - z * (wear + marza) - EPS, e - z, flows
        if akcia in ("N", "B"):
            if not (nt or (cfg.vt_charge and c["vt_ok"])) or cfg.charge_kw <= 0:
                return None
            strop = efull if (nt and cfg.balancing) else egrid
            nab = c["charge_slot"]
            if c["blk"][i] and cfg.ev_bat_kw is not None:
                nab = min(nab, cfg.ev_bat_kw * SLOT / 3600)  # auto nabíja – batéria dostane len zvyšok kábla
            g = min(nab, max(0.0, strop - e))
            if akcia == "N" and g < 0.05:
                return None
            if akcia == "B" and not (nt and cfg.balancing):
                return None
            ch_pv = min(max(0.0, net), max(0.0, efull - e - g))
            flows["grid_bat"], flows["pv_bat"] = g / cfg.charge_eff, ch_pv
            kupa = g / cfg.charge_eff + max(0.0, -net)
            # pokuta rastie s časom: pri rovnakej cene radšej nabiť skôr (rezerva, keby sa predpoveď mýlila)
            return -kupa * b - EPS * i / len(c["slots"]), e + g + ch_pv, flows
        return None

    def _actions(self, i: int) -> tuple[str, ...]:
        c = self._ctx
        if c["nt"][i] and c["cfg"].balancing:
            return ("N", "B")
        if c["blk"][i]:
            return ("G", "E", "N")
        if c["nosell"][i]:
            return ("D", "G", "E", "N")  # limit predaja za deň – z batérie sa v tomto úseku nepredáva  # auto nabíja zo siete – batéria sa nevybíja (išla by do auta)
        return ("D", "G", "E", "P", "N")

    # ------------------------------------------------------------ výpočet

    def _interp(self, row: list[float], e: float) -> float:
        q = self._ctx["q"]
        k = e / q
        lo = int(k)
        if lo >= len(row) - 1:
            return row[-1]
        if lo < 0:
            return row[0]
        f = k - lo
        return row[lo] * (1 - f) + row[lo + 1] * f

    def prepare(self, slots: list[dict[str, float]], cfg: PlanConfig, tz: tzinfo) -> None:
        key = (tuple((x["t"], x["p"], round(x["pv"], 3), x.get("nosell", 0.0), round(x.get("h", 0.0), 4)) for x in slots), repr(cfg))
        if key == self._key:
            return
        efull = cfg.capacity_kwh
        levels = min(MAX_LEVELS, max(20, int(efull / 0.25)))
        q = efull / levels
        nt = [_is_nt(int(x["t"]), tz, cfg.nt_intervals) for x in slots] if cfg.nt_intervals else [False] * len(slots)
        self._ctx = {
            "cfg": cfg,
            "slots": slots,
            "buy": [cfg.price_nt if n else cfg.price_vt for n in nt],
            "sell": [x["s"] for x in slots],
            "sell0": [x["s"] for x in slots],
            "nt": nt,
            "nosell": [bool(x.get("nosell")) for x in slots],
            "blk": [any(a <= x["t"] < b for a, b in cfg.ev_blocks) for x in slots],
            "vt_ok": True,
            "emin": cfg.min_soc / 100 * efull,
            "egrid": cfg.max_soc / 100 * efull,
            "efull": efull,
            "hs": cfg.house_slot,
            "kwh_slot": cfg.kwh_slot,
            "charge_slot": cfg.charge_kw * SLOT / 3600,
            "q": q,
        }
        # hodnota energie, ktorá ostane na konci horizontu: nákup v NT so stratami, najviac však to, čo ušetrí domu vo VT
        # (inak by sa pri malom rozdiele NT/VT batéria šetrila aj vtedy, keď je plná zo slnka)
        # o kúsok menej ako nákup v NT: energia, ktorá by len ležala do konca plánu, sa nenabíja vopred
        # (nabije sa v ďalšej NT za rovnakú cenu, batéria ostane voľná pre slnko)
        koniec = max(0.0, min(cfg.price_nt / cfg.charge_eff, cfg.price_vt - cfg.wear) - END_DISCOUNT) / 1000
        emin = self._ctx["emin"]
        end = [max(0.0, j * q - emin) * koniec for j in range(levels + 1)]
        nxt: dict[str, list[float]] = {a: end for a in ACTS}
        val: list[dict[str, list[float]]] = [nxt]
        for i in range(len(slots) - 1, -1, -1):
            acts = self._actions(i)
            rows: dict[str, list[float]] = {a: [] for a in ACTS}
            for j in range(levels + 1):
                e = j * q
                cand = []
                for a in acts:
                    r = self._step(i, e, a)
                    if r is not None:
                        cand.append((a, r[0] + self._interp(nxt[a], r[1])))
                for prev in ACTS:
                    best = max((v - (SWITCH if a != prev else 0.0) for a, v in cand), default=None)
                    rows[prev].append(best if best is not None else (rows[prev][-1] if rows[prev] else 0.0))
            val.append(rows)
            nxt = rows
        val.reverse()  # val[i][predošlá akcia] = hodnota od úseku i do konca
        self._val = val
        self._key = key

    def run(
        self, slots: list[dict[str, float]], now_ts: float, soc: float, tz: tzinfo, cfg: PlanConfig, current_mode: str | None = None
    ) -> Plan:
        """Optimálny plán od aktuálneho SOC."""
        windows = [w for w in make_windows(int(now_ts), tz, cfg) if w.do > now_ts]
        out = Plan(sloty=[], okna=windows)
        if not slots:
            return out
        self.prepare(slots, cfg, tz)
        c = self._ctx
        kap = cfg.capacity_kwh
        e = max(0.0, min(kap, soc / 100 * kap))
        nakup_nt = nakup_vt = 0.0
        prev = _MODE_ACT.get(current_mode or "", "D")
        slot0 = int(now_ts - now_ts % SLOT)
        lock = self._lock[1] if self._lock and self._lock[0] == slot0 and int(slots[0]["t"]) == slot0 else None
        for i, x in enumerate(slots):
            best, br = -1e18, None
            akcie = self._actions(i)
            if i == 0 and lock in akcie and self._step(i, e, lock) is not None:
                akcie = (lock,)  # akcia zvolená na začiatku úseku platí do jeho konca, kým sa dá
            for a in akcie:
                r = self._step(i, e, a)
                if r is None:
                    continue
                v = r[0] + self._interp(self._val[i + 1][a], r[1]) - (SWITCH if a != prev else 0.0)
                if v > best:
                    best, br = v, (a, r)
            if br is None:
                break
            a, (zisk, e2, fl) = br
            prev = a
            if i == 0:
                self._lock = (int(x["t"]), a)
            if a == "D":
                deficit = x.get("h", c["hs"]) - x["pv"]
                if deficit > 0.05 and fl["dis"] < 0.05:
                    a = "G"  # batéria na min SOC – dom reálne ide zo siete (a menič ju nesmie vybíjať pod min SOC)
                else:
                    a = "F" if fl["pv_bat"] >= 0.1 else ("O" if fl["exp"] >= 0.1 else "D")
            elif a == "B" or (a == "N" and c["nt"][i] and cfg.balancing and e2 >= kap - 0.05 and e >= kap - 0.05):
                a = "B"
            out.fve_kwh += x["pv"]
            out.predaj_kwh += fl["exp"]
            out.trzba += fl["exp"] * c["sell0"][i] / 1000 if c["sell0"][i] > 0 else 0.0
            if c["nt"][i]:
                nakup_nt += fl["grid_bat"]
            else:
                nakup_vt += fl["grid_bat"]
            e = e2
            out.sloty.append([int(x["t"]), round(e / kap * 100, 1), a])
            out.koniec = int(x["t"]) + SLOT
        out.nakup_kwh = nakup_nt + nakup_vt
        out.nakup_vt_kwh = nakup_vt
        out.nakup_eur = (nakup_nt * cfg.price_nt + nakup_vt * cfg.price_vt) / 1000
        # okná pre senzory a karty: cieľ NT = najvyšší SOC v NT, hranica = najlacnejší predaj v okne
        cena = {int(x["t"]): _cmp(x, cfg) for x in slots}
        for w in windows:
            v_nt = [s for t, s, a in out.sloty if w.nt_od <= t < w.nt_do]
            w.ciel = max(v_nt) if v_nt else 0.0
            w.predaj = {t for t, _, a in out.sloty if w.od <= t < w.do and a == "P"}
            w.hranica = min(cena[t] for t in w.predaj) if w.predaj else 0.0
            w.fve_kwh = sum(x["pv"] for x in slots if w.od <= x["t"] < w.do)
            w.vt_sloty = {t for t, _, a in out.sloty if w.od <= t < w.do and a == "N" and not _is_nt(t, tz, cfg.nt_intervals)}
        return out


# ---------------------------------------------------------------- limit predaja (len vlastná výroba FVE)


def day_of(t: float, tz: tzinfo) -> str:
    return datetime.fromtimestamp(t, tz).date().isoformat()


def export_by_day(p: Plan, slots: list[dict[str, float]], soc: float, cfg: PlanConfig, tz: tzinfo, now_ts: float) -> dict[str, float]:
    """Predaj do siete (kWh) po dňoch podľa plánu – rovnaký výpočet ako odhad dňa."""
    from .planner import day_totals

    return {d["den"]: d["predaj_kwh"] for d in day_totals(p.sloty, slots, soc, cfg, tz, now_ts)}


def run_capped(
    opt: Optimizer,
    slots: list[dict[str, float]],
    now_ts: float,
    soc: float,
    tz: tzinfo,
    cfg: PlanConfig,
    current_mode: str | None,
    budgets: dict[str, float],
) -> Plan:
    """Optimálny plán, v ktorom predaj za deň neprekročí rozpočet (kWh) – vlastnú výrobu FVE.

    Ak plán bez limitu rozpočet prekročí, v danom dni sa predaj z batérie povolí len v toľkých najdrahších úsekoch,
    koľko sa zmestí do rozpočtu (po odpočítaní priameho predaja prebytkov FVE); zvyšok (kedy nabiť, kedy šetriť)
    rozhodne optimalizátor. Keď to stále nestačí, ubere sa ďalší úsek.
    """
    kwh = cfg.kwh_slot
    p = opt.run(slots, now_ts, soc, tz, cfg, current_mode)
    n: dict[str, int] = {}
    for _ in range(8):
        exp = export_by_day(p, slots, soc, cfg, tz, now_ts)
        nad = {d: exp.get(d, 0.0) - b for d, b in budgets.items() if exp.get(d, 0.0) > b + 0.5}
        if not nad:
            return p
        for d in nad:
            p_sloty = sum(1 for t, _, a in p.sloty if a == "P" and day_of(t, tz) == d)
            ine = max(0.0, exp.get(d, 0.0) - p_sloty * kwh)  # priamy predaj prebytkov FVE
            moze = max(0, int((budgets[d] - ine) // kwh))
            n[d] = min(moze, n[d] - 1) if d in n else moze
            n[d] = max(0, n[d])
        povolene: set[int] = set()
        for d, k in n.items():
            dna = sorted((x for x in slots if day_of(x["t"], tz) == d), key=lambda x: (-x["s"], x["t"]))
            povolene |= {int(x["t"]) for x in dna[:k]}
        zakaz = [dict(x, nosell=1.0) if day_of(x["t"], tz) in n and int(x["t"]) not in povolene else x for x in slots]
        p = opt.run(zakaz, now_ts, soc, tz, cfg, current_mode)
    return p


# ---------------------------------------------------------------- odporúčanie


def _hm(t: int, tz: tzinfo) -> str:
    return datetime.fromtimestamp(t, tz).strftime("%H:%M")


def recommend_opt(
    p: Plan,
    slots: list[Mapping[str, float]],
    now_ts: float,
    soc: float,
    cfg: PlanConfig,
    tz: tzinfo,
    pv_kw: float = 0.0,
    house_kw: float | None = None,
    price_now: float | None = None,
) -> Recommendation:
    """Režim pre aktuálnu chvíľu = akcia prvého úseku optimálneho plánu + zrozumiteľný dôvod."""
    slot0 = int(now_ts - now_ts % SLOT)
    pool = next((w for w in p.okna if w.od <= slot0 < w.do), None)
    if not p.sloty:
        return Recommendation(MODE_NORMAL, "Bez cien – bežná prevádzka", pool)
    cena_slot = {int(x["t"]): _cmp(x, cfg) for x in slots}
    cur = next((x for x in slots if x["t"] == slot0), None)
    cena = price_now if price_now is not None else cena_slot.get(slot0)
    c = f"{cena:.0f}" if cena is not None else "?"
    s_txt = f"{soc:.0f} %"
    a = next((r[2] for r in p.sloty if r[0] == slot0), "D")
    dalsi_p = next((r for r in p.sloty if r[0] > slot0 and r[2] == "P"), None)
    predaj_txt = f"predaj o {_hm(dalsi_p[0], tz)} za {cena_slot.get(dalsi_p[0], 0):.0f} €" if dalsi_p else None
    prebytok = pv_kw - (house_kw if house_kw is not None else cfg.house_kw)

    if a == "P":
        blok = [r for r in p.sloty if r[0] >= slot0]
        k = next((n for n, r in enumerate(blok) if r[2] != "P"), len(blok))
        do = _hm(blok[k - 1][0] + SLOT, tz)
        return Recommendation(MODE_SELL, f"Predaj {c} € – optimálny plán predáva do {do} (SOC {s_txt} → {blok[k - 1][1]:.0f} %)", pool)
    if a in ("N", "B"):
        blok = [r for r in p.sloty if r[0] >= slot0]
        k = next((n for n, r in enumerate(blok) if r[2] not in ("N", "B")), len(blok))
        ciel = max(r[1] for r in blok[:k])
        nt = _is_nt(slot0, tz, cfg.nt_intervals) if cfg.nt_intervals else False
        if a == "B" or (cfg.balancing and nt):
            return Recommendation(MODE_CHARGE, f"Balancovanie batérie: SOC {s_txt} – nabíjanie sa drží do konca NT", pool)
        tarifa = "NT" if nt else "VT"
        preco = predaj_txt or "spotrebu domu"
        return Recommendation(MODE_CHARGE, f"{tarifa} nabíjanie: SOC {s_txt} → {ciel:.0f} % – na {preco}", pool)
    if a == "E":
        return Recommendation(MODE_SELL_PV, f"Predaj len z FVE {max(0.0, prebytok):.1f} kW za {c} € – batéria sa šetrí", pool)
    if cfg.sell_mode == "none" and pv_kw > 0.5:
        return Recommendation(MODE_NO_EXPORT, "Predaj vypnutý – bez pretokov", pool)
    if cur is not None and cur["s"] <= 0 and pv_kw > 0.5:
        return Recommendation(MODE_NO_EXPORT, f"Cena {c} € ≤ {cfg.sell_fee:.0f} € – predaj by bol v strate, bez pretokov", pool)
    if a == "G":
        if soc <= cfg.min_soc + 0.5:
            return Recommendation(MODE_GRID, f"Dom zo siete – batéria je na min SOC ({s_txt})", pool)
        if predaj_txt:
            return Recommendation(MODE_GRID, f"Dom zo siete – batéria ({s_txt}) sa šetrí na {predaj_txt}", pool)
        return Recommendation(MODE_GRID, f"Dom zo siete – lacnejšie ako z batérie (SOC {s_txt})", pool)
    if predaj_txt:
        return Recommendation(MODE_NORMAL, f"Bežná prevádzka (SOC {s_txt}), ďalší {predaj_txt}", pool)
    return Recommendation(MODE_NORMAL, f"Bežná prevádzka – dom z batérie, nič na predaj (SOC {s_txt})", pool)
