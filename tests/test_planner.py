"""Testy plánovača (bez Home Assistant)."""

from datetime import datetime, timedelta
import importlib.util
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import pytest

_path = Path(__file__).parents[1] / "custom_components" / "ai_energy" / "planner.py"
_spec = importlib.util.spec_from_file_location("ai_energy_planner", _path)
P = importlib.util.module_from_spec(_spec)
sys.modules["ai_energy_planner"] = P
_spec.loader.exec_module(P)

TZ = ZoneInfo("Europe/Bratislava")
D0 = datetime(2026, 10, 28, tzinfo=TZ)


def ts(day: int, h: int, m: int = 0) -> int:
    return int(datetime(2026, 10, day, h, m, tzinfo=TZ).timestamp())


def prices(fn, days=(28, 29)):
    """Ceny po 15 min; fn(hodina_float) -> €/MWh."""
    out = []
    for d in days:
        start = datetime(2026, 10, d, tzinfo=TZ)
        for i in range(96):
            t = start + timedelta(minutes=15 * i)
            out.append({"t": int(t.timestamp()), "p": float(fn(t.hour + t.minute / 60))})
    return out


def sun(peak):
    """Predpoveď FVE po 30 min (sínus 7–16 h)."""
    import math

    out = []
    for d in (28, 29):
        start = datetime(2026, 10, d, tzinfo=TZ)
        for i in range(48):
            h = i / 2
            kw = peak * math.sin(math.pi * (h - 7) / 9) if 7 < h < 16 else 0.0
            out.append((int((start + timedelta(minutes=30 * i)).timestamp()), kw))
    return out


def evening_peak(h):
    if 16 <= h < 22:
        return 340
    if 6.5 <= h < 9:
        return 290
    return 200


CFG = P.PlanConfig(capacity_kwh=34, min_soc=20, max_soc=100, charge_kw=9.5, threshold=250, sell_fee=15, pv_correction=0.8)


def run(now, soc, price_fn=evening_peak, pv=(), mode=None, cfg=CFG):
    sl = P.build_slots(prices(price_fn), list(pv), int(now - now % 900), cfg)
    return sl, P.plan(sl, now, soc, TZ, cfg, mode)


def test_windows_zse():
    w = P.make_windows(ts(28, 12), TZ, CFG)
    vecer = next(x for x in w if x.od == ts(28, 13, 45))
    assert vecer.nt_od == ts(28, 13, 45) and vecer.nt_do == ts(28, 15, 45)
    assert vecer.nt2 == ts(28, 23, 45)  # nočné NT leží vo večernom okne -> nočná arbitráž
    rano = next(x for x in w if x.nt_od == ts(28, 23, 45))
    # dlhé nočné NT: okno začína, keď sa z min stihne nabiť na max (80 % z 34 kWh pri 9,5 kW ≈ 2,9 h)
    assert ts(29, 2, 40) < rano.od < ts(29, 2, 55)
    assert vecer.do == rano.od


def test_sells_down_to_min_soc_in_evening():
    # poobede je SOC 63 %, poobedné NT dobije, večer celé nad prahom -> predá až po min
    _, p = run(ts(28, 12, 50), 63)
    predaje = [s for s in p.sloty if ts(28, 16) <= s[0] < ts(28, 23, 45) and s[2] == "P"]
    assert len(predaje) >= 8
    # predaj skončí tak, aby po spotrebe domu do nočnej NT (23:45) bola batéria na min SOC
    pred_nt = [x for x in p.sloty if x[0] < ts(28, 23, 45)][-1]
    assert pred_nt[1] == pytest.approx(CFG.min_soc, abs=2)
    assert predaje[-1][1] > CFG.min_soc + 3  # rezerva pre dom


def test_never_sells_below_min():
    _, p = run(ts(28, 6), 30)
    for _, soc, a in p.sloty:
        if a == "P":
            assert soc >= CFG.min_soc - 0.01


def test_export_now_when_battery_at_min_and_sun():
    sl, p = run(ts(28, 7, 30), 19, pv=sun(12))
    rano = [a for t, _, a in p.sloty if ts(28, 8) <= t < ts(28, 9)]
    assert "E" in rano and "P" not in rano
    r = P.recommend(p, sl, ts(28, 8, 5), 19, CFG, TZ, P.MODE_SELL, pv_kw=4.0, house_kw=0.8)
    assert r.rezim == P.MODE_SELL_PV


def test_no_sale_without_energy_even_if_in_plan():
    # 20,5 % pri min 20 % = 0,17 kWh nad minimom -> predaj končí
    sl, p = run(ts(28, 18, 20), 20.5)
    r = P.recommend(p, sl, ts(28, 18, 20), 20.5, CFG, TZ, P.MODE_SELL)
    assert r.rezim != P.MODE_SELL


def test_charges_in_nt_to_target():
    sl, p = run(ts(28, 23, 50), 22)
    r = P.recommend(p, sl, ts(28, 23, 50), 22, CFG, TZ)
    assert r.rezim == P.MODE_CHARGE
    rano = next(w for w in p.okna if w.nt_od == ts(28, 23, 45))
    nt = [s for s in p.sloty if ts(28, 23, 45) <= s[0] < ts(29, 5, 45)]
    assert rano.ciel > 80
    assert max(soc for _, soc, _ in nt) == pytest.approx(rano.ciel, abs=1)


def test_grid_only_when_charged_in_nt():
    sl, p = run(ts(29, 4, 50), 100)
    r = P.recommend(p, sl, ts(29, 4, 50), 100, CFG, TZ, P.MODE_GRID)
    assert r.rezim == P.MODE_GRID


def test_night_sale_only_at_slot_start():
    # v NT sa nový predaj začína len na začiatku slotu (proti kmitaniu)
    hi = lambda h: 340 if h < 1 or 16 <= h < 22 or 6.5 <= h < 9 else 200  # noqa: E731
    sl, p = run(ts(29, 0, 1), 60, price_fn=hi)
    assert P.recommend(p, sl, ts(29, 0, 1), 60, CFG, TZ).rezim == P.MODE_SELL
    sl, p = run(ts(29, 0, 7), 60, price_fn=hi)
    assert P.recommend(p, sl, ts(29, 0, 7), 60, CFG, TZ).rezim != P.MODE_SELL


def test_zero_export_on_negative_price():
    neg = lambda h: -20 if 11 <= h < 14 else 150  # noqa: E731
    sl, p = run(ts(28, 12), 100, price_fn=neg, pv=sun(10))
    r = P.recommend(p, sl, ts(28, 12), 100, CFG, TZ, pv_kw=6)
    assert r.rezim == P.MODE_NO_EXPORT


def test_custom_tariff_single_nt():
    cfg = P.PlanConfig(capacity_kwh=20, min_soc=10, max_soc=90, charge_kw=5, threshold=200, nt_intervals=((1320, 360),))
    w = P.make_windows(ts(28, 12), TZ, cfg)
    assert all(x.do > x.od for x in w)
    sl, p = run(ts(28, 12), 50, cfg=cfg)
    assert p.sloty and all(cfg.min_soc - 0.01 <= s or a != "P" for _, s, a in p.sloty)


def _cfg(**kw):
    from dataclasses import replace

    return replace(CFG, **kw)


def test_no_sell_mode_never_sells():
    cfg = _cfg(sell_mode="none")
    sl, p = run(ts(28, 12, 50), 63, cfg=cfg)
    assert not any(a in ("P", "E") for _, _, a in p.sloty)
    assert all(x["s"] < 0 for x in sl)
    rec = P.recommend(p, sl, ts(28, 17), 63, cfg, TZ, pv_kw=2.0)
    assert rec.rezim == P.MODE_NO_EXPORT


def test_fixed_sell_price_uses_bands():
    # pevný výkup 100 €/MWh, večer 18–21 h 300 €/MWh → predáva sa len v pásme
    cfg = _cfg(sell_mode="fixed", sell_fee=0, sell_fixed=100, sell_bands=((18 * 60, 21 * 60),), sell_band_price=300, threshold=250)
    sl = P.build_slots(prices(evening_peak), [], ts(28, 12, 45), cfg, TZ)
    assert next(x for x in sl if x["t"] == ts(28, 19))["s"] == 300
    assert next(x for x in sl if x["t"] == ts(28, 17))["s"] == 100
    p = P.plan(sl, ts(28, 12, 50), 63, TZ, cfg)
    predaje = [t for t, _, a in p.sloty if a == "P"]
    assert predaje and all(ts(28, 18) <= t < ts(28, 21) or t >= ts(29, 18) for t in predaje)


def test_spot_sell_price_is_spot_minus_fee():
    sl = P.build_slots(prices(evening_peak), [], ts(28, 12), CFG, TZ)
    assert next(x for x in sl if x["t"] == ts(28, 17))["s"] == 340 - 15


def test_single_tariff_plans_without_grid_charging():
    cfg = _cfg(nt_intervals=())
    _, p = run(ts(28, 12, 50), 80, cfg=cfg)
    assert p.sloty and not any(a == "N" for _, _, a in p.sloty)
    assert any(a == "P" for _, _, a in p.sloty)  # večer predá to, čo v batérii je


def test_nt_charges_for_house_when_cheaper_than_vt():
    # nič na predaj (ceny pod prahom) – v noci sa batéria nabije na spotrebu domu do poobedňajšej NT
    flat = lambda h: 150
    cfg = _cfg(house_kw=0.8)
    _, p = run(ts(28, 22), 20, price_fn=flat, cfg=cfg)
    rano = next(w for w in p.okna if w.nt_od == ts(28, 23, 45))
    need = 0.8 * 8 / 34 * 100  # 05:45–13:45 VT, 0,8 kW, bez slnka
    assert rano.ciel == pytest.approx(cfg.min_soc + need, abs=1.5)
    assert any(a == "N" for t, _, a in p.sloty if ts(28, 23, 45) <= t < ts(29, 5, 45))
    assert not any(a == "P" for _, _, a in p.sloty)


def test_no_house_charging_when_vt_is_cheap():
    cfg = _cfg(house_kw=0.8, price_vt=150)  # 120/0,9 + 45 = 178 > 150 → neoplatí sa
    _, p = run(ts(28, 22), 20, price_fn=lambda h: 150, cfg=cfg)
    rano = next(w for w in p.okna if w.nt_od == ts(28, 23, 45))
    assert rano.ciel == pytest.approx(cfg.min_soc, abs=0.5)


def test_window_start_aligned_to_slot_high_min_soc():
    # min SOC 66 % → krátke dobitie, okno by začínalo 14:35; slot 14:30 musí patriť do okna (inak „Bez cien“)
    cfg = _cfg(min_soc=66, max_soc=100, charge_kw=10, threshold=280)
    for w in P.make_windows(ts(28, 14, 43), TZ, cfg):
        assert w.od % 900 == 0
    now = ts(28, 14, 43)
    sl, p = run(now, 86, cfg=cfg)
    rec = P.recommend(p, sl, now, 86, cfg, TZ)
    assert rec.dovod != "Bez cien – bežná prevádzka"
    assert p.sloty[0][0] == ts(28, 14, 30)
    assert rec.rezim == P.MODE_CHARGE  # plán nabíja → odporúčanie tiež


def test_min_soc_is_end_target_and_house_may_go_below():
    # pri predaji sa nechá rezerva pre dom; odporúčanie to vysvetlí
    now = ts(28, 21, 0)
    sl, p = run(now, 30)
    rez = P.house_reserve(sl, next(w for w in p.okna if w.od <= now < w.do), int(now) + 900, CFG)
    assert rez > 1.5  # ~0,8 kW do 23:45
    rec = P.recommend(p, sl, now, 30, CFG, TZ)
    assert rec.rezim != P.MODE_SELL and "pre dom" in rec.dovod
    # dom môže ísť aj pod min SOC – odporúčanie nemení režim na „dom zo siete“
    rec2 = P.recommend(p, sl, now, CFG.min_soc - 5, CFG, TZ)
    assert rec2.rezim == P.MODE_NORMAL


def test_plan_and_recommendation_agree_near_nt_target():
    # SOC 1 % pod cieľom NT: odporúčanie nenabíja (hysterézia) → plán tiež nie
    cfg = _cfg(max_soc=100)
    now = ts(28, 15, 15)
    sl, p0 = run(now, 50, cfg=cfg)
    w = next(x for x in p0.okna if x.nt_od <= now < x.nt_do)
    soc = w.ciel - 1
    sl, p = run(now, soc, cfg=cfg)
    rec = P.recommend(p, sl, now, soc, cfg, TZ)
    assert rec.rezim == P.MODE_GRID
    assert p.sloty[0][2] == "G"


def test_expensive_own_nt_does_not_block_evening_sales():
    # poobedná NT je drahšia ako večer – úseky počas vlastného nabíjania nesmú zabrať „rozpočet“ predaja
    def price(h):
        if 13.75 <= h < 15.75:
            return 455
        if 6 <= h < 23.75:
            return 350
        return 225
    cfg = _cfg(min_soc=20, max_soc=100, charge_kw=10, threshold=280, house_kw=0.8, export_kw=10)
    _, p = run(ts(28, 17), 30, price_fn=price, cfg=cfg)
    vecer = [a for t, _, a in p.sloty if ts(29, 15, 45) <= t < ts(29, 23, 45)]
    assert vecer.count("P") >= 4
    assert not any(a == "P" for t, _, a in p.sloty if ts(29, 13, 45) <= t < ts(29, 15, 45))


def test_pv_before_nt_energy_is_sold_in_evening():
    # ráno predaj na min, slnko pred NT dobije batériu, v NT do 100 %, večer drahé – večer sa má predať po min SOC
    def price(h):
        if 6 <= h < 9:
            return 400
        if 9 <= h < 13.75:
            return 330
        if 13.75 <= h < 15.75:
            return 480
        if 15.75 <= h < 22:
            return 600
        if 22 <= h < 23.75:
            return 320
        return 225
    pv = [(ts(29, h, m), 2.0) for h in range(9, 14) for m in (0, 15, 30, 45)]  # ~8 kW z FVE 9–14 h
    cfg = _cfg(min_soc=10, max_soc=100, charge_kw=10, threshold=300, house_kw=0.8, export_kw=10, pv_correction=1.0)
    _, p = run(ts(28, 19), 17, price_fn=price, pv=pv, cfg=cfg)
    pred_nt = [x for x in p.sloty if x[0] < ts(29, 23, 45)][-1]
    assert pred_nt[1] < cfg.min_soc + cfg.kwh_slot / cfg.capacity_kwh * 100  # bez dopĺňania tu ostávalo ~23 %
    # ráno sa nepredá tak veľa, aby ju NT nestihla nabiť na drahý večer (600 vs. 330–400 ráno)
    koniec_nt = next(x for x in p.sloty if x[0] == ts(29, 15, 30))
    assert koniec_nt[1] >= 97
    assert any(a == "P" for t, _, a in p.sloty if ts(29, 6) <= t < ts(29, 9))  # ráno sa predáva


def test_balancing_charges_to_full_and_holds_until_nt_end():
    cfg = _cfg(balancing=True, max_soc=90)
    now = ts(28, 23, 50)
    sl, p = run(now, 60, cfg=cfg)
    nt = [x for x in p.sloty if ts(28, 23, 45) <= x[0] < ts(29, 5, 45)]
    assert all(a in ("N", "B") for _, _, a in nt)
    assert max(soc for _, soc, _ in nt) == pytest.approx(100, abs=0.1)  # nad max SOC – balancovanie
    assert nt[-1][2] == "B"
    rec = P.recommend(p, sl, ts(29, 4), 100, cfg, TZ)
    assert rec.rezim == P.MODE_CHARGE and "Balancovanie" in rec.dovod
    # bez balancovania by v NT pri plnej batérii išiel dom zo siete
    sl0, p0 = run(ts(29, 4), 100)
    assert P.recommend(p0, sl0, ts(29, 4), 100, CFG, TZ).rezim == P.MODE_GRID


def _spicka(h):
    # ako 3. 12. 2026: večer 15–19 h extrémne drahé, NT poobede je krátka (2 h) – nestihne nabiť celú batériu
    if 15 <= h < 19:
        return 850
    if 6 <= h < 9 or 19 <= h < 22:
        return 300
    return 150 if h >= 9 else 100


def test_vt_charging_before_afternoon_nt_when_profitable():
    base = dict(capacity_kwh=34, min_soc=10, max_soc=100, charge_kw=10, export_kw=10, threshold=233, sell_fee=15, price_nt=120, price_vt=210)
    cfg_off = P.PlanConfig(**base)
    cfg_on = P.PlanConfig(**base, vt_charge=True)
    assert cfg_on.threshold_vt == pytest.approx(333)
    now = ts(28, 10)
    sl0, p0 = run(now, 15, price_fn=_spicka, cfg=cfg_off)
    sl1, p1 = run(now, 15, price_fn=_spicka, cfg=cfg_on)
    pred_nt = [(t, a) for t, _, a in p1.sloty if ts(28, 11) <= t < ts(28, 13, 45)]
    assert not any(a == "N" for t, a in [(t, a) for t, _, a in p0.sloty if ts(28, 11) <= t < ts(28, 13, 45)])
    assert any(a == "N" for _, a in pred_nt)  # VT nabíjanie tesne pred NT
    assert any(a == "N" for _, a in pred_nt[-3:])  # nadväzuje na NT
    assert p1.nakup_vt_kwh > 3 and p0.nakup_vt_kwh == 0
    spicka = lambda p: sum(1 for t, _, a in p.sloty if ts(28, 15, 45) <= t < ts(28, 19) and a == "P")  # noqa: E731
    assert spicka(p1) > spicka(p0)
    assert spicka(p1) >= 9  # batéria plná (100 %) na začiatku špičky
    # zisk po odpočítaní nákupu je vyšší
    assert p1.trzba - p1.nakup_eur > p0.trzba - p0.nakup_eur
    t_vt = min(t for t, a in pred_nt if a == "N")
    soc_vt = next(s for t, s, _ in p1.sloty if t == t_vt - 900) if t_vt > now else 15
    rec = P.recommend(p1, sl1, t_vt + 60, soc_vt, cfg_on, TZ)
    assert rec.rezim == P.MODE_CHARGE and rec.dovod.startswith("VT nabíjanie")


def test_vt_charging_skipped_when_spread_too_small():
    # večer len 300 €/MWh < prah VT 333 – vo VT sa nenabíja ani keď je zapnuté
    cfg = P.PlanConfig(capacity_kwh=34, min_soc=10, max_soc=100, charge_kw=10, export_kw=10, threshold=233, sell_fee=15, price_nt=120, price_vt=210, vt_charge=True)
    _, p = run(ts(28, 10), 15, price_fn=lambda h: 300 if 15 <= h < 22 else 150, cfg=cfg)
    assert p.nakup_vt_kwh == 0
    assert not any(a == "N" for t, _, a in p.sloty if ts(28, 10) <= t < ts(28, 13, 45))


def test_vt_charging_not_needed_when_nt_is_enough():
    # dlhá nočná NT nabije všetko – VT nabíjanie netreba
    cfg = P.PlanConfig(capacity_kwh=20, min_soc=10, max_soc=100, charge_kw=10, export_kw=10, threshold=233, sell_fee=15, price_nt=120, price_vt=210, vt_charge=True, nt_intervals=((1320, 360),))
    _, p = run(ts(28, 20), 15, price_fn=lambda h: 850 if 17 <= h < 19 else 150, cfg=cfg)
    assert p.nakup_vt_kwh == 0


def test_hourly_pv_forecast_fills_all_quarters():
    cfg = P.PlanConfig(pv_correction=1.0)
    sl = P.build_slots(prices(lambda h: 100), [(ts(28, 12), 4.0), (ts(28, 13), 2.0)], ts(28, 12), cfg, TZ)
    assert [round(x["pv"], 2) for x in sl[:6]] == [1.0, 1.0, 1.0, 1.0, 0.5, 0.5]


def test_long_nt_over_midnight_has_window_after_midnight():
    # NT 22:00–06:00, malá batéria → okno začína až pred koncom NT; po polnoci nesmie byť „Bez cien“
    cfg = P.PlanConfig(capacity_kwh=10.2, charge_kw=5, nt_intervals=((1320, 360),))
    now = ts(29, 1)
    sl = P.build_slots(prices(lambda h: 100), [], now, cfg, TZ)
    p = P.plan(sl, now, 50, TZ, cfg)
    assert "Bez cien" not in P.recommend(p, sl, now, 50, cfg, TZ).dovod

