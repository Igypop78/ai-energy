"""Plán nabíjania auta podľa SOC – čistá logika bez Home Assistant.

Režim AI so známym SOC auta:
- čip **Nízka tarifa** zapnutý → auto sa nabíja len v NT a na cieľový SOC má byť na konci hlavnej (najdlhšej) NT,
- čip vypnutý → úseky (aj VT) do času „Nabité do“ sa vyberú tak, aby to vyšlo čo najlacnejšie
  vrátane ušlého predaja z batérie (počas nabíjania auta sa batéria nevybíja).

Auto sa nabíja v jednom súvislom bloku s najnižšou cenou (nákup podľa tarify + ušlý predaj batérie
v úsekoch, kde plán predáva); keď sa nevojde, v čo najmenšom počte čo najdlhších blokov.
Auto má na spoločnom kábli prednosť (batéria dostane zvyšok), ak AI Energy vie znížiť nabíjací prúd batérie;
inak má prednosť batéria a auto v úsekoch nabíjania batérie dostane len zvyšok. Plán aj tak dá autu radšej
úseky, kde batéria nenabíja (rozloženie v čase).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, tzinfo
import math

SLOT = 900
CAR_EFF = 0.9  # straty nabíjania auta


@dataclass
class EvPlan:
    sloty: dict[int, float] = field(default_factory=dict)  # začiatok úseku → kW pre auto
    treba_kwh: float = 0.0  # zo siete, vrátane strát
    plan_kwh: float = 0.0
    chyba_kwh: float = 0.0  # čo sa do termínu nestihne
    termin: int = 0

    @property
    def od(self) -> int | None:
        return min(self.sloty) if self.sloty else None


def need_kwh(soc: float, target: float, capacity_kwh: float) -> float:
    """Koľko kWh treba odobrať zo siete, aby auto malo cieľový SOC."""
    return max(0.0, (target - soc) / 100 * capacity_kwh) / CAR_EFF


def main_nt_end(now: float, tz: tzinfo, intervals: Sequence[tuple[int, int]]) -> int | None:
    """Najbližší koniec hlavnej (najdlhšej) NT – dovtedy má byť auto nabité."""
    if not intervals:
        return None
    a, b = max(intervals, key=lambda x: (x[1] - x[0]) % 1440 or 1440)
    return next_time(now, tz, b)


def next_time(now: float, tz: tzinfo, minutes: int) -> int:
    """Najbližší výskyt času (minúty od polnoci) po teraz."""
    d = datetime.fromtimestamp(now, tz)
    t = datetime.combine(d.date(), time(minutes // 60, minutes % 60), tz)
    if t.timestamp() <= now:
        t = datetime.combine(d.date() + timedelta(days=1), time(minutes // 60, minutes % 60), tz)
    return int(t.timestamp())


def schedule(
    now: float,
    need: float,
    car_kw: float,
    termin: int,
    sloty: Sequence[Sequence],
    buy: Mapping[int, float],
    sell: Mapping[int, float],
    nt: Mapping[int, bool],
    nt_only: bool,
    battery_charge_kw: float = 0.0,
    cable_kw: float = 0.0,
    min_kw: float = 0.0,
    prev: Mapping[int, float] | None = None,
    car_priority: bool = False,
) -> EvPlan:
    """Vyberie úseky pre auto. `sloty` = plán batérie [[t, soc, akcia], …] (bez auta)."""
    out = EvPlan(treba_kwh=round(need, 2), termin=termin)
    if need < 0.1 or car_kw <= 0:
        return out
    slot0 = int(now - now % SLOT)
    akcia = {int(r[0]): r[2] for r in sloty}
    kand = []
    for t in sorted(buy):
        if t < slot0 or t + SLOT > termin:
            continue
        if nt_only and not nt.get(t):
            continue
        a = akcia.get(t, "D")
        kw = car_kw
        if a in ("N", "B") and cable_kw > 0 and not car_priority:
            kw = min(car_kw, max(0.0, cable_kw - battery_charge_kw))  # batéria má na kábli prednosť
        if kw < max(min_kw, 0.5):
            kw = 0.0
        if kw <= 0:
            continue
        cena = buy[t]  # €/MWh zo siete
        if a == "P":
            cena += max(0.0, sell.get(t, 0.0))  # ušlý predaj z batérie
        if a in ("N", "B"):
            cena += 1.0  # radšej úsek, kde auto ide naplno
        if prev and t == slot0 and t in prev:
            cena -= 0.5  # rozbehnuté nabíjanie nepreskakovať
        kand.append((cena, t, kw))
    h = SLOT / 3600
    spolu = 0.0
    dostupne = {t: kw for _, t, kw in kand}
    # 0) držať predošlý plán, kým stačí – inak by nabíjanie pri rovnakých cenách v NT skákalo z bloku do bloku
    #    (začne nabíjať → zmení sa plán batérie → „najlepší“ blok je zrazu inde)
    if prev:
        drz = sorted(t for t in prev if t in dostupne)
        e_drz = sum(dostupne[t] * h for t in drz)
        if drz and e_drz >= need - 0.5 * max(dostupne[t] for t in drz) * h:
            for t in drz:
                if spolu >= need - 1e-6:
                    break
                k = min(dostupne[t], (need - spolu) / h)
                if min_kw:
                    k = max(k, min(dostupne[t], min_kw))
                out.sloty[t] = round(k, 2)
                spolu += k * h
            out.plan_kwh = round(spolu, 2)
            out.chyba_kwh = round(max(0.0, need - spolu), 2)
            return out

    def pridaj(t: int, kw: float) -> None:
        nonlocal spolu
        k = min(kw, (need - spolu) / h)
        if min_kw:
            k = max(k, min(kw, min_kw))
        out.sloty[t] = round(k, 2)
        spolu += k * h

    # súvislé úseky (bez prerušenia v čase)
    kand.sort(key=lambda x: x[1])
    runs: list[list[tuple[float, int, float]]] = []
    for x in kand:
        if runs and runs[-1][-1][1] + SLOT == x[1]:
            runs[-1].append(x)
        else:
            runs.append([x])
    # 1) jeden súvislý blok s najnižšou cenou (pri rovnakej najskôr)
    best: tuple[float, int, list] | None = None
    for run in runs:
        for i in range(len(run)):
            e = c = 0.0
            for j in range(i, len(run)):
                cena, _t, kw = run[j]
                e += kw * h
                c += cena * kw * h
                if e >= need - 1e-6:
                    if best is None or (c, run[i][1]) < (best[0], best[1]):
                        best = (c, run[i][1], run[i : j + 1])
                    break
    if best is not None:
        for _, t, kw in best[2]:
            if spolu < need - 1e-6:
                pridaj(t, kw)
    else:
        # 2) nevojde sa do jedného bloku → čo najmenej blokov: najlacnejšie (a najdlhšie) úseky celé za sebou
        runs.sort(key=lambda r: (sum(x[0] for x in r) / len(r), -len(r), r[0][1]))
        for run in runs:
            for _, t, kw in run:
                if spolu < need - 1e-6:
                    pridaj(t, kw)
    out.plan_kwh = round(spolu, 2)
    out.chyba_kwh = round(max(0.0, need - spolu), 2)
    return out


def blocks(slots: Mapping[int, float]) -> list[tuple[int, int]]:
    """Úseky nabíjania auta → súvislé intervaly (batéria sa v nich nevybíja)."""
    out: list[list[int]] = []
    for t in sorted(slots):
        if out and out[-1][1] == t:
            out[-1][1] = t + SLOT
        else:
            out.append([t, t + SLOT])
    return [(a, b) for a, b in out]


def duration_slots(need: float, car_kw: float) -> int:
    return math.ceil(need / max(car_kw * SLOT / 3600, 0.01) - 1e-9) if need > 0.1 else 0
