"""Koordinátor plánu: každú minútu (a pri zmene vstupov) prepočíta plán a odporúčaný režim."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, time, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CAPACITY,
    CONF_EXPORT_KW,
    CONF_GRID_INVERT,
    CONF_GRID_POWER,
    CONF_NT_INTERVALS,
    CONF_PRICE_NT,
    CONF_PRICE_VT,
    CONF_PV_POWER,
    CONF_PV_TODAY,
    CONF_PV_TOMORROW,
    CONF_SELL_BAND_PRICE,
    CONF_SELL_BANDS,
    CONF_SELL_FIXED,
    CONF_SOC_ENTITY,
    DEFAULT_CAPACITY,
    DEFAULT_EXPORT_KW,
    DEFAULT_NT_INTERVALS,
    DEFAULT_PRICE_NT,
    DEFAULT_PRICE_VT,
    DOMAIN,
    SET_CHARGE_KW,
    SET_MAX_SOC,
    SET_MIN_SOC,
    SET_BALANCING,
    SET_PV_CORRECTION,
    SET_MARGIN,
    SET_WEAR,
    WEAR_EUR_MWH,
    SET_VT_CHARGE,
    SET_OPTIMIZER,
    SET_EXPORT_CAP,
    EV_MODE,
    EV_TIME,
    EV_USE_NT,
    EV_READY,
    EV_TARGET,
    CONF_EV_CAPACITY,
    DEFAULT_EV_CAPACITY,
    default_threshold,
    BAT_CONTROL,
    BAT_DUR,
    BAT_MODE,
    BAT_UNTIL,
    CONF_BAT_VOLTAGE,
    CONF_CABLE_KW,
    CONF_INV_CURRENT,
    CONF_INV_OPTION,
    CONF_INV_SELECT,
    DEFAULT_BAT_VOLTAGE,
    effective_sell_fee,
    grid_limit_kw,
    inverter_enabled,
    house_kw_estimate,
    house_sensor,
    sell_mode,
)
from .coordinator import PriceCoordinator
from .inverter import AUTO, InverterState, grid_current, should_write_current, target_mode
from .optimizer import Optimizer, day_of, recommend_opt, run_capped
from .house import house_hours, house_profile
from .ev import MODE_AI, MODE_OFF, grid_charge_blocks
from .ev_plan import EvPlan, blocks as ev_blocks_of, main_nt_end, next_time, schedule as ev_schedule
from .planner import MODE_GRID, MODE_NORMAL, MODE_SELL, PlanConfig, Recommendation, build_slots, day_totals, is_nt, nt_windows, plan, recommend
from .prices import parse_intervals, parse_pv

_LOGGER = logging.getLogger(__name__)

MODE_NAMES = {
    "predaj": "Predaj z batérie",
    "predaj_fve": "Predaj len z FVE",
    "nabijanie": "Nabíjanie zo siete",
    "siet": "Dom zo siete",
    "bez_pretokov": "Bez pretokov",
    "normal": "Bežná prevádzka",
}
HOUSE_STATS_DAYS = 7
HOUSE_PROFILE_DAYS = 28  # profil spotreby podľa hodiny a typu dňa
HOUSE_STATS_REFRESH = timedelta(hours=1)
ENERGY_UNITS = {"kwh": 1.0, "wh": 0.001, "mwh": 1000.0}


def _kw(hass: HomeAssistant, entity_id: str | None) -> float | None:
    """Výkon zo senzora v kW (W sa prepočíta podľa jednotky)."""
    if not entity_id:
        return None
    st = hass.states.get(entity_id)
    if st is None:
        return None
    try:
        v = float(st.state)
    except ValueError:
        return None
    unit = (st.attributes.get("unit_of_measurement") or "").lower()
    return v / 1000 if unit == "w" else v


def _intervals(text: str | None) -> list[tuple[int, int]]:
    try:
        return parse_intervals(text or "")
    except ValueError:
        return []


class PlanCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, prices: PriceCoordinator, settings: dict[str, float]) -> None:
        super().__init__(hass, _LOGGER, name=f"{DOMAIN}_plan", update_interval=timedelta(minutes=1), config_entry=entry)
        self.entry = entry
        self.prices = prices
        self.settings = settings
        self._last_mode: str | None = None
        self._optimizer = Optimizer()
        self._dnes: tuple[str, float | None, float | None, float] | None = None  # (deň, vyrobené, predané, kedy)
        self.limit: dict[str, Any] | None = None
        self.ev_plan: EvPlan | None = None
        self._house_hist: float | None = None  # priemerná spotreba domu z histórie (kW)
        self._house_profile: tuple[float, ...] | None = None  # kW po hodinách: pracovný deň 0–23, víkend 24–47
        self._house_hist_at = None
        self.bat: dict[str, Any] = {BAT_CONTROL: False, BAT_MODE: AUTO, BAT_DUR: "2h", BAT_UNTIL: None}
        self.bat_listeners: list = []
        self._inv = InverterState()

    @property
    def cfg(self) -> dict[str, Any]:
        return {**self.entry.data, **self.entry.options}

    @property
    def house_kw(self) -> float:
        """Priemerná spotreba domu (kW): z histórie senzora, inak z odhadu kWh/deň."""
        return self._house_hist if self._house_hist is not None else house_kw_estimate(self.cfg)

    @property
    def house_source(self) -> str:
        if self._house_profile is not None:
            return "profil senzora (hodiny, pracovný deň / víkend, 28 dní)"
        return "história senzora (7 dní)" if self._house_hist is not None else "odhad kWh/deň"

    @callback
    def async_track_inputs(self) -> None:
        """Prepočet pri zmene cien, SOC alebo predpovede FVE."""
        ids = [self.cfg.get(k) for k in (CONF_SOC_ENTITY, CONF_PV_TODAY, CONF_PV_TOMORROW)]

        @callback
        def _changed(_event: Event[EventStateChangedData]) -> None:
            self.hass.async_create_task(self.async_request_refresh())

        self.entry.async_on_unload(async_track_state_change_event(self.hass, [i for i in ids if i], _changed))
        self.entry.async_on_unload(self.prices.async_add_listener(lambda: self.hass.async_create_task(self.async_request_refresh())))

    def plan_config(self) -> PlanConfig:
        c, s = self.cfg, self.settings
        fee, nt = effective_sell_fee(c), float(c.get(CONF_PRICE_NT, DEFAULT_PRICE_NT))
        return PlanConfig(
            capacity_kwh=float(c.get(CONF_CAPACITY, DEFAULT_CAPACITY)),
            min_soc=s[SET_MIN_SOC],
            max_soc=s[SET_MAX_SOC],
            charge_kw=s[SET_CHARGE_KW],
            export_kw=float(c.get(CONF_EXPORT_KW, DEFAULT_EXPORT_KW)),
            house_kw=self.house_kw,
            house_profile=self._house_profile,
            threshold=default_threshold(nt, fee, s[SET_MARGIN], float(s.get(SET_WEAR, WEAR_EUR_MWH))),
            wear=float(s.get(SET_WEAR, WEAR_EUR_MWH)),
            margin=s[SET_MARGIN],
            sell_fee=fee,
            price_nt=nt,
            price_vt=float(c.get(CONF_PRICE_VT, DEFAULT_PRICE_VT)),
            nt_intervals=_intervals(c.get(CONF_NT_INTERVALS, DEFAULT_NT_INTERVALS)),
            pv_correction=s[SET_PV_CORRECTION] / 100,
            sell_mode=sell_mode(c),
            sell_fixed=float(c.get(CONF_SELL_FIXED) or 0),
            sell_bands=_intervals(c.get(CONF_SELL_BANDS)),
            sell_band_price=float(c.get(CONF_SELL_BAND_PRICE) or 0),
            balancing=bool(s.get(SET_BALANCING, False)),
            vt_charge=bool(s.get(SET_VT_CHARGE, False)),
            ev_blocks=tuple(self.ev_blocks()),
            ev_bat_kw=self._ev_bat_kw(),
        )

    def car_priority(self) -> bool:
        """Auto má na spoločnom kábli prednosť, ak AI Energy vie znížiť nabíjací prúd batérie (inak by sa kábel preťažil)."""
        c = self.cfg
        return inverter_enabled(c) and bool(c.get(CONF_INV_CURRENT)) and bool(self.bat.get(BAT_CONTROL))

    def _ev_bat_kw(self) -> float | None:
        """Koľko smie batéria nabíjať zo siete, keď nabíja auto (zvyšok spoločného kábla) – len keď má auto prednosť."""
        rd = getattr(self.entry, "runtime_data", None)
        cable = float(self.cfg.get(CONF_CABLE_KW) or 0)
        if rd is None or rd.ev is None or cable <= 0 or not self.car_priority():
            return None
        return max(0.0, cable - rd.ev.car_kw())

    def ev_blocks(self) -> list[tuple[int, int]]:
        """Kedy auto nabíja zo siete – vtedy sa batéria nevybíja (predaj / bežná prevádzka by išli do auta)."""
        rd = getattr(self.entry, "runtime_data", None)
        ev = rd.ev if rd else None
        if ev is None:
            return []
        d, s = ev.data or {}, ev.settings
        now = dt_util.utcnow().timestamp()
        tz = dt_util.get_default_time_zone()
        intervals = _intervals(self.cfg.get(CONF_NT_INTERVALS, DEFAULT_NT_INTERVALS))
        need = ev.car_need() if ev.settings.get(EV_MODE) != MODE_OFF else None
        car_kw = ev.car_kw()
        t = s.get(EV_TIME)
        loc = dt_util.now()
        time_ts = datetime.combine(loc.date(), t, tzinfo=loc.tzinfo).timestamp() if t else None
        if time_ts is not None and time_ts <= now:
            time_ts += 86400
        return grid_charge_blocks(
            now=now,
            mode=s.get(EV_MODE, "off"),
            connected=d.get("pripojene") is not False,
            on=bool(d.get("on")) or (d.get("nabija") is True and d.get("zdroj") != "fve"),
            zdroj=d.get("zdroj") or ("rucne" if d.get("nabija") else None),
            use_nt=bool(s.get(EV_USE_NT)),
            nt_periods=nt_windows(int(now), tz, intervals) if intervals else [],
            time_ts=time_ts,
            time_active=ev.state.time_active,
            soc_known=need is not None,
            charging=d.get("nabija"),
            need_s=need / car_kw * 3600 if need is not None and car_kw > 0 else None,
        )

    def _car_slots(self, blocks, evp: EvPlan | None) -> dict[int, float]:
        """Predpokladané nabíjanie auta po úsekoch (kW): povinné bloky (Hneď, Od času, nabíja teraz) + plán AI."""
        rd = getattr(self.entry, "runtime_data", None)
        ev = rd.ev if rd else None
        if ev is None:
            return {}
        kw = round(ev.car_kw(), 2)
        out = {t: kw for a, b in blocks for t in range(int(a), int(b), 900)}
        if evp:
            out.update(evp.sloty)
        return out

    def _car_info(self, car: dict[int, float]) -> dict[str, Any]:
        rd = getattr(self.entry, "runtime_data", None)
        ev = rd.ev if rd else None
        if ev is None or not car:
            return {}
        return {
            "sloty": [[t, kw] for t, kw in sorted(car.items())],
            "soc": ev.car_soc(),
            "ciel": float(ev.settings.get(EV_TARGET, 100)),
            "kapacita": float(ev.cfg.get(CONF_EV_CAPACITY) or DEFAULT_EV_CAPACITY),
        }

    def _ev_schedule(self, p, slots: list[dict[str, float]], now: float, tz, cfg: PlanConfig) -> EvPlan | None:
        """AI režim so SOC auta: vyber úseky nabíjania auta (do konca hlavnej NT, alebo do „Nabité do“)."""
        rd = getattr(self.entry, "runtime_data", None)
        ev = rd.ev if rd else None
        if ev is None or ev.settings.get(EV_MODE) != MODE_AI:
            return None
        need = ev.car_need()
        if need is None or (ev.data or {}).get("pripojene") is False:
            return None
        nt_only = bool(ev.settings.get(EV_USE_NT)) and bool(cfg.nt_intervals)
        if nt_only:
            termin = main_nt_end(now, tz, cfg.nt_intervals)
        else:
            r = ev.settings.get(EV_READY) or time(6, 0)
            termin = next_time(now, tz, r.hour * 60 + r.minute)
        nt = {int(x["t"]): bool(cfg.nt_intervals) and is_nt(int(x["t"]), tz, cfg.nt_intervals) for x in slots}
        buy = {t: (cfg.price_nt if v else cfg.price_vt) for t, v in nt.items()}
        sell = {int(x["t"]): x["s"] for x in slots}
        prev = self.ev_plan.sloty if self.ev_plan else None
        return ev_schedule(
            now, need, ev.car_kw(), termin, p.sloty, buy, sell, nt, nt_only,
            battery_charge_kw=cfg.charge_kw, cable_kw=float(self.cfg.get(CONF_CABLE_KW) or 0), min_kw=ev.min_kw(), prev=prev,
            car_priority=self.car_priority(),
        )

    async def _async_update_house(self) -> None:
        """Raz za hodinu: priemerná spotreba domu za posledných 7 dní zo štatistík senzora."""
        eid = house_sensor(self.cfg)
        now = dt_util.utcnow()
        if not eid:
            self._house_hist = self._house_profile = None
            return
        if self._house_hist_at and now - self._house_hist_at < HOUSE_STATS_REFRESH:
            return
        self._house_hist_at = now
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.statistics import statistics_during_period

            st = self.hass.states.get(eid)
            unit = ((st.attributes.get("unit_of_measurement") if st else "") or "").lower()
            energy = unit in ENERGY_UNITS
            start = now - timedelta(days=HOUSE_PROFILE_DAYS)
            types = {"change"} if energy else {"mean"}
            rows = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period, self.hass, start, now, {eid}, "hour", None, types
            )
            data = rows.get(eid, [])
            hodiny = house_hours(data, energy, ENERGY_UNITS.get(unit, 1.0) if energy else (0.001 if unit == "w" else 1.0))
            od7 = (now - timedelta(days=HOUSE_STATS_DAYS)).timestamp()
            vals = [kw for ts, kw in hodiny if ts >= od7]
            kw = sum(vals) / len(vals) if len(vals) >= 24 else None
            self._house_hist = round(kw, 3) if kw is not None and kw > 0 else None
            self._house_profile = house_profile(hodiny, dt_util.get_default_time_zone(), self._house_hist)
        except Exception as err:  # noqa: BLE001 – bez histórie sa použije odhad
            _LOGGER.debug("Spotreba domu z histórie nedostupná: %s", err)
            self._house_hist = self._house_profile = None

    def house_now_kw(self) -> float | None:
        eid = house_sensor(self.cfg)
        st = self.hass.states.get(eid or "")
        if st is None or (st.attributes.get("unit_of_measurement") or "").lower() not in ("w", "kw"):
            return None
        return _kw(self.hass, eid)

    def surplus_kw(self) -> float | None:
        """Prebytok, ktorý práve ide do siete (kW): z merania na elektromere, inak FVE − spotreba domu."""
        c = self.cfg
        grid = _kw(self.hass, c.get(CONF_GRID_POWER))
        if grid is not None:
            return grid if c.get(CONF_GRID_INVERT) else -grid
        pv, house = _kw(self.hass, c.get(CONF_PV_POWER)), self.house_now_kw()
        return pv - house if pv is not None and house is not None else None

    async def _async_today_energy(self, tz) -> tuple[float | None, float | None]:
        """Dnes vyrobené FVE a predané do siete (kWh) z 5-min štatistík senzorov výkonu – raz za 5 min."""
        c = self.cfg
        dnes = dt_util.now().date().isoformat()
        now = dt_util.utcnow().timestamp()
        if self._dnes and self._dnes[0] == dnes and now - self._dnes[3] < 300:
            return self._dnes[1], self._dnes[2]
        pv_e, grid_e = c.get(CONF_PV_POWER), c.get(CONF_GRID_POWER)
        vyrobene = predane = None
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.statistics import statistics_during_period

            ids = {e for e in (pv_e, grid_e) if e}
            if ids:
                rows = await get_instance(self.hass).async_add_executor_job(
                    statistics_during_period, self.hass, dt_util.start_of_local_day(), dt_util.utcnow(), ids, "5minute", None, {"mean"}
                )

                def kws(eid: str) -> list[float]:
                    st = self.hass.states.get(eid)
                    k = 0.001 if st is not None and (st.attributes.get("unit_of_measurement") or "").lower() == "w" else 1.0
                    return [float(r["mean"]) * k for r in rows.get(eid, []) if r.get("mean") is not None]

                if pv_e:
                    vyrobene = sum(max(0.0, v) for v in kws(pv_e)) * 5 / 60
                if grid_e:
                    znak = 1.0 if c.get(CONF_GRID_INVERT) else -1.0  # kladné = dodávka do siete
                    predane = sum(max(0.0, znak * v) for v in kws(grid_e)) * 5 / 60
        except Exception as err:  # noqa: BLE001 – bez histórie len podľa predpovede
            _LOGGER.debug("Dnešná výroba / predaj zo štatistík nedostupné: %s", err)
        self._dnes = (dnes, vyrobene, predane, now)
        return vyrobene, predane

    async def _budgets(self, slots: list[dict[str, float]], tz) -> dict[str, float] | None:
        """Limit predaja po dňoch (kWh): dnes = vyrobené + predpoveď do konca dňa − už predané, zajtra = predpoveď."""
        if not self.settings.get(SET_EXPORT_CAP):
            self.limit = None
            return None
        vyrobene, predane = await self._async_today_energy(tz)
        dnes = dt_util.now().date().isoformat()
        out: dict[str, float] = {}
        for x in slots:
            d = day_of(x["t"], tz)
            out[d] = out.get(d, 0.0) + x["pv"]
        zvysok = out.get(dnes, 0.0)
        out[dnes] = max(0.0, (vyrobene or 0.0) + zvysok - (predane or 0.0))
        self.limit = {
            "dnes_kwh": round(out[dnes], 1),
            "vyrobene_kwh": round(vyrobene, 1) if vyrobene is not None else None,
            "predane_kwh": round(predane, 1) if predane is not None else None,
            "predpoved_zvysok_kwh": round(zvysok, 1),
            "dni": {d: round(v, 1) for d, v in out.items()},
        }
        return out

    async def _run_plan(self, opt: bool, slots, now: float, soc: float, tz, cfg: PlanConfig):
        if opt and (budgets := await self._budgets(slots, tz)):
            return await self.hass.async_add_executor_job(
                run_capped, self._optimizer, slots, now, soc, tz, cfg, self._last_mode, budgets
            )
        if not opt:
            await self._budgets(slots, tz)
        if opt:
            # výpočet tabuľky trvá desatiny sekundy – mimo event loop; pri rovnakých vstupoch sa použije uložená
            return await self.hass.async_add_executor_job(self._optimizer.run, slots, now, soc, tz, cfg, self._last_mode)
        return plan(slots, now, soc, tz, cfg, self._last_mode)

    async def _async_update_data(self) -> dict[str, Any]:
        await self._async_update_house()
        cfg = self.plan_config()
        c = self.cfg
        now = dt_util.utcnow().timestamp()
        tz = dt_util.get_default_time_zone()

        soc_state = self.hass.states.get(c.get(CONF_SOC_ENTITY, ""))
        try:
            soc = float(soc_state.state) if soc_state else None
        except ValueError:
            soc = None
        prices = (self.prices.data or {}).get("ceny", [])
        if soc is None or not prices:
            dovod = "Chýba SOC batérie" if soc is None else "Chýbajú ceny"
            return {"plan": None, "rec": None, "dovod": dovod, "cfg": cfg, "soc": soc}

        pv: list[tuple[int, float]] = []
        for key in (CONF_PV_TODAY, CONF_PV_TOMORROW):
            st = self.hass.states.get(c.get(key) or "")
            if st is not None:
                pv.extend(parse_pv(st.attributes))

        slots = build_slots(prices, pv, int(now - now % 900), cfg, tz)
        opt = bool(self.settings.get(SET_OPTIMIZER))
        p = await self._run_plan(opt, slots, now, soc, tz, cfg)
        # plán nabíjania auta (AI + SOC auta): úseky vyberie podľa plánu batérie, potom sa batéria prepočíta s autom
        try:
            evp = self._ev_schedule(p, slots, now, tz, cfg)
        except Exception as err:  # noqa: BLE001 – plán batérie musí bežať aj keby plán auta zlyhal
            _LOGGER.warning("AI Energy: plán nabíjania auta zlyhal: %s", err)
            evp = None
        self.ev_plan = evp
        car = self._car_slots(cfg.ev_blocks, evp)  # režimy Hneď / Od času / nabíjanie teraz + plán AI
        if evp and evp.sloty:
            cfg = replace(cfg, ev_blocks=tuple(sorted([*cfg.ev_blocks, *ev_blocks_of(evp.sloty)])))
            p = await self._run_plan(opt, slots, now, soc, tz, cfg)

        p.auto = self._car_info(car)
        p.dni = day_totals(p.sloty, slots, soc, cfg, tz, now, ev_slots=car or None)
        pv_kw = _kw(self.hass, c.get(CONF_PV_POWER))
        if pv_kw is None:  # bez merania výkonu FVE použi predpoveď aktuálneho slotu
            cur = next((x for x in slots if x["t"] == int(now - now % 900)), None)
            pv_kw = cur["pv"] * 4 if cur else 0.0
        house_kw = self.house_now_kw()  # okamžitá spotreba domu, ak je senzor domu výkonový
        if opt:
            rec = recommend_opt(p, slots, now, soc, cfg, tz, pv_kw=pv_kw, house_kw=house_kw)
        else:
            rec = recommend(p, slots, now, soc, cfg, tz, self._last_mode, pv_kw=pv_kw, house_kw=house_kw)
        slot0 = int(now - now % 900)
        if rec.rezim == MODE_SELL and self.limit is not None and self.limit["dnes_kwh"] <= 0.1:
            rec = Recommendation(MODE_NORMAL, "Limit predaja: dnes už predané toľko, koľko FVE vyrobí – z batérie sa nepredáva", rec.okno)
        if rec.rezim in (MODE_SELL, MODE_NORMAL) and any(a <= slot0 < b for a, b in cfg.ev_blocks):
            rec = Recommendation(MODE_GRID, "Auto nabíja zo siete – batéria sa nevybíja (išla by do auta), dom zo siete", rec.okno)
        self._last_mode = rec.rezim
        out = {"plan": p, "rec": rec, "dovod": rec.dovod, "cfg": cfg, "soc": soc, "ciel": rec.rezim, "rucne": False, "rucne_do": None}
        if inverter_enabled(c):
            await self._async_inverter(out, now, tz, cfg)
        return out

    async def _async_inverter(self, out: dict[str, Any], now: float, tz, cfg: PlanConfig) -> None:
        """Pošle režim do selectu meniča (podľa mapovania) a postráži nabíjací prúd zo siete."""
        c, b = self.cfg, self.bat
        rec = out["rec"]
        ciel, rucne = target_mode(rec.rezim, b[BAT_MODE], b.get(BAT_UNTIL), now)
        if not rucne and b[BAT_MODE] != AUTO:  # ručný režim vypršal → späť na Auto
            b[BAT_MODE], b[BAT_UNTIL] = AUTO, None
            for cb in self.bat_listeners:
                cb()
        out["ciel"], out["rucne"], out["rucne_do"] = ciel, rucne, b.get(BAT_UNTIL) if rucne else None
        meno = MODE_NAMES.get(ciel, ciel)
        if rucne:
            do = datetime.fromtimestamp(b[BAT_UNTIL], tz).strftime("%H:%M") if b.get(BAT_UNTIL) else "natrvalo"
            out["dovod"] = f"Ručne: {meno} ({do}) – AI by: {rec.dovod}"
        control = bool(b[BAT_CONTROL])
        if not control:
            out["dovod"] = f"Len odporúčanie (Riadenie vypnuté) – {out['dovod']}"
            return

        sel = c.get(CONF_INV_SELECT)
        opt = c.get(f"{CONF_INV_OPTION}{ciel}")
        st = self.hass.states.get(sel or "")
        try:
            if st is not None and st.state not in ("unavailable", "unknown") and opt and st.state != opt:
                await self.hass.services.async_call(sel.split(".")[0], "select_option", {"entity_id": sel, "option": opt}, blocking=True)
                _LOGGER.info("AI Energy batéria: %s → %s (%s)", sel, opt, out["dovod"])

            cur_id = c.get(CONF_INV_CURRENT)
            cst = self.hass.states.get(cur_id or "")
            if cst is not None and cst.state not in ("unavailable", "unknown"):
                ev = getattr(self.entry, "runtime_data", None)
                ev_data = (ev.ev.data if ev and ev.ev else None) or {}
                grid = self.surplus_kw()
                have = float(cst.state)
                want = grid_current(
                    charging=ciel == "nabijanie",
                    charge_kw=cfg.charge_kw,
                    voltage=float(c.get(CONF_BAT_VOLTAGE, DEFAULT_BAT_VOLTAGE)),
                    cable_kw=float(c.get(CONF_CABLE_KW) or 0),
                    grid_limit_kw=grid_limit_kw(c),
                    grid_import_kw=-grid if grid is not None and c.get(CONF_GRID_POWER) else None,
                    ev_charging=bool(ev_data.get("nabija")),
                    ev_want_kw=ev.ev.car_kw() if ev and ev.ev and ev_data.get("zdroj") in ("nt", "spot", "rucne", "plan") else 0.0,
                    current_a=have,
                    max_a=float(cst.attributes.get("max", 1e9)),
                )
                if want is not None and want != round(have) and should_write_current(self._inv, want, have, now):
                    await self.hass.services.async_call(cur_id.split(".")[0], "set_value", {"entity_id": cur_id, "value": want}, blocking=True)
                    self._inv.last_current, self._inv.last_current_ts = want, now
                    _LOGGER.info("AI Energy batéria: nabíjací prúd %s A", want)
        except Exception as err:  # noqa: BLE001 – menič môže byť nedostupný, o minútu sa skúsi znova
            out["dovod"] = f"{out['dovod']} – chyba meniča: {err}"
            _LOGGER.warning("AI Energy: nepodarilo sa nastaviť menič: %s", err)
