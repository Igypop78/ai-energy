"""Testy optimalizátora (bez Home Assistant)."""

from pathlib import Path
import sys
import time
import types

import pytest

_dir = Path(__file__).parents[1] / "custom_components" / "ai_energy"
if "aie" not in sys.modules:
    pkg = types.ModuleType("aie")
    pkg.__path__ = [str(_dir)]
    sys.modules["aie"] = pkg
from aie import optimizer as O, planner as P  # noqa: E402

from test_planner import TZ, prices, run as _run_classic, sun, ts  # noqa: E402,F401


def run(now, soc, price_fn, cfg, pv=()):
    sl = P.build_slots(prices(price_fn), list(pv), int(now - now % 900), cfg)
    opt = O.Optimizer()
    return sl, opt.run(sl, now, soc, TZ, cfg)


BASE = dict(capacity_kwh=34, min_soc=10, max_soc=100, charge_kw=10, export_kw=10, threshold=233, sell_fee=15, price_nt=120, price_vt=210, house_kw=0.8)


def spicka(h):
    if 15 <= h < 19:
        return 850
    if 6 <= h < 9 or 19 <= h < 22:
        return 300
    return 150 if h >= 9 else 100


def _akcie(p, od, do):
    return [a for t, _, a in p.sloty if od <= t < do]


def test_vt_charging_found_by_optimizer():
    cfg = P.PlanConfig(**BASE, vt_charge=True)
    t0 = time.perf_counter()
    sl, p = run(ts(28, 10), 15, spicka, cfg)
    assert time.perf_counter() - t0 < 5
    assert "N" in _akcie(p, ts(28, 10), ts(28, 13, 45))  # vo VT pred poobednou NT
    assert _akcie(p, ts(28, 15), ts(28, 19)).count("P") >= 12  # špička vrátane NT úsekov 15:00–15:45
    assert p.nakup_vt_kwh > 3
    rec = O.recommend_opt(p, sl, p.sloty[0][0] + 60, 15, cfg, TZ)
    assert rec.rezim in (P.MODE_NORMAL, P.MODE_GRID, P.MODE_CHARGE)


def test_no_vt_charging_when_switched_off():
    cfg = P.PlanConfig(**BASE)
    _, p = run(ts(28, 10), 15, spicka, cfg)
    assert p.nakup_vt_kwh == 0
    assert "N" not in _akcie(p, ts(28, 10), ts(28, 13, 45))


def test_optimizer_beats_or_matches_classic():
    cfg = P.PlanConfig(**BASE, vt_charge=True)
    sl, p = run(ts(28, 10), 15, spicka, cfg)
    _, pc = _run_classic(ts(28, 10), 15, price_fn=spicka, cfg=cfg)
    zisk = lambda x: x.trzba - x.nakup_eur  # noqa: E731
    # porovnanie na rovnakom horizonte (rozdiel v koncovom SOC je malý – tolerancia)
    assert zisk(p) >= zisk(pc) - 1.0


def test_small_spread_no_selling_below_margin():
    # predaj 220: 220 − 15 − opotrebenie 45 − marža 40 = 120 < hodnota energie (NT 133) → nepredáva sa
    cfg = P.PlanConfig(**BASE)
    _, p = run(ts(28, 10), 50, lambda h: 220 if 17 <= h < 20 else 150, cfg)
    assert "P" not in [a for _, _, a in p.sloty]


def test_charge_in_nt_for_evening_peak_and_recommend():
    cfg = P.PlanConfig(**BASE)
    sl, p = run(ts(28, 23, 50), 15, lambda h: 500 if 7 <= h < 9 else 150, cfg)
    assert "N" in _akcie(p, ts(28, 23, 45), ts(29, 5, 45))
    assert "P" in _akcie(p, ts(29, 7), ts(29, 9))
    rec = O.recommend_opt(p, sl, ts(28, 23, 50), 15, cfg, TZ)
    assert rec.rezim == P.MODE_CHARGE and rec.dovod.startswith("NT nabíjanie")
    w = next(x for x in p.okna if x.nt_od == ts(28, 23, 45))
    assert w.ciel > 50 and w.hranica == pytest.approx(500)


def test_balancing_holds_charge_in_nt():
    cfg = P.PlanConfig(**BASE, balancing=True)
    sl, p = run(ts(28, 23, 50), 60, lambda h: 150, cfg)
    nt = _akcie(p, ts(28, 23, 45), ts(29, 5, 45))
    assert set(nt) <= {"N", "B"} and nt[-1] == "B"
    assert max(s for t, s, _ in p.sloty if t < ts(29, 5, 45)) == pytest.approx(100, abs=0.5)


def test_pv_surplus_and_negative_price():
    cfg = P.PlanConfig(**BASE)
    pv = [(ts(28, h, m), 6.0) for h in range(10, 15) for m in (0, 30)]
    sl, p = run(ts(28, 9), 95, lambda h: -20 if 10 <= h < 15 else 150, cfg, pv=pv)
    assert all(a != "P" for t, _, a in p.sloty if ts(28, 10) <= t < ts(28, 15))
    rec = O.recommend_opt(p, sl, ts(28, 11), 100, cfg, TZ, pv_kw=6)
    assert rec.rezim in (P.MODE_NO_EXPORT, P.MODE_NORMAL)


def test_cache_reuses_table():
    cfg = P.PlanConfig(**BASE)
    sl = P.build_slots(prices(spicka), [], ts(28, 10), cfg)
    opt = O.Optimizer()
    opt.run(sl, ts(28, 10), 30, TZ, cfg)
    t0 = time.perf_counter()
    opt.run(sl, ts(28, 10, 5), 31, TZ, cfg)
    assert time.perf_counter() - t0 < 0.3


def test_day_totals_match_plan():
    cfg = P.PlanConfig(**BASE, vt_charge=True)
    now = ts(28, 0, 5)
    sl, p = run(now, 15, spicka, cfg)
    dni = P.day_totals(p.sloty, sl, 15, cfg, TZ, now)
    assert [d["den"] for d in dni] == ["2026-10-28", "2026-10-29"]
    d = dni[0]
    # predaj ~ tržba plánu, odber > nabíjanie zo siete (+ dom), bilancia = výnos − náklad
    assert d["predaj_kwh"] > 30 and d["vynos"] > 20
    assert d["odber_kwh"] >= p.nakup_kwh * 0.5
    assert d["bilancia"] == pytest.approx(d["vynos"] - d["naklad"], abs=0.02)
    assert sum(x["vynos"] for x in dni) == pytest.approx(p.trzba, rel=0.05)
    # klasický plán – rovnaký výpočet
    slc, pc = _run_classic(now, 15, price_fn=spicka, cfg=cfg)
    dc = P.day_totals(pc.sloty, slc, 15, cfg, TZ, now)
    assert dc[0]["predaj_kwh"] > 0 and dc[0]["naklad"] > 0


def test_ev_charging_blocks_battery_discharge():
    # v noci drahý spot (400): bez auta optimalizátor v NT predáva aj nabíja; s autom (AI + NT) sa v NT nevybíja
    def noc(h):
        return 400 if h < 6 else 150
    nts = [(ts(28, 23, 45), ts(29, 5, 45))]
    cfg0 = P.PlanConfig(**BASE)
    _, p0 = run(ts(28, 23, 50), 80, noc, cfg0)
    assert "P" in _akcie(p0, ts(28, 23, 45), ts(29, 5, 45))
    cfg = P.PlanConfig(**BASE, ev_blocks=tuple(nts))
    sl, p = run(ts(28, 23, 50), 80, noc, cfg)
    nt = _akcie(p, ts(28, 23, 45), ts(29, 5, 45))
    assert "P" not in nt and "D" not in nt
    # klasický plán rovnako
    _, pc = _run_classic(ts(28, 23, 50), 80, price_fn=noc, cfg=cfg)
    assert not any(a in ("P", "D") for t, _, a in pc.sloty if ts(28, 23, 45) <= t < ts(29, 5, 45))


def test_grid_charge_blocks():
    from aie import ev as EV

    nt = [(ts(28, 23, 45), ts(29, 5, 45)), (ts(29, 13, 45), ts(29, 15, 45))]
    now = ts(28, 20)
    # AI + NT bez SOC auta: batéria sa šetrí len keď auto naozaj nabíja (hodinu dopredu, prepočet každú minútu)
    assert EV.grid_charge_blocks(now, "ai", True, False, None, True, nt) == []
    assert EV.grid_charge_blocks(ts(29, 1, 5), "ai", True, True, "nt", True, nt, charging=True) == [(ts(29, 1), ts(29, 2))]
    # wallbox zapnutý, ale auto si neberie (plné) → nič
    assert EV.grid_charge_blocks(ts(29, 1, 5), "ai", True, True, "nt", True, nt, charging=False) == []
    # odpojené: nič
    assert EV.grid_charge_blocks(ts(29, 1, 5), "ai", False, True, "nt", True, nt) == []
    # nabíja teraz ručne: hodina dopredu
    assert EV.grid_charge_blocks(ts(28, 18, 5), "now", True, True, "rucne", False, nt) == [(ts(28, 18), ts(28, 19))]
    # z prebytkov FVE batériu neobmedzuje
    assert EV.grid_charge_blocks(ts(28, 12), "ai", True, True, "fve", False, nt) == []
    # Od času pred štartom
    assert EV.grid_charge_blocks(now, "time", True, False, None, False, nt, time_ts=ts(28, 22)) == [(ts(28, 22), ts(29, 2))]


def test_at_min_soc_house_runs_from_grid():
    # batéria na min SOC a nič na predaj → plán „Dom zo siete“, nie „Dom z batérie“ bez poklesu SOC
    cfg = P.PlanConfig(**{**BASE, "min_soc": 15})
    sl, p = run(ts(28, 22, 20), 15, lambda h: 300, cfg)
    pred_nt = [(a, s) for t, s, a in p.sloty if ts(28, 22, 15) <= t < ts(28, 23, 45)]
    assert all(a == "G" for a, _ in pred_nt)
    rec = O.recommend_opt(p, sl, ts(28, 22, 35), 15, cfg, TZ)
    assert rec.rezim == P.MODE_GRID and "min SOC" in rec.dovod


def test_action_locked_within_slot():
    # v rámci jedného 15-min úseku sa akcia nemení, aj keď sa SOC posunie
    cfg = P.PlanConfig(**BASE, vt_charge=True)
    sl = P.build_slots(prices(spicka), [], ts(28, 15), cfg)
    opt = O.Optimizer()
    p1 = opt.run(sl, ts(28, 15, 1), 60, TZ, cfg)
    a1 = p1.sloty[0][2]
    for minute, soc in ((5, 55), (9, 48), (13, 41)):
        p = opt.run(sl, ts(28, 15, minute), soc, TZ, cfg)
        assert p.sloty[0][2] == a1
    # nový úsek → nové rozhodnutie povolené (len kontrola, že beží)
    sl2 = P.build_slots(prices(spicka), [], ts(28, 15, 15), cfg)
    assert opt.run(sl2, ts(28, 15, 16), 40, TZ, cfg).sloty


def test_full_battery_used_for_house_with_small_tariff_spread():
    # issue: NT 152,6 / VT 210,5 €/MWh – NT/0,9 + opotrebenie > VT; plná batéria (zo slnka) sa má použiť pre dom,
    # nie šetriť celý deň („dom zo siete“)
    cfg = P.PlanConfig(**{**BASE, "price_nt": 152.6, "price_vt": 210.5})
    _, p = run(ts(28, 16), 90, lambda h: 150, cfg)
    vecer = [a for t, _, a in p.sloty if ts(28, 16) <= t < ts(28, 23, 45)]
    assert vecer.count("D") > len(vecer) * 0.8
    assert p.sloty[0][2] == "D"


def test_wear_setting_raises_threshold_and_holds_battery():
    from aie import const as C

    assert C.default_threshold(120, 15, 40) == pytest.approx(15 + 120 / 0.9 + 45 + 40)
    assert C.default_threshold(120, 15, 40, 100) == pytest.approx(15 + 120 / 0.9 + 100 + 40)
    # vysoké opotrebenie → pri malom rozdiele sa z batérie nepredáva
    lo = P.PlanConfig(**{**BASE, "threshold": C.default_threshold(120, 15, 40, 45)})
    hi = P.PlanConfig(**{**BASE, "wear": 150, "threshold": C.default_threshold(120, 15, 40, 150)})
    f = lambda h: 340 if 17 <= h < 20 else 150  # noqa: E731
    _, p_lo = run(ts(28, 10), 80, f, lo)
    _, p_hi = run(ts(28, 10), 80, f, hi)
    assert p_hi.predaj_kwh < p_lo.predaj_kwh


def test_export_capped_to_pv_production_per_day():
    # zima: málo slnka, drahý večer – bez limitu predá aj energiu nabitú zo siete, s limitom len toľko, koľko FVE vyrobí
    cfg = P.PlanConfig(**BASE)
    pv = [(ts(28, h, m), 2.0) for h in range(10, 14) for m in (0, 30)] + [(ts(29, h, m), 2.0) for h in range(10, 14) for m in (0, 30)]
    now = ts(28, 0, 5)
    sl = P.build_slots(prices(spicka), pv, int(now - now % 900), cfg)
    opt = O.Optimizer()
    p0 = opt.run(sl, now, 20, TZ, cfg)
    e0 = O.export_by_day(p0, sl, 20, cfg, TZ, now)
    fve = {d["den"]: d["fve_kwh"] for d in P.day_totals(p0.sloty, sl, 20, cfg, TZ, now)}
    assert e0["2026-10-28"] > fve["2026-10-28"] + 5  # bez limitu predá viac, ako vyrobí
    p = O.run_capped(opt, sl, now, 20, TZ, cfg, None, dict(fve))
    e = O.export_by_day(p, sl, 20, cfg, TZ, now)
    for d, v in fve.items():
        assert e.get(d, 0) <= v + 0.6
    assert e["2026-10-28"] > fve["2026-10-28"] * 0.7  # limit využije, nie nulu
    # predáva v najdrahších úsekoch (špička 15–19 h)
    pred = [t for t, _, a in p.sloty if a == "P" and ts(28, 0) <= t < ts(29, 0)]
    assert pred and all(ts(28, 15) <= t < ts(28, 19) for t in pred)
    # druhý výpočet so zapamätaným λ je rýchly a dá to isté
    p2 = O.run_capped(opt, sl, now + 60, 20, TZ, cfg, None, dict(fve))
    assert [a for _, _, a in p2.sloty] == [a for _, _, a in p.sloty]


def test_no_needless_night_charge_to_full():
    # Igy: v noci počas nabíjania (SOC 78 %) by zbytočne dobil na 100 % a cez deň držal plnú batériu („dom zo siete“) –
    # energia na deň stačí, nabitie navyše by len ležalo do konca plánu (koncová hodnota = cena nákupu v NT → remíza)
    cfg = P.PlanConfig(**{**BASE, "min_soc": 15, "vt_charge": True, "threshold": 253, "margin": 60})
    sl = P.build_slots(prices(lambda h: 140 if h < 14 else 210, days=(29,)), [], ts(29, 0, 45), cfg)
    p = O.Optimizer().run(sl, ts(29, 0, 45), 78, TZ, cfg, P.MODE_CHARGE)
    assert max(s for _, s, _ in p.sloty) < 85
    rano = _akcie(p, ts(29, 5, 45), ts(29, 13, 45))
    assert rano.count("D") > len(rano) * 0.8  # ráno vo VT dom z batérie
