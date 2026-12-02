"""Riadenie nabíjačky auta: každú minútu (a pri zmenách) rozhodne a nastaví nabíjačku."""

from __future__ import annotations

from datetime import datetime, time, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CABLE_KW,
    CONF_EV_CHARGING,
    CONF_BAT_POWER,
    CONF_BAT_POWER_INVERT,
    CONF_EV_CURRENT,
    CONF_EV_CURRENT_UNIT,
    CONF_EV_MAX_A,
    CONF_EV_MIN_A,
    CONF_EV_OFF_OPTION,
    CONF_EV_ON_OPTION,
    CONF_EV_PHASES,
    CONF_EV_PLUG,
    CONF_EV_POWER,
    CONF_EV_SWITCH,
    CONF_EV_SOC,
    CONF_EV_CAPACITY,
    DEFAULT_EV_CAPACITY,
    EV_TARGET,
    EV_READY,
    CONF_GRID_INVERT,
    CONF_GRID_POWER,
    CONF_NT_INTERVALS,
    DEFAULT_CABLE_KW,
    DEFAULT_EV_MAX_A,
    DEFAULT_EV_MIN_A,
    DEFAULT_EV_PHASES,
    DEFAULT_NT_INTERVALS,
    DOMAIN,
    EV_CONTROL,
    EV_MANUAL_A,
    EV_MODE,
    EV_SPOT_LIMIT,
    EV_TIME,
    EV_USE_NT,
    EV_USE_PV,
    EV_USE_SPOT,
    SET_CHARGE_KW,
    grid_limit_kw,
    has_ev,
)
from .ev import MODE_AI, MODE_OFF, EvConfig, EvDecision, EvInputs, EvState, decide
from .ev_plan import need_kwh
from .plan_coordinator import PlanCoordinator, _kw
from .prices import is_in_intervals, parse_intervals, price_at

_LOGGER = logging.getLogger(__name__)

ON_STATES = {"on", "true", "connected", "plugged", "plugged in", "charging", "home"}


def ev_enabled(cfg: dict[str, Any]) -> bool:
    return has_ev(cfg)


def default_ev_settings(cfg: dict[str, Any]) -> dict[str, Any]:
    return {
        EV_MODE: MODE_OFF,
        EV_TIME: time(23, 45),
        EV_MANUAL_A: float(cfg.get(CONF_EV_MAX_A, DEFAULT_EV_MAX_A)),
        EV_SPOT_LIMIT: 0.0,
        EV_USE_NT: True,
        EV_USE_PV: True,
        EV_USE_SPOT: False,
        EV_CONTROL: False,
        EV_TARGET: 100.0,
        EV_READY: time(6, 0),
    }


def _truthy(state: str | None) -> bool | None:
    """Stav entity → áno/nie (binary_sensor, alebo text ako Connected / Charging)."""
    if state is None or state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    s = state.strip().lower()
    if s in ON_STATES:
        return True
    if s.startswith("charging") and "stop" not in s:
        return True
    if "connect" in s and "disconnect" not in s and "not" not in s:
        return True
    return False


class EvController(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, plan: PlanCoordinator, settings: dict[str, Any]) -> None:
        super().__init__(hass, _LOGGER, name=f"{DOMAIN}_auto", update_interval=timedelta(minutes=1), config_entry=entry)
        self.entry = entry
        self.plan = plan
        self.settings = settings
        self.state = EvState()

    @property
    def cfg(self) -> dict[str, Any]:
        return {**self.entry.data, **self.entry.options}

    def ev_config(self) -> EvConfig:
        c = self.cfg
        return EvConfig(
            phases=int(c.get(CONF_EV_PHASES, DEFAULT_EV_PHASES)),
            min_a=int(c.get(CONF_EV_MIN_A, DEFAULT_EV_MIN_A)),
            max_a=int(c.get(CONF_EV_MAX_A, DEFAULT_EV_MAX_A)),
            grid_limit_kw=grid_limit_kw(c),
            cable_kw=float(c.get(CONF_CABLE_KW, DEFAULT_CABLE_KW) or 0),
            house_kw=self.plan.house_kw,
            battery_charge_kw=float(self.plan.settings.get(SET_CHARGE_KW, 0)),
            car_priority=self.plan.car_priority(),
        )

    # ------------------------------------------------------------ SOC auta a plán nabíjania

    def car_soc(self) -> float | None:
        st = self.hass.states.get(self.cfg.get(CONF_EV_SOC) or "")
        try:
            return float(st.state) if st is not None else None
        except ValueError:
            return None

    def car_kw(self) -> float:
        """Max. výkon nabíjania auta (kW) – wallbox, spoločný kábel, istič mínus dom."""
        e = self.ev_config()
        kw = e.max_a * e.wpa / 1000
        if e.cable_kw > 0:
            kw = min(kw, e.cable_kw)
        if e.grid_limit_kw > 0:
            kw = min(kw, max(0.0, e.grid_limit_kw - e.house_kw))
        return kw

    def min_kw(self) -> float:
        e = self.ev_config()
        return e.min_a * e.wpa / 1000

    def car_need(self) -> float | None:
        """kWh zo siete do cieľového SOC (None = SOC auta nepoznáme)."""
        soc = self.car_soc()
        if soc is None:
            return None
        return need_kwh(soc, float(self.settings.get(EV_TARGET, 100)), float(self.cfg.get(CONF_EV_CAPACITY) or DEFAULT_EV_CAPACITY))

    def _plan_state(self, now: float, tz) -> tuple[bool | None, str]:
        """Je aktuálny úsek v pláne nabíjania auta? + popis plánu."""
        if self.settings[EV_MODE] != MODE_AI:
            return None, ""
        evp = getattr(self.plan, "ev_plan", None)
        if evp is None:
            return None, ""
        slot0 = int(now - now % 900)
        ciel = f"{float(self.settings.get(EV_TARGET, 100)):.0f} %"
        do = datetime.fromtimestamp(evp.termin, tz).strftime("%H:%M") if evp.termin else ""
        if evp.treba_kwh < 0.1:
            return False, f"auto je na cieli {ciel}"
        if not evp.sloty:
            return False, f"do {do} sa nedá nabiť (chýba {evp.chyba_kwh:.1f} kWh)"
        txt = f"plán {evp.plan_kwh:.0f} kWh na {ciel} do {do}, od {datetime.fromtimestamp(evp.od, tz).strftime('%H:%M')}"
        if evp.chyba_kwh > 0.5:
            txt += f" – nestihne {evp.chyba_kwh:.1f} kWh"
        return slot0 in evp.sloty, txt

    @callback
    def async_track_inputs(self) -> None:
        c = self.cfg
        ids = [c.get(k) for k in (CONF_EV_PLUG, CONF_EV_CHARGING, CONF_EV_SWITCH)]

        @callback
        def _changed(_event: Event[EventStateChangedData]) -> None:
            self.hass.async_create_task(self.async_request_refresh())

        self.entry.async_on_unload(async_track_state_change_event(self.hass, [i for i in ids if i], _changed))

        # odber zo siete: prepočítať hneď len pri prekročení limitu ističa (inak stačí raz za minútu)
        grid = c.get(CONF_GRID_POWER)
        limit = grid_limit_kw(c)
        if grid and limit > 0:

            @callback
            def _grid(_event: Event[EventStateChangedData]) -> None:
                w = self._grid_w()
                if w is not None and w > limit * 1000:
                    self.hass.async_create_task(self.async_request_refresh())

            self.entry.async_on_unload(async_track_state_change_event(self.hass, [grid], _grid))

    # ------------------------------------------------------------ vstupy

    def _state(self, key: str) -> str | None:
        eid = self.cfg.get(key)
        st = self.hass.states.get(eid) if eid else None
        return st.state if st else None

    def _grid_w(self) -> float | None:
        kw = _kw(self.hass, self.cfg.get(CONF_GRID_POWER))
        if kw is None:
            return None
        return -kw * 1000 if self.cfg.get(CONF_GRID_INVERT) else kw * 1000

    def _is_on(self) -> bool:
        c = self.cfg
        st = self._state(CONF_EV_SWITCH)
        if st is None:
            return False
        if (c.get(CONF_EV_SWITCH) or "").split(".")[0] in ("select", "input_select"):
            return st == c.get(CONF_EV_ON_OPTION)
        return st == "on"

    def _cur_unit(self) -> str:
        """Jednotka entity nabíjania: A (prúd), kW alebo W (výkon, napr. Huawei)."""
        u = (self.cfg.get(CONF_EV_CURRENT_UNIT) or "auto").lower()
        if u != "auto":
            return {"a": "A", "kw": "kW", "w": "W"}.get(u, "A")
        st = self.hass.states.get(self.cfg.get(CONF_EV_CURRENT) or "")
        um = ((st.attributes.get("unit_of_measurement") if st else "") or "").strip()
        return "kW" if um.lower() == "kw" else ("W" if um == "W" else "A")

    def _current_a(self) -> float | None:
        try:
            v = float(self._state(CONF_EV_CURRENT))
        except (TypeError, ValueError):
            return None
        wpa = self.ev_config().wpa
        u = self._cur_unit()
        return v * 1000 / wpa if u == "kW" else (v / wpa if u == "W" else v)

    def _value_for(self, amps: int) -> float:
        """Hodnota na zápis do entity nabíjania (A, kW alebo W), zarovnaná na krok a rozsah entity."""
        u, wpa = self._cur_unit(), self.ev_config().wpa
        v = amps * wpa / 1000 if u == "kW" else (amps * wpa if u == "W" else float(amps))
        st = self.hass.states.get(self.cfg.get(CONF_EV_CURRENT) or "")
        a = st.attributes if st else {}
        step = float(a.get("step") or (0.1 if u == "kW" else 1))
        v = round(round(v / step) * step, 3)
        if a.get("min") is not None:
            v = max(float(a["min"]), v)
        if a.get("max") is not None:
            v = min(float(a["max"]), v)
        return int(v) if float(v).is_integer() else v

    def _bat_charge_w(self) -> float | None:
        kw = _kw(self.hass, self.cfg.get(CONF_BAT_POWER))
        if kw is None:
            return None
        return -kw * 1000 if self.cfg.get(CONF_BAT_POWER_INVERT) else kw * 1000

    def _inputs(self) -> EvInputs:
        c, s = self.cfg, self.settings
        now = dt_util.now()
        ts = now.timestamp()
        t: time = s[EV_TIME]
        time_ts = datetime.combine(now.date(), t, tzinfo=now.tzinfo).timestamp()

        connected = _truthy(self._state(CONF_EV_PLUG)) if c.get(CONF_EV_PLUG) else True
        ev_kw = _kw(self.hass, c.get(CONF_EV_POWER))
        if ev_kw is not None:
            charging: bool | None = ev_kw > 0.5
        elif c.get(CONF_EV_CHARGING):
            charging = _truthy(self._state(CONF_EV_CHARGING))
        else:
            charging = None

        sk = self.plan.surplus_kw() if c.get(CONF_GRID_POWER) is None else None  # bez elektromera: FVE − dom
        surplus = sk * 1000 if sk is not None else None

        pd = self.plan.data or {}
        p, rec = pd.get("plan"), pd.get("rec")
        prices = (self.plan.prices.data or {}).get("ceny", [])
        intervals = parse_intervals(c.get(CONF_NT_INTERVALS, DEFAULT_NT_INTERVALS))
        sched, plan_txt = self._plan_state(ts, now.tzinfo)

        return EvInputs(
            now=ts,
            mode=s[EV_MODE],
            manual_a=int(s[EV_MANUAL_A]),
            time_ts=time_ts,
            connected=connected is not False,
            charging=charging,
            ev_w=ev_kw * 1000 if ev_kw is not None else None,
            grid_w=self._grid_w(),
            pv_surplus_w=surplus,
            in_nt=is_in_intervals(now.hour * 60 + now.minute, intervals),
            spot=price_at(prices, ts),
            plan_action=p.sloty[0][2] if p and p.sloty else None,
            rec_mode=rec.rezim if rec else None,
            use_nt=s[EV_USE_NT],
            use_pv=s[EV_USE_PV],
            use_spot=s[EV_USE_SPOT],
            spot_limit=float(s[EV_SPOT_LIMIT]),
            is_on=self._is_on(),
            current_a=self._current_a(),
            bat_charge_w=self._bat_charge_w(),
            scheduled=sched,
            plan_txt=plan_txt,
        )

    # ------------------------------------------------------------ výstup

    async def _apply(self, d: EvDecision) -> list[str]:
        """Nastaví nabíjačku. Vráti zoznam toho, čo sa zmenilo (pre záznam)."""
        c, done = self.cfg, []
        cur_id, sw_id = c.get(CONF_EV_CURRENT), c.get(CONF_EV_SWITCH)

        if d.on and d.amps is not None and cur_id:
            cur = self._current_a()
            if cur is not None and abs(cur - d.amps) >= 0.5:
                domain = cur_id.split(".")[0]
                val = self._value_for(d.amps)
                await self.hass.services.async_call(domain, "set_value", {"entity_id": cur_id, "value": val}, blocking=True)
                u = self._cur_unit()
                done.append(f"prúd {d.amps} A" if u == "A" else f"výkon {val} {u} ({d.amps} A)")

        if sw_id and self._state(CONF_EV_SWITCH) not in (None, STATE_UNAVAILABLE, STATE_UNKNOWN) and self._is_on() != d.on:
            domain = sw_id.split(".")[0]
            if domain in ("select", "input_select"):
                opt = c.get(CONF_EV_ON_OPTION) if d.on else c.get(CONF_EV_OFF_OPTION)
                if opt:
                    await self.hass.services.async_call(domain, "select_option", {"entity_id": sw_id, "option": opt}, blocking=True)
                    done.append(opt)
            else:
                await self.hass.services.async_call(domain, "turn_on" if d.on else "turn_off", {"entity_id": sw_id}, blocking=True)
                done.append("zapnuté" if d.on else "vypnuté")
        return done

    async def _async_update_data(self) -> dict[str, Any]:
        inp = self._inputs()
        d = decide(self.ev_config(), inp, self.state)
        control = bool(self.settings[EV_CONTROL])
        dovod, chyba = d.dovod, None
        if control:
            try:
                zmeny = await self._apply(d)
                if zmeny:
                    _LOGGER.info("AI Energy auto: %s (%s)", ", ".join(zmeny), d.dovod)
            except Exception as err:  # noqa: BLE001 – nabíjačka môže byť nedostupná, skúsi sa o minútu znova
                chyba = str(err)
                dovod = f"{d.dovod} – chyba nabíjačky: {err}"
                _LOGGER.warning("AI Energy auto: nepodarilo sa nastaviť nabíjačku: %s", err)
        else:
            dovod = f"Len odporúčanie (Riadenie vypnuté) – {d.dovod}"
        return {
            "on": d.on,
            "amps": d.amps,
            "zdroj": d.zdroj,
            "dovod": dovod,
            "chyba": chyba,
            "pripojene": inp.connected,
            "nabija": inp.charging,
            "riadenie": control,
            "soc_auta": self.car_soc(),
            "plan": self._plan_attrs(),
        }

    def _plan_attrs(self) -> dict[str, Any] | None:
        evp = getattr(self.plan, "ev_plan", None)
        if evp is None:
            return None
        return {
            "sloty": [[t, kw] for t, kw in sorted(evp.sloty.items())],
            "treba_kwh": round(evp.treba_kwh, 1),
            "plan_kwh": round(evp.plan_kwh, 1),
            "chyba_kwh": round(evp.chyba_kwh, 1),
            "termin": evp.termin,
        }
