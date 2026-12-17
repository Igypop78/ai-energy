"""Načítanie integrácie: entity sa vytvoria, plán a auto (len odporúča) bežia."""

from unittest.mock import patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ai_energy.const import DOMAIN


async def test_setup_with_ev(hass):
    hass.states.async_set("sensor.okte_prices_today", "unknown")
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("select.smartevse_mode", "Off", {"options": ["Off", "Normal"]})
    hass.states.async_set("number.smartevse_charge_current_override", "16")
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "price_today": "sensor.okte_prices_today",
            "soc_entity": "sensor.battery_soc",
            "capacity_kwh": 10,
            "house_kwh_day": 12,
            "has_ev": True,
            "ev_switch_entity": "select.smartevse_mode",
            "ev_on_option": "Normal",
            "ev_off_option": "Off",
            "ev_current_entity": "number.smartevse_charge_current_override",
            "breaker_a": 25,
        },
    )
    entry.add_to_hass(hass)
    with patch("custom_components.ai_energy.async_setup", return_value=True):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get("sensor.ai_energy_plan") is not None
    assert hass.states.get("select.ai_energy_auto_rezim").state == "off"
    assert hass.states.get("switch.ai_energy_auto_riadenie").state == "off"
    assert "Len odporúčanie" in hass.states.get("sensor.ai_energy_auto_dovod").state
    await hass.services.async_call("select", "select_option", {"entity_id": "select.ai_energy_auto_rezim", "option": "now"}, blocking=True)
    await hass.async_block_till_done()
    assert "Nabíjať hneď" in hass.states.get("sensor.ai_energy_auto_dovod").state
    # auto nabíja zo siete → plán batérie ho vidí (batéria sa vtedy nevybíja)
    await entry.runtime_data.ev.async_refresh()
    assert entry.runtime_data.plan.plan_config().ev_blocks


async def test_inverter_control(hass):
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_mock_service

    start = dt_util.start_of_local_day()
    period = [{"time": (start + timedelta(minutes=15 * i)).isoformat(), "price": 400 if i % 2 else 100} for i in range(96 * 2)]
    hass.states.async_set("sensor.okte_prices_today", "100", {"period_data": period})
    hass.states.async_set("sensor.battery_soc", "60", {"unit_of_measurement": "%"})
    opts = ["Normal", "Export Now", "Export from Battery", "Zero Export", "Charge from Grid", "Grid Only"]
    hass.states.async_set("input_select.deye_operation_mode", "Normal", {"options": opts})
    calls = async_mock_service(hass, "input_select", "select_option")
    mapping = dict(zip(["normal", "predaj_fve", "predaj", "bez_pretokov", "nabijanie", "siet"], opts))
    data = {"price_today": "sensor.okte_prices_today", "soc_entity": "sensor.battery_soc", "capacity_kwh": 10, "house_kwh_day": 12,
            "inverter_mode_entity": "input_select.deye_operation_mode", **{f"inverter_option_{k}": v for k, v in mapping.items()}}
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    with patch("custom_components.ai_energy.async_setup", return_value=True):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get("switch.ai_energy_bateria_riadenie").state == "off"
    assert hass.states.get("switch.ai_energy_balancovanie").state == "off"
    assert hass.states.get("select.ai_energy_bateria_rezim").state == "auto"
    assert not calls  # riadenie vypnuté → nič sa neposiela
    assert "Len odporúčanie" in hass.states.get("sensor.ai_energy_dovod").state

    # ručný režim Nabíjanie + zapnuté riadenie → do selectu ide „Charge from Grid“
    await hass.services.async_call("select", "select_option", {"entity_id": "select.ai_energy_bateria_rezim", "option": "nabijanie"}, blocking=True)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.ai_energy_bateria_riadenie"}, blocking=True)
    await entry.runtime_data.plan.async_refresh()
    await hass.async_block_till_done()
    assert calls and calls[-1].data["option"] == "Charge from Grid"
    st = hass.states.get("sensor.ai_energy_odporucany_rezim")
    assert st.attributes["aplikovany_rezim"] == "nabijanie" and st.attributes["rucne"] is True
    assert hass.states.get("sensor.ai_energy_dovod").state.startswith("Ručne:")


async def test_ev_power_entity_in_kw(hass):
    """Wallbox nastavovaný výkonom v kW (napr. Huawei): prúd sa prepočíta na kW."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    hass.states.async_set("sensor.okte_prices_today", "unknown")
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("switch.wallbox", "off")
    hass.states.async_set("number.wallbox_power", "7.4", {"unit_of_measurement": "kW", "min": 1.4, "max": 22, "step": 0.1})
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "price_today": "sensor.okte_prices_today", "soc_entity": "sensor.battery_soc", "capacity_kwh": 10, "house_kwh_day": 12,
            "has_ev": True, "ev_switch_entity": "switch.wallbox", "ev_current_entity": "number.wallbox_power", "ev_phases": "3",
        },
    )
    entry.add_to_hass(hass)
    with patch("custom_components.ai_energy.async_setup", return_value=True):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    # služby number/switch nahradíme až po načítaní (inak ich prepíše komponent number/switch)
    calls = async_mock_service(hass, "number", "set_value")
    async_mock_service(hass, "switch", "turn_on")
    # nastavenia auta zapíšeme priamo
    s = entry.runtime_data.ev_settings
    s["auto_prud"], s["auto_riadenie"], s["auto_rezim"] = 16, True, "now"
    await entry.runtime_data.ev.async_refresh()
    await hass.async_block_till_done()
    w = [c.data for c in calls if c.data.get("entity_id") == "number.wallbox_power"]
    assert w and w[-1]["value"] == 11.0  # 16 A × 3 × 230 V = 11,04 kW → krok 0,1


async def test_margin_and_vt_charging(hass):
    """Marža → min. predajná cena NT/VT; prepínač nabíjania vo VT; migrácia zo starého prahu."""
    from homeassistant.core import State
    from pytest_homeassistant_custom_component.common import mock_restore_cache

    # 0.11: ručne nastavený prah 263 €/MWh (poplatok 15 + 120/0,9 + 45 = 193,3 → marža 70)
    mock_restore_cache(hass, [State("number.ai_energy_prah_predaja", "263")])
    hass.states.async_set("sensor.okte_prices_today", "unknown")
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    entry = MockConfigEntry(domain=DOMAIN, data={"price_today": "sensor.okte_prices_today", "soc_entity": "sensor.battery_soc",
                                                 "capacity_kwh": 10, "house_kwh_day": 12, "price_nt": 120, "price_vt": 210, "sell_fee": 15})
    entry.add_to_hass(hass)
    with patch("custom_components.ai_energy.async_setup", return_value=True):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert float(hass.states.get("number.ai_energy_marza").state) == 70
    mp = hass.states.get("sensor.ai_energy_min_predajna_cena")
    assert round(float(mp.state)) == 263
    assert round(mp.attributes["vt"]) == 363 and mp.attributes["nabijanie_vt"] is False
    assert hass.states.get("switch.ai_energy_nabijanie_vt").state == "off"
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.ai_energy_nabijanie_vt"}, blocking=True)
    await hass.services.async_call("number", "set_value", {"entity_id": "number.ai_energy_marza", "value": 40}, blocking=True)
    await hass.async_block_till_done()
    cfg = entry.runtime_data.plan.plan_config()
    assert cfg.vt_charge is True and round(cfg.threshold) == 233 and round(cfg.threshold_vt) == 333


async def test_optimizer_switch(hass):
    """Prepínač optimalizátora: plán sa prepočíta optimalizátorom (v executore) a odporúčanie má dôvod."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    start = dt_util.start_of_local_day()
    period = [{"time": (start + timedelta(minutes=15 * i)).isoformat(), "price": 800 if 68 <= i % 96 < 76 else 120} for i in range(96 * 2)]
    hass.states.async_set("sensor.okte_prices_today", "100", {"period_data": period})
    hass.states.async_set("sensor.battery_soc", "60", {"unit_of_measurement": "%"})
    entry = MockConfigEntry(domain=DOMAIN, data={"price_today": "sensor.okte_prices_today", "soc_entity": "sensor.battery_soc", "capacity_kwh": 10, "house_kwh_day": 12})
    entry.add_to_hass(hass)
    with patch("custom_components.ai_energy.async_setup", return_value=True):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get("switch.ai_energy_optimalizator").state == "off"
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.ai_energy_optimalizator"}, blocking=True)
    await entry.runtime_data.plan.async_refresh()
    await hass.async_block_till_done()
    plan = hass.states.get("sensor.ai_energy_plan")
    assert plan.attributes["sloty"] and "P" in [x[2] for x in plan.attributes["sloty"]]
    assert hass.states.get("sensor.ai_energy_dovod").state not in ("", "unknown", None)
    # predaj len do výšky výroby FVE – plán sa prepočíta s limitom (bez FVE = 0 → z batérie sa nepredáva)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.ai_energy_predaj_len_fve"}, blocking=True)
    await entry.runtime_data.plan.async_refresh()
    await hass.async_block_till_done()
    plan = hass.states.get("sensor.ai_energy_plan")
    assert plan.attributes["limit_predaja"] is not None
    assert "P" not in [x[2] for x in plan.attributes["sloty"]]


async def test_ev_soc_schedule(hass):
    """SOC auta + AI s NT: plán nabíjania auta v NT do konca hlavnej NT, batéria s ním ráta."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    start = dt_util.start_of_local_day()
    period = [{"time": (start + timedelta(minutes=15 * i)).isoformat(), "price": 150} for i in range(96 * 2)]
    hass.states.async_set("sensor.okte_prices_today", "100", {"period_data": period})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.tesla_battery", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("select.smartevse_mode", "Off", {"options": ["Off", "Normal"]})
    hass.states.async_set("number.smartevse_charge_current_override", "16")
    entry = MockConfigEntry(domain=DOMAIN, data={
        "price_today": "sensor.okte_prices_today", "soc_entity": "sensor.battery_soc", "capacity_kwh": 10, "house_kwh_day": 12,
        "has_ev": True, "ev_switch_entity": "select.smartevse_mode", "ev_on_option": "Normal", "ev_off_option": "Off",
        "ev_current_entity": "number.smartevse_charge_current_override", "ev_soc_entity": "sensor.tesla_battery", "ev_capacity_kwh": 60,
    })
    entry.add_to_hass(hass)
    with patch("custom_components.ai_energy.async_setup", return_value=True):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get("number.ai_energy_auto_ciel_soc").state == "100.0"
    assert hass.states.get("time.ai_energy_auto_nabite_do") is not None
    await hass.services.async_call("select", "select_option", {"entity_id": "select.ai_energy_auto_rezim", "option": "ai"}, blocking=True)
    await entry.runtime_data.plan.async_refresh()
    evp = entry.runtime_data.plan.ev_plan
    assert evp is not None and evp.sloty and evp.treba_kwh > 30
    assert dt_util.as_local(dt_util.utc_from_timestamp(evp.termin)).strftime("%H:%M") == "05:45"
    await entry.runtime_data.ev.async_refresh()
    await hass.async_block_till_done()
    attrs = hass.states.get("sensor.ai_energy_auto_dovod").attributes
    assert attrs["soc_auta"] == 50 and attrs["plan"]["sloty"]
