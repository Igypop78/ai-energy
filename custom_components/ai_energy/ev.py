"""Rozhodovanie o nabíjaní auta – čistá logika bez Home Assistant (testuje sa pytestom).

Režimy:
  off   – nenabíja
  now   – nabíja hneď ručne nastaveným prúdom
  time  – čaká na nastavený čas, potom nabíja ručným prúdom; po dobití (10 min bez nabíjania) alebo odpojení vypne
  ai    – nabíja v NT, z prebytku FVE a (voliteľne) pri lacnom spote; prúd drží pod limitom ističa / kábla
"""

from __future__ import annotations

from dataclasses import dataclass
import math

MODE_OFF = "off"
MODE_NOW = "now"
MODE_TIME = "time"
MODE_AI = "ai"
EV_MODES = [MODE_OFF, MODE_NOW, MODE_TIME, MODE_AI]

PV_START_S = 120  # prebytok musí vydržať 2 min, kým sa auto zapne
PV_STOP_S = 180  # nedostatok prebytku 3 min → auto sa vypne (dovtedy beží na minime)
DONE_S = 600  # režim „od času“: 10 min bez nabíjania po nabíjaní = dobité
GRID_HOLD_S = 60  # NT/spot: keď chýba rezerva, auto ešte 1 min drží minimum (bez kmitania pri krátkych špičkách)
GRID_START_S = 60  # NT/spot: po vypnutí zapni až keď rezerva vydrží 1 min
UP_DELAY_S = 60  # prúd sa zvyšuje najskôr 1 min po poslednej zmene (znižuje sa hneď)

SELL_MODES = ("predaj", "predaj_fve")  # vtedy ide do siete batéria / drahý predaj – FVE pre auto nepoužiť


@dataclass
class EvConfig:
    phases: int = 3
    min_a: int = 6
    max_a: int = 16
    voltage: float = 230.0
    grid_limit_kw: float = 0.0  # 0 = bez limitu
    cable_kw: float = 0.0  # spoločný limit nabíjania batérie + auta, 0 = bez limitu
    house_kw: float = 0.8  # odhad spotreby domu, ak nemáme meranie odberu
    battery_charge_kw: float = 0.0  # výkon nabíjania batérie zo siete (keď plán nabíja)
    car_priority: bool = False  # auto má na kábli prednosť (AI Energy vie znížiť nabíjací prúd batérie)

    @property
    def wpa(self) -> float:
        """Wattov na 1 A."""
        return self.phases * self.voltage


@dataclass
class EvInputs:
    now: float
    mode: str
    manual_a: int
    time_ts: float | None = None  # dnešný čas štartu (unix s) pre režim „od času“
    connected: bool = True
    charging: bool | None = None  # None = nevieme
    ev_w: float | None = None  # meraný výkon nabíjačky
    grid_w: float | None = None  # odber zo siete (+) / dodávka (−)
    pv_surplus_w: float | None = None  # odhad prebytku FVE, ak nemáme grid_w
    in_nt: bool = False
    spot: float | None = None  # spotová cena teraz €/MWh
    plan_action: str | None = None  # akcia batérie v pláne (N = nabíja zo siete)
    rec_mode: str | None = None  # odporúčaný režim batérie
    use_nt: bool = True
    use_pv: bool = True
    use_spot: bool = False
    spot_limit: float = 0.0
    is_on: bool = False  # nabíjačka je teraz zapnutá
    current_a: float | None = None  # prúd nastavený teraz v nabíjačke
    bat_charge_w: float | None = None  # meraný výkon nabíjania batérie (+ nabíja); None = odhad z plánu
    scheduled: bool | None = None  # plán nabíjania podľa SOC auta: nabíjať v tomto úseku? None = bez plánu (podľa NT)
    plan_txt: str = ""  # krátky popis plánu (napr. „od 01:00, na 100 % do 05:45“)


@dataclass
class EvState:
    last_ts: float | None = None
    time_active: bool = False
    seen_charging: bool = False
    idle_since: float | None = None
    pv_ok_since: float | None = None
    pv_bad_since: float | None = None
    pv_on: bool = False
    grid_on: bool = False
    grid_low_since: float | None = None
    grid_ok_since: float | None = None
    last_amps: int | None = None
    last_amps_ts: float | None = None


@dataclass
class EvDecision:
    on: bool
    amps: int | None  # None = prúd nemeniť
    dovod: str
    zdroj: str | None = None  # nt / fve / spot / rucne


def _ev_w_now(cfg: EvConfig, inp: EvInputs) -> float:
    if inp.ev_w is not None:
        return max(0.0, inp.ev_w)
    charging = inp.charging if inp.charging is not None else (inp.is_on and inp.connected)
    return (inp.current_a or 0) * cfg.wpa if charging else 0.0


def headroom_a(cfg: EvConfig, inp: EvInputs) -> tuple[int, str | None]:
    """Koľko A môže auto brať, aby sa neprekročil istič ani kábel. Vráti (A, čo obmedzuje)."""
    ev_w = _ev_w_now(cfg, inp)
    if inp.bat_charge_w is not None:
        bat_w = max(0.0, inp.bat_charge_w)  # koľko batéria naozaj nabíja (napr. pri balancovaní takmer nič)
    else:
        bat_w = cfg.battery_charge_kw * 1000 if inp.plan_action == "N" else 0.0
        if cfg.car_priority and cfg.cable_kw > 0:
            bat_w = min(bat_w, max(0.0, cfg.cable_kw - cfg.max_a * cfg.wpa / 1000) * 1000)  # batéria uberie
    limits: list[tuple[float, str]] = []
    if cfg.grid_limit_kw > 0:
        if inp.grid_w is not None:
            other = inp.grid_w - ev_w
        else:
            other = cfg.house_kw * 1000 + bat_w
        limits.append((cfg.grid_limit_kw * 1000 - other, "istič"))
    if cfg.cable_kw > 0:
        limits.append((cfg.cable_kw * 1000 - bat_w, "kábel (batéria sa prispôsobuje)" if bat_w and cfg.car_priority else ("kábel (batéria má prednosť)" if bat_w else "kábel")))
    a, why = cfg.max_a, None
    for w, name in limits:
        x = math.floor(max(0.0, w) / cfg.wpa)
        if x < a:
            a, why = x, name
    return a, why


def _smooth(st: EvState, amps: int, now: float) -> int:
    """Prúd: zníženie hneď, zvýšenie najskôr 1 min po poslednej zmene – bez skákania hore-dole."""
    if st.last_amps is not None and amps > st.last_amps and st.last_amps_ts is not None and now - st.last_amps_ts < UP_DELAY_S:
        return st.last_amps
    if amps != st.last_amps:
        st.last_amps, st.last_amps_ts = amps, now
    return amps


def _fmt(a: int, cfg: EvConfig) -> str:
    return f"{a} A ({a * cfg.wpa / 1000:.1f} kW)"


def decide(cfg: EvConfig, inp: EvInputs, st: EvState) -> EvDecision:
    """Rozhodne, či má auto nabíjať a akým prúdom. Mení `st` (pamäť medzi volaniami)."""
    first = st.last_ts is None
    prev = st.last_ts
    st.last_ts = inp.now
    manual = max(cfg.min_a, min(cfg.max_a, int(inp.manual_a)))

    if inp.mode != MODE_TIME:
        st.time_active = False
    if inp.mode != MODE_AI:
        st.pv_on = False
        st.pv_ok_since = st.pv_bad_since = None

    if inp.mode == MODE_OFF:
        return EvDecision(False, None, "Vypnuté")

    if inp.mode == MODE_NOW:
        return EvDecision(True, manual, f"Nabíjať hneď: {_fmt(manual, cfg)}", "rucne")

    if inp.mode == MODE_TIME:
        if first and inp.is_on and inp.connected:
            st.time_active = True  # po reštarte HA pokračuj v rozbehnutom nabíjaní
        if inp.time_ts is not None and prev is not None and prev < inp.time_ts <= inp.now:
            st.time_active, st.seen_charging, st.idle_since = True, False, None
        if st.time_active and not inp.connected:
            st.time_active = False
            return EvDecision(False, None, "Od času: auto odpojené – hotovo")
        if st.time_active and inp.charging is not None:
            if inp.charging:
                st.seen_charging, st.idle_since = True, None
            elif st.seen_charging:
                if st.idle_since is None:
                    st.idle_since = inp.now
                if inp.now - st.idle_since >= DONE_S:
                    st.time_active = False
                    return EvDecision(False, None, "Od času: dobité (10 min bez nabíjania)")
        if st.time_active:
            return EvDecision(True, manual, f"Od času: nabíja {_fmt(manual, cfg)}", "rucne")
        return EvDecision(False, None, "Od času: čaká na nastavený čas")

    # ----- AI -----
    if not inp.connected:
        st.pv_on = False
        st.pv_ok_since = st.pv_bad_since = None
        return EvDecision(False, None, "AI: auto nie je pripojené")

    cap, why = headroom_a(cfg, inp)
    limit_txt = f", obmedzuje {why}" if why and cap < cfg.max_a else ""

    grid_src = None
    plan_on = (inp.use_nt and inp.in_nt) if inp.scheduled is None else inp.scheduled
    if not (plan_on or (inp.use_spot and inp.spot is not None and inp.spot <= inp.spot_limit)):
        st.grid_on, st.grid_low_since, st.grid_ok_since = False, None, None
    if plan_on and inp.scheduled is not None:
        grid_src = ("nt" if inp.in_nt else "plan", f"plán nabíjania{' (NT)' if inp.in_nt else ' (VT)'}")
    elif plan_on:
        grid_src = ("nt", "nízka tarifa")
    elif inp.use_spot and inp.spot is not None and inp.spot <= inp.spot_limit:
        grid_src = ("spot", f"lacný spot {inp.spot:.0f} €/MWh")
    if grid_src:
        st.pv_on = False
        st.pv_ok_since = st.pv_bad_since = None
        if cap < cfg.min_a:
            # najprv sa ubiera prúd; vypne sa, až keď nestačí ani minimum dlhšie ako minútu
            st.grid_ok_since = None
            if st.grid_on:
                if st.grid_low_since is None:
                    st.grid_low_since = inp.now
                if inp.now - st.grid_low_since < GRID_HOLD_S:
                    a = _smooth(st, cfg.min_a, inp.now)
                    return EvDecision(True, a, f"AI: {grid_src[1]} – rezerva klesla ({why}), držím minimum {_fmt(a, cfg)}", grid_src[0])
            st.grid_on, st.grid_low_since = False, None
            # zdroj aj bez nabíjania: auto „chce“ nabíjať – pri prednosti auta batéria uberie z kábla
            return EvDecision(False, None, f"AI: {grid_src[1]}, ale nie je rezerva ({why}) – čaká", grid_src[0])
        st.grid_low_since = None
        if not st.grid_on:
            if st.grid_ok_since is None:
                st.grid_ok_since = inp.now
            if not (inp.is_on and inp.charging) and inp.now - st.grid_ok_since < GRID_START_S and not first:
                return EvDecision(False, None, f"AI: {grid_src[1]} – rezerva {_fmt(cap, cfg)}, čakám, či vydrží")
            st.grid_on = True
        a = _smooth(st, cap, inp.now)
        return EvDecision(True, a, f"AI: {grid_src[1]} – {_fmt(a, cfg)}{limit_txt}", grid_src[0])

    if not inp.use_pv:
        if inp.scheduled is not None:
            return EvDecision(False, None, f"AI: {inp.plan_txt or 'čaká na plán'}")
        return EvDecision(False, None, "AI: mimo NT – čaká")
    if inp.rec_mode in SELL_MODES:
        st.pv_on = False
        st.pv_ok_since = st.pv_bad_since = None
        return EvDecision(False, None, "AI: drahá elektrina – predaj má prednosť pred autom")

    ev_w = _ev_w_now(cfg, inp)
    if inp.grid_w is not None:
        surplus = -inp.grid_w + ev_w  # čo by išlo do siete, keby auto nenabíjalo
    elif inp.pv_surplus_w is not None:
        surplus = inp.pv_surplus_w
    else:
        return EvDecision(False, None, "AI: mimo NT – na prebytky FVE chýba meranie odberu alebo FVE")
    pv_a = min(cap, math.floor(max(0.0, surplus) / cfg.wpa))
    kw = surplus / 1000

    if pv_a >= cfg.min_a:
        st.pv_bad_since = None
        if not st.pv_on:
            if st.pv_ok_since is None:
                st.pv_ok_since = inp.now
            if inp.now - st.pv_ok_since < PV_START_S:
                return EvDecision(False, None, f"AI: prebytok FVE {kw:.1f} kW – čakám, či vydrží")
            st.pv_on = True
        a = _smooth(st, pv_a, inp.now)
        return EvDecision(True, a, f"AI: prebytok FVE {kw:.1f} kW – {_fmt(a, cfg)}", "fve")

    st.pv_ok_since = None
    if st.pv_on:
        if st.pv_bad_since is None:
            st.pv_bad_since = inp.now
        if inp.now - st.pv_bad_since < PV_STOP_S:
            return EvDecision(True, cfg.min_a, f"AI: prebytok klesol na {kw:.1f} kW – drží minimum {cfg.min_a} A", "fve")
        st.pv_on = False
        st.pv_bad_since = None
    need = cfg.min_a * cfg.wpa / 1000
    if inp.scheduled is not None and inp.plan_txt:
        return EvDecision(False, None, f"AI: {inp.plan_txt}; FVE prebytok {max(0.0, kw):.1f} kW < {need:.1f} kW")
    return EvDecision(False, None, f"AI: čaká na NT alebo prebytok FVE ≥ {need:.1f} kW (teraz {max(0.0, kw):.1f} kW)")


# ------------------------------------------------------------------ batéria vs. auto

SLOT_S = 900
BLOCK_AHEAD_S = 3600  # pri nabíjaní „teraz“ sa batéria drží aj na ďalšiu hodinu (prepočet každú minútu)
TIME_BLOCK_S = 4 * 3600  # režim „Od času“ pred štartom – odhad dĺžky nabíjania


def grid_charge_blocks(
    now: float,
    mode: str,
    connected: bool,
    on: bool,
    zdroj: str | None,
    use_nt: bool,
    nt_periods: list[tuple[int, int]],
    time_ts: float | None = None,
    time_active: bool = False,
    soc_known: bool = False,
    need_s: float | None = None,
    charging: bool | None = None,
) -> list[tuple[int, int]]:
    """Kedy auto nabíja (alebo bude nabíjať) zo siete – vtedy sa batéria nesmie vybíjať (išla by do auta).

    - nabíja práve teraz zo siete (NT, lacný spot, ručne) → od aktuálneho úseku na čas nabitia
      (zo SOC auta, inak hodinu dopredu – prepočet každú minútu),
    - AI s nízkou tarifou bez SOC auta → len keď auto naozaj nabíja (hodinu dopredu, prepočet každú minútu);
      so SOC auta rieši AI režim plán nabíjania (ev_plan) – tu nič,
    - „Od času“ pred štartom → od nastaveného času na čas nabitia (bez SOC 4 h).
    Nabíjanie z prebytkov FVE batériu neobmedzuje.
    """
    if not connected or mode == MODE_OFF:
        return []
    slot0 = int(now - now % SLOT_S)
    out: list[tuple[int, int]] = []
    dlzka = int(math.ceil(need_s / SLOT_S) * SLOT_S) if need_s is not None else None
    nabija = on and charging is not False  # meraný odber 0 = auto je plné / nenabíja → batéria sa nešetrí
    if nabija and zdroj in ("nt", "spot", "rucne") and mode != MODE_AI:
        out.append((slot0, slot0 + (dlzka if dlzka is not None else BLOCK_AHEAD_S)))
    elif nabija and (zdroj == "spot" or (zdroj == "nt" and not soc_known)):
        out.append((slot0, slot0 + BLOCK_AHEAD_S))
    if mode == MODE_TIME and not time_active and time_ts is not None and time_ts > now:
        out.append((int(time_ts), int(time_ts) + (dlzka if dlzka is not None else TIME_BLOCK_S)))
    return [x for x in sorted(out) if x[1] > x[0]]


def is_blocked(t: float, blocks: list[tuple[int, int]] | tuple) -> bool:
    return any(a <= t < b for a, b in blocks)
