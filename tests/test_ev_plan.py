"""Plán nabíjania auta podľa SOC (bez Home Assistant)."""

from pathlib import Path
import sys
import types

_dir = Path(__file__).parents[1] / "custom_components" / "ai_energy"
if "aie" not in sys.modules:
    pkg = types.ModuleType("aie")
    pkg.__path__ = [str(_dir)]
    sys.modules["aie"] = pkg
from aie import ev as EV, ev_plan as EP, optimizer as O, planner as P  # noqa: E402

from test_planner import TZ, prices, ts  # noqa: E402

NT = ((1425, 345), (825, 945))
BASE = dict(capacity_kwh=34, min_soc=10, max_soc=100, charge_kw=10, export_kw=10, threshold=233, sell_fee=15, price_nt=120, price_vt=210, house_kw=0.8)


def noc(h):
    return 400 if h < 6 else 150


def _maps(sl, cfg):
    nt = {int(x["t"]): P.is_nt(int(x["t"]), TZ, cfg.nt_intervals) for x in sl}
    return nt, {t: (cfg.price_nt if v else cfg.price_vt) for t, v in nt.items()}, {int(x["t"]): x["s"] for x in sl}


def test_main_nt_end_and_need():
    assert EP.main_nt_end(ts(28, 20), TZ, NT) == ts(29, 5, 45)
    assert EP.main_nt_end(ts(29, 10), TZ, NT) == ts(30, 5, 45)
    assert round(EP.need_kwh(40, 100, 60), 1) == 40.0  # 36 kWh / 0,9


def test_nt_only_schedule_avoids_battery_sales_and_reaches_target():
    cfg = P.PlanConfig(**BASE)
    now = ts(28, 23, 50)
    sl = P.build_slots(prices(noc), [], int(now - now % 900), cfg)
    p = O.Optimizer().run(sl, now, 80, TZ, cfg)
    nt, buy, sell = _maps(sl, cfg)
    need = EP.need_kwh(50, 100, 60)  # 33,3 kWh
    evp = EP.schedule(now, need, 11, EP.main_nt_end(now, TZ, NT), p.sloty, buy, sell, nt, True, battery_charge_kw=10, cable_kw=12, min_kw=4.1)
    assert evp.chyba_kwh == 0 and evp.plan_kwh >= need - 0.01
    assert all(ts(28, 23, 45) <= t < ts(29, 5, 45) for t in evp.sloty)  # len NT, do konca NT
    # plán batérie s autom: v úsekoch auta sa batéria nevybíja a nenabíja (kábel 12 kW − auto 11 kW), mimo nich v NT predáva
    cfg2 = P.PlanConfig(**BASE, ev_blocks=tuple(EP.blocks(evp.sloty)), ev_bat_kw=1.0)
    p2 = O.Optimizer().run(sl, now, 80, TZ, cfg2)
    a2 = {t: a for t, _, a in p2.sloty}
    assert not any(a2[t] in ("P", "D") for t in evp.sloty)
    soc2 = {t: x for t, x, _ in p2.sloty}
    assert all(soc2[t] - soc2[t - 900] <= 1.0 for t in evp.sloty if t - 900 in soc2)  # batéria len zvyškom kábla (1 kW)
    assert any(a == "P" for t, a in a2.items() if ts(28, 23, 45) <= t < ts(29, 5, 45))


def test_schedule_without_nt_prefers_cheap_tariff_and_respects_deadline():
    cfg = P.PlanConfig(**BASE)
    now = ts(28, 18)
    sl = P.build_slots(prices(lambda h: 150), [], int(now - now % 900), cfg)
    p = O.Optimizer().run(sl, now, 50, TZ, cfg)
    nt, buy, sell = _maps(sl, cfg)
    termin = EP.next_time(now, TZ, 6 * 60)
    evp = EP.schedule(now, 20, 11, termin, p.sloty, buy, sell, nt, False, min_kw=4.1)
    assert evp.sloty and all(nt[t] for t in evp.sloty)  # stačí NT – VT netreba
    big = EP.schedule(now, 90, 11, termin, p.sloty, buy, sell, nt, False, min_kw=4.1)
    assert any(not nt[t] for t in big.sloty) and max(big.sloty) < termin  # nestačí NT → aj VT, ale pred termínom


def test_nt_only_shortfall_reported():
    cfg = P.PlanConfig(**BASE)
    now = ts(29, 4)
    sl = P.build_slots(prices(lambda h: 150), [], int(now - now % 900), cfg)
    nt, buy, sell = _maps(sl, cfg)
    evp = EP.schedule(now, 40, 11, EP.main_nt_end(now, TZ, NT), [], buy, sell, nt, True)
    assert evp.chyba_kwh > 15 and max(evp.sloty) < ts(29, 5, 45)


def test_decide_follows_schedule():
    cfg = EV.EvConfig(max_a=16)
    st = EV.EvState()
    base = dict(now=ts(29, 1), mode="ai", manual_a=16, in_nt=True, use_nt=True, use_pv=False, is_on=True, charging=True)
    d = EV.decide(cfg, EV.EvInputs(**base, scheduled=False, plan_txt="plán 30 kWh na 100 % do 05:45, od 02:00"), st)
    assert not d.on and "od 02:00" in d.dovod
    d = EV.decide(cfg, EV.EvInputs(**base, scheduled=True), st)
    assert d.on and d.zdroj == "nt"
    # bez SOC auta (scheduled None) ako doteraz – celá NT
    assert EV.decide(cfg, EV.EvInputs(**base), EV.EvState()).on


def test_blocks_with_known_soc():
    nt = [(ts(28, 23, 45), ts(29, 5, 45))]
    # AI + NT so SOC auta: celú NT neblokuje (rieši plán auta)
    assert EV.grid_charge_blocks(ts(28, 20), "ai", True, False, None, True, nt, soc_known=True) == []
    # Hneď so SOC: na čas nabitia (1,5 h)
    assert EV.grid_charge_blocks(ts(28, 18, 5), "now", True, True, "rucne", False, nt, soc_known=True, need_s=5400) == [(ts(28, 18), ts(28, 19, 30))]


def test_car_priority_full_power_in_battery_charge_slots():
    sloty = [[ts(29, 1), 50, "N"], [ts(29, 1, 15), 60, "N"]]
    nt = {t: True for t, _, _ in sloty}
    buy = {t: 120 for t in nt}
    # batéria má prednosť: v úseku nabíjania batérie dostane auto len 12 − 10 = 2 kW (pod minimom → nič)
    e1 = EP.schedule(ts(29, 1), 5, 11, ts(29, 5, 45), sloty, buy, {}, nt, True, battery_charge_kw=10, cable_kw=12, min_kw=4.1)
    assert not e1.sloty
    # auto má prednosť: naplno
    e2 = EP.schedule(ts(29, 1), 5, 11, ts(29, 5, 45), sloty, buy, {}, nt, True, battery_charge_kw=10, cable_kw=12, min_kw=4.1, car_priority=True)
    assert e2.sloty and max(e2.sloty.values()) == 11


def test_inverter_yields_to_car():
    from aie import inverter as INV

    # kábel 12 kW, auto chce 11 kW → batéria 1 kW (≈ 19 A pri 51 V)
    assert INV.grid_current(charging=True, charge_kw=10, voltage=51, cable_kw=12, ev_want_kw=11) == 19
    assert INV.grid_current(charging=True, charge_kw=10, voltage=51, cable_kw=12) == 196


def test_car_headroom_with_priority():
    cfg = EV.EvConfig(max_a=16, cable_kw=12, battery_charge_kw=10, car_priority=True)
    a, _ = EV.headroom_a(cfg, EV.EvInputs(now=0, mode="ai", manual_a=16, plan_action="N"))
    assert a == 16  # batéria sa prispôsobí (zníži na zvyšok kábla)
    cfg.car_priority = False
    a, why = EV.headroom_a(cfg, EV.EvInputs(now=0, mode="ai", manual_a=16, plan_action="N"))
    assert a == 2 and "batéria má prednosť" in why


def test_car_charging_is_one_block():
    cfg = P.PlanConfig(**BASE)
    now = ts(28, 23, 50)
    sl = P.build_slots(prices(noc), [], int(now - now % 900), cfg)
    p = O.Optimizer().run(sl, now, 20, TZ, cfg)
    nt, buy, sell = _maps(sl, cfg)
    evp = EP.schedule(now, EP.need_kwh(60, 100, 60), 11, EP.main_nt_end(now, TZ, NT), p.sloty, buy, sell, nt, True,
                      battery_charge_kw=10, cable_kw=12, min_kw=4.1, car_priority=True)
    assert len(EP.blocks(evp.sloty)) == 1 and evp.chyba_kwh == 0
    # celá NT nestačí ani na jeden blok → všetky úseky NT, stále jeden blok
    big = EP.schedule(now, 200, 11, EP.main_nt_end(now, TZ, NT), p.sloty, buy, sell, nt, True, min_kw=4.1, car_priority=True)
    assert len(EP.blocks(big.sloty)) == 1 and big.chyba_kwh > 0


def test_schedule_sticks_to_previous_block():
    # rovnaké ceny v NT: raz vybraný blok ostáva, aj keď by iný blok bol teraz „lacnejší“
    now = ts(29, 0, 35)
    nt = {ts(29, 0) + i * 900: True for i in range(24)}
    buy = {t: 120 for t in nt}
    prev = {ts(29, 0, 30): 11, ts(29, 0, 45): 11, ts(29, 1): 11, ts(29, 1, 15): 11}
    # plán batérie teraz predáva v 00:30–01:30 → bez histórie by blok skočil inde
    sloty = [[t, 50, "P" if ts(29, 0, 30) <= t < ts(29, 1, 30) else "G"] for t in nt]
    sell = {t: 300 for t in nt}
    e = EP.schedule(now, 9, 11, ts(29, 5, 45), sloty, buy, sell, nt, True, min_kw=4.1, prev=prev, car_priority=True)
    assert min(e.sloty) == ts(29, 0, 30) and len(EP.blocks(e.sloty)) == 1
    bez = EP.schedule(now, 9, 11, ts(29, 5, 45), sloty, buy, sell, nt, True, min_kw=4.1, car_priority=True)
    assert min(bez.sloty) >= ts(29, 1, 30)
    # treba viac, než predošlý blok dá → nový výpočet
    e2 = EP.schedule(now, 60, 11, ts(29, 5, 45), sloty, buy, sell, nt, True, min_kw=4.1, prev=prev, car_priority=True)
    assert e2.plan_kwh > 40
