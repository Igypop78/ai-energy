"""Profil spotreby domu z hodinových štatistík – čistá logika bez Home Assistant.

Spotreba sa líši podľa hodiny aj typu dňa (cez víkend sú ľudia doma). Profil = priemerný výkon (kW) pre každú hodinu
zvlášť pre pracovný deň a víkend (so/ne), z posledných ~4 týždňov. Kde je málo dát, použije sa celkový priemer.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, tzinfo
from typing import Any

MIN_DAYS = 14  # menej histórie → bez profilu (len priemer)
MIN_SAMPLES = 2  # min. vzoriek na hodinu a typ dňa


def house_hours(rows: Iterable[Mapping[str, Any]], energy: bool, factor: float) -> list[tuple[float, float]]:
    """Riadky štatistík (hodinové) → [(začiatok hodiny ts, kW)]. energy: zmena kWh za hodinu, inak priemer W/kW."""
    out = []
    for r in rows:
        v = r.get("change") if energy else r.get("mean")
        st = r.get("start")
        if v is None or st is None:
            continue
        ts = st.timestamp() if isinstance(st, datetime) else float(st)
        kw = float(v) * factor
        if kw >= 0:
            out.append((ts, kw))
    return out


def house_profile(hours: list[tuple[float, float]], tz: tzinfo, fallback_kw: float | None) -> tuple[float, ...] | None:
    """48 hodnôt kW: 0–23 pracovný deň, 24–47 víkend. None, ak je histórie málo."""
    if not hours or not fallback_kw:
        return None
    if (max(t for t, _ in hours) - min(t for t, _ in hours)) < (MIN_DAYS - 1) * 86400:
        return None
    sums = [0.0] * 48
    counts = [0] * 48
    for ts, kw in hours:
        d = datetime.fromtimestamp(ts, tz)
        i = (24 if d.weekday() >= 5 else 0) + d.hour
        sums[i] += kw
        counts[i] += 1
    return tuple(round(sums[i] / counts[i], 3) if counts[i] >= MIN_SAMPLES else round(fallback_kw, 3) for i in range(48))
