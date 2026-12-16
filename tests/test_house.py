"""Profil spotreby domu (bez Home Assistant)."""

from pathlib import Path
import sys
import types

_dir = Path(__file__).parents[1] / "custom_components" / "ai_energy"
if "aie" not in sys.modules:
    pkg = types.ModuleType("aie")
    pkg.__path__ = [str(_dir)]
    sys.modules["aie"] = pkg
from aie import house as H, planner as P  # noqa: E402

from test_planner import TZ, prices, ts  # noqa: E402


def _hist(days=28, wd=0.4, we=1.0):
    # pracovný deň 0,4 kW, víkend cez deň (8–15 h) 1,0 kW, inak 0,4
    out = []
    for d in range(days):
        for h in range(24):
            t = ts(1, h) + d * 86400
            from datetime import datetime
            dd = datetime.fromtimestamp(t, TZ)
            kw = we if dd.weekday() >= 5 and 8 <= h < 15 else wd
            out.append({"start": t, "change": kw})
    return out


def test_profile_weekday_weekend():
    hours = H.house_hours(_hist(), True, 1.0)
    prof = H.house_profile(hours, TZ, 0.5)
    assert len(prof) == 48
    assert prof[12] == 0.4 and prof[24 + 12] == 1.0 and prof[24 + 3] == 0.4


def test_profile_needs_history():
    assert H.house_profile(H.house_hours(_hist(days=7), True, 1.0), TZ, 0.5) is None
    assert H.house_profile([], TZ, 0.5) is None


def test_planner_uses_profile_per_slot():
    prof = tuple([0.4] * 24 + [0.4] * 8 + [1.0] * 7 + [0.4] * 9)
    cfg = P.PlanConfig(capacity_kwh=10, house_kw=0.5, house_profile=prof)
    sl = P.build_slots(prices(lambda h: 100), [], ts(28, 0), cfg, TZ)
    from datetime import datetime
    for x in sl:
        d = datetime.fromtimestamp(x["t"], TZ)
        exp = (1.0 if d.weekday() >= 5 and 8 <= d.hour < 15 else 0.4) * 0.25
        assert abs(x["h"] - exp) < 1e-9
    # bez profilu konštanta
    sl0 = P.build_slots(prices(lambda h: 100), [], ts(28, 0), P.PlanConfig(capacity_kwh=10, house_kw=0.5), TZ)
    assert all(abs(x["h"] - 0.125) < 1e-9 for x in sl0)
