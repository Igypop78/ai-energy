/*
 * Igy Battery Action Card + Igy EV Action Card – ovládanie AI Energy priamo z dashboardu.
 * Netreba nič nastavovať – karty si nájdu entity AI Energy samé (pevné entity_id).
 *
 *   type: custom:igy-battery-action-card
 *   type: custom:igy-ev-action-card
 */
(function () {
  'use strict';
  const VERSION = '1.9.0';
  const E = {
    mode: 'sensor.ai_energy_odporucany_rezim', why: 'sensor.ai_energy_dovod', plan: 'sensor.ai_energy_plan',
    minSoc: 'number.ai_energy_min_soc', maxSoc: 'number.ai_energy_max_soc', marza: 'number.ai_energy_marza', wear: 'number.ai_energy_opotrebenie', minPrice: 'sensor.ai_energy_min_predajna_cena', vt: 'switch.ai_energy_nabijanie_vt', opt: 'switch.ai_energy_optimalizator', cap: 'switch.ai_energy_predaj_len_fve',
    chargeKw: 'number.ai_energy_nabijaci_vykon', pvCorr: 'number.ai_energy_korekcia_fve',
    evMode: 'select.ai_energy_auto_rezim', evTime: 'time.ai_energy_auto_cas', evReady: 'time.ai_energy_auto_nabite_do', evTarget: 'number.ai_energy_auto_ciel_soc', evA: 'number.ai_energy_auto_prud',
    evWhy: 'sensor.ai_energy_auto_dovod', evCtl: 'switch.ai_energy_auto_riadenie', evNt: 'switch.ai_energy_auto_nt',
    balance: 'switch.ai_energy_balancovanie', batMode: 'select.ai_energy_bateria_rezim', batDur: 'select.ai_energy_bateria_rucne_na', batCtl: 'switch.ai_energy_bateria_riadenie',
    evPv: 'switch.ai_energy_auto_fve', evSpot: 'switch.ai_energy_auto_spot', evSpotP: 'number.ai_energy_auto_spot_cena'
  };
  const MODE = {
    predaj: ['Predaj z batérie', '#30d158', '💰'], predaj_fve: ['Predaj len z FVE', '#b4e34f', '🌤️'], nabijanie: ['Nabíjanie zo siete', '#ff453a', '🔋'],
    siet: ['Dom zo siete', '#8e8e93', '⏸️'], bez_pretokov: ['Bez pretokov', '#ffd60a', '🚫'], normal: ['Bežná prevádzka', '#64d2ff', '🏠']
  };
  const ACT = { P: 'predaj z batérie', E: 'predaj len z FVE', N: 'nabíjanie zo siete', F: 'FVE nabíja batériu', O: 'prebytok do siete', G: 'dom zo siete', D: 'dom z batérie', B: 'balancovanie batérie' };
  const DUR = [['1h', '1 h'], ['2h', '2 h'], ['4h', '4 h'], ['nt', 'do NT'], ['trvalo', 'natrvalo']];
  const EVM = [['off', 'Vypnuté'], ['now', 'Hneď'], ['time', 'Od času'], ['ai', 'AI']];
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
  const fmt = (v, d) => Number(v).toLocaleString('sk-SK', { minimumFractionDigits: d, maximumFractionDigits: d });

  const CSS = `
    ha-card { padding: 12px 16px 14px; }
    .hl { display: flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 600; color: var(--secondary-text-color); letter-spacing: .02em; }
    .hl ha-icon { --mdc-icon-size: 18px; }
    .pill { margin-left: auto; font-size: 12px; font-weight: 600; padding: 3px 10px; border-radius: 10px; white-space: nowrap; }
    .box { border-radius: 16px; background: var(--hc-surface, rgba(127,127,127,.1)); padding: 10px 12px; margin-top: 12px; display: flex; gap: 14px; align-items: center; }
    .big { font-size: 26px; font-weight: 700; color: var(--primary-text-color); font-variant-numeric: tabular-nums; line-height: 1.1; }
    .small { font-size: 12px; color: var(--secondary-text-color); }
    .why { font-size: 13px; color: var(--primary-text-color); line-height: 1.35; }
    .why.warn { color: var(--warning-color, #ffb300); }
    .sub { display: flex; font-size: 11px; color: var(--secondary-text-color); text-transform: uppercase; letter-spacing: .06em; margin: 14px 2px 4px; }
    .sub span { margin-left: auto; text-transform: none; letter-spacing: 0; }
    .row { display: flex; align-items: center; gap: 10px; font-size: 14px; color: var(--primary-text-color); padding: 6px 2px; min-height: 30px; }
    .row .l { flex: 1; } .row .l small { display: block; font-size: 12px; color: var(--secondary-text-color); }
    .row b { font-variant-numeric: tabular-nums; font-weight: 600; }
    .sl { padding: 4px 2px 2px; }
    .sl .row { padding: 0 0 2px; min-height: 0; }
    input[type=range] { -webkit-appearance: none; appearance: none; width: 100%; height: 22px; background: transparent; margin: 0; pointer-events: none; touch-action: pan-y; }
    input[type=range]::-webkit-slider-runnable-track { height: 6px; border-radius: 3px; background: linear-gradient(to right, var(--c) var(--p), rgba(127,127,127,.25) var(--p)); }
    input[type=range]::-moz-range-track { height: 6px; border-radius: 3px; background: linear-gradient(to right, var(--c) var(--p), rgba(127,127,127,.25) var(--p)); }
    input[type=range]::-webkit-slider-thumb { -webkit-appearance: none; width: 24px; height: 24px; margin-top: -9px; border-radius: 50%; background: #fff; box-shadow: 0 1px 4px rgba(0,0,0,.4); pointer-events: auto; cursor: grab; touch-action: none; }
    input[type=range]::-moz-range-thumb { width: 24px; height: 24px; border: 0; border-radius: 50%; background: #fff; box-shadow: 0 1px 4px rgba(0,0,0,.4); pointer-events: auto; cursor: grab; }
    [data-mi] { cursor: pointer; }
    [data-mi]:hover { text-decoration: underline dotted; text-underline-offset: 3px; }
    .box [data-mi]:hover, .pill[data-mi]:hover { text-decoration: none; opacity: .85; }
    .st { display: inline-flex; align-items: center; gap: 6px; }
    .st button { width: 30px; height: 30px; border-radius: 9px; border: 0; background: var(--hc-surface, rgba(127,127,127,.15)); color: var(--primary-text-color); font-size: 17px; cursor: pointer; }
    .st b { min-width: 92px; text-align: center; }
    .seg { display: flex; padding: 3px; gap: 3px; border-radius: 11px; background: var(--hc-surface, rgba(127,127,127,.12)); margin-top: 4px; }
    .seg b { flex: 1; text-align: center; font-size: 13px; font-weight: 500; padding: 7px 0; border-radius: 8px; color: var(--primary-text-color); cursor: pointer; }
    .seg b.on { background: var(--primary-color, #0a84ff); color: var(--text-primary-color, #fff); font-weight: 600; }
    .chips { display: flex; flex-wrap: wrap; gap: 6px; padding: 4px 2px; }
    .chip { font-size: 12px; padding: 6px 11px; border-radius: 16px; cursor: pointer; background: var(--hc-surface, rgba(127,127,127,.12)); color: var(--secondary-text-color); border: 1px solid transparent; }
    .chip.on { color: #30d158; background: rgba(48,209,88,.13); border-color: rgba(48,209,88,.45); }
    .tgl { position: relative; width: 44px; height: 26px; border-radius: 13px; background: rgba(127,127,127,.35); cursor: pointer; flex: none; transition: background .15s; }
    .tgl:after { content: ''; position: absolute; top: 3px; left: 3px; width: 20px; height: 20px; border-radius: 50%; background: #fff; transition: left .15s; }
    .tgl.on { background: #30d158; } .tgl.on:after { left: 21px; }
    input[type=time] { font: inherit; font-weight: 600; color: var(--primary-text-color); background: var(--hc-surface, rgba(127,127,127,.15)); border: 0; border-radius: 9px; padding: 5px 10px; }
    .more { font-size: 12px; color: var(--primary-color); cursor: pointer; padding: 6px 2px 0; user-select: none; }
    select.md { font: inherit; font-size: 14px; font-weight: 600; color: var(--primary-text-color); background: var(--hc-surface, rgba(127,127,127,.15)); border: 0; border-radius: 9px; padding: 6px 10px; max-width: 60%; }
    select.md option { color: var(--primary-text-color); background: var(--card-background-color, #1c1c1e); }
    .tag { font-size: 11px; font-weight: 600; padding: 1px 6px; border-radius: 6px; background: rgba(255,159,10,.2); color: #ff9f0a; margin-left: 6px; }
    .pw { text-align: right; margin-left: auto; }
    .pv { font-size: 24px; font-weight: 700; font-variant-numeric: tabular-nums; line-height: 1.1; }
    .pv span { font-size: 14px; font-weight: 600; margin-left: 2px; color: var(--secondary-text-color); }
    .pbar { flex-basis: 100%; height: 8px; border-radius: 4px; background: rgba(127,127,127,.22); overflow: hidden; margin-top: 4px; }
    .pbar i { display: block; height: 100%; border-radius: 4px; transition: width .4s; }
    .msg { font-size: 13px; color: var(--secondary-text-color); padding: 10px 2px 2px; line-height: 1.4; }
  `;

  class Base extends HTMLElement {
    setConfig(c) { this._cfg = Object.assign({}, c || {}); this._sig = ''; if (this._hass) this._render(); }
    set hass(h) { this._hass = h; if (this._busy) return; this._render(); }
    getCardSize() { return 5; }
    getGridOptions() { return { columns: 12, min_columns: 6 }; }
    static getStubConfig() { return {}; }
    _s(id) { return this._hass && this._hass.states[id]; }
    _v(id) { const s = this._s(id); const v = s ? parseFloat(s.state) : NaN; return isNaN(v) ? null : v; }
    _call(domain, service, data) { return this._hass.callService(domain, service, data); }
    _num(id, v) { return this._call('number', 'set_value', { entity_id: id, value: v }); }
    _sw(id, on) { return this._call('switch', on ? 'turn_on' : 'turn_off', { entity_id: id }); }
    _shell(title, icon, pill, body) {
      // ha-card sa vytvorí len raz – témy a card-mod štýlujú práve tento prvok; pri jeho výmene by sa štýl stratil
      if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
      if (!this._card) {
        this.shadowRoot.innerHTML = `<style>${CSS}</style><ha-card><div id="c"></div></ha-card>`;
        this._card = this.shadowRoot.querySelector('ha-card');
      }
      const dark = !!(this._hass.themes && this._hass.themes.darkMode);
      this._card.style.colorScheme = dark ? 'dark' : 'light';
      this.shadowRoot.getElementById('c').innerHTML = `<div class="hl"><ha-icon icon="${icon}"></ha-icon>${esc(this._cfg.title || title)}${pill || ''}</div>${body}`;
      this._wire();
    }
    _slider(id, label, color, unit, fmtv) {
      const s = this._s(id); if (!s) return '';
      const a = s.attributes, v = parseFloat(s.state), mn = a.min ?? 0, mx = a.max ?? 100, st = a.step ?? 1;
      const p = ((v - mn) / (mx - mn)) * 100;
      return `<div class="sl"><div class="row"><span class="l" data-mi="${id}">${label}</span><b data-out="${id}">${fmtv ? fmtv(v) : fmt(v, 0) + ' ' + unit}</b></div>
        <input type="range" data-num="${id}" min="${mn}" max="${mx}" step="${st}" value="${v}" style="--c:${color};--p:${p}%"></div>`;
    }
    _stepper(id, label, hint, step, show) {
      const v = this._v(id); if (v == null) return '';
      return `<div class="row"><span class="l" data-mi="${id}">${label}${hint ? `<small>${hint}</small>` : ''}</span><span class="st"><button data-step="${id}" data-d="${-step}">−</button><b>${show(v)}</b><button data-step="${id}" data-d="${step}">+</button></span></div>`;
    }
    _toggle(id, label, hint) {
      const s = this._s(id); if (!s) return '';
      return `<div class="row"><span class="l" data-mi="${id}">${label}${hint ? `<small>${hint}</small>` : ''}</span><span class="tgl ${s.state === 'on' ? 'on' : ''}" data-sw="${id}"></span></div>`;
    }
    _wire() {
      const r = this.shadowRoot;
      r.querySelectorAll('input[data-num]').forEach((el) => {
        const id = el.dataset.num, out = r.querySelector(`[data-out="${id}"]`), unit = (this._s(id).attributes.unit_of_measurement || '');
        el.addEventListener('pointerdown', () => { this._busy = true; });
        el.addEventListener('input', () => {
          const p = ((el.value - el.min) / (el.max - el.min)) * 100; el.style.setProperty('--p', p + '%');
          if (out) out.textContent = (this._fmtOut && this._fmtOut[id]) ? this._fmtOut[id](parseFloat(el.value)) : fmt(el.value, 0) + ' ' + unit;
        });
        el.addEventListener('change', () => { this._busy = false; this._num(id, parseFloat(el.value)); });
        el.addEventListener('pointerup', () => setTimeout(() => { this._busy = false; }, 300));
      });
      r.querySelectorAll('[data-step]').forEach((el) => el.addEventListener('click', () => {
        const id = el.dataset.step, s = this._s(id), v = parseFloat(s.state) + parseFloat(el.dataset.d);
        this._num(id, Math.min(s.attributes.max ?? 1e9, Math.max(s.attributes.min ?? -1e9, Math.round(v * 1000) / 1000)));
      }));
      r.querySelectorAll('[data-sw]').forEach((el) => el.addEventListener('click', () => this._sw(el.dataset.sw, !el.classList.contains('on'))));
      r.querySelectorAll('[data-mi]').forEach((el) => el.addEventListener('click', (e) => {
        if (!el.dataset.mi) return;
        e.stopPropagation();
        this.dispatchEvent(new CustomEvent('hass-more-info', { detail: { entityId: el.dataset.mi }, bubbles: true, composed: true }));
      }));
      r.querySelectorAll('[data-set]').forEach((el) => el.addEventListener('click', () => { this._set = !this._set; this._sig = ''; this._render(); }));
      r.querySelectorAll('[data-more]').forEach((el) => el.addEventListener('click', () => { this._more = !this._more; this._sig = ''; this._render(); }));
      if (this._wireExtra) this._wireExtra(r);
    }
    _changed(ids) {
      const sig = ids.map((id) => { const s = this._s(id); return s ? s.last_updated + s.state : '-'; }).join('|') + '|' + this._more + '|' + this._set + '|' + !!(this._hass.themes && this._hass.themes.darkMode);
      if (sig === this._sig) return false; this._sig = sig; return true;
    }
  }

  // ------------------------------------------------------------------ batéria
  class IgyBatteryActionCard extends Base {
    static getConfigElement() { return document.createElement('igy-battery-action-card-editor'); }
    // výkon batérie: z nastavenia karty, inak prvý senzor výkonu batérie (SmartShunt, Deye…)
    _powerId() {
      if (this._cfg.power_entity) return this._cfg.power_entity;
      const st = this._hass.states, ids = Object.keys(st).filter((id) => /^sensor\./.test(id) && /batt/.test(id) && /power/.test(id) && ['W', 'kW'].includes(st[id].attributes.unit_of_measurement));
      return ids.find((id) => /smartshunt/.test(id)) || ids[0];
    }
    _render() {
      if (!this._hass || !this._cfg) return;
      const pid = this._powerId();
      if (!this._changed([E.mode, E.why, E.plan, E.minSoc, E.maxSoc, E.marza, E.wear, E.minPrice, E.vt, E.opt, E.cap, E.chargeKw, E.pvCorr, E.batMode, E.batDur, E.batCtl, E.balance, pid].filter(Boolean))) return;
      const m = this._s(E.mode);
      if (!m) { this._shell('AI nastavenia', 'mdi:home-battery', '', '<div class="msg">Nenašiel som AI Energy. Nainštaluj a nastav integráciu AI Energy.</div>'); return; }
      const ap = m.attributes.aplikovany_rezim || m.state, man = !!m.attributes.rucne;
      const [mt, mc, me] = MODE[ap] || [ap, '#8e8e93', ''];
      const pill = `<span class="pill" data-mi="${E.mode}" style="background:${mc}26;color:${mc}">${me} ${esc(mt)}${man ? ' · ručne' : ''}</span>`;
      const pl = this._s(E.plan), pa = pl ? pl.attributes : {}, soc = pa.soc, sl = pa.sloty || [];
      let next = '';
      if (sl.length) {
        const k = sl.findIndex((x) => x[2] !== sl[0][2]);
        if (k > 0) { const d = new Date(sl[k][0] * 1000); next = `ďalej ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')} ${ACT[sl[k][2]] || ''}`; }
      }
      const minS = this._v(E.minSoc);
      // výkon batérie: + nabíja (zelená), − vybíja (červená); stupnica 0 – max_kw
      let pw = '';
      const ps = pid && this._s(pid);
      if (ps && !isNaN(parseFloat(ps.state))) {
        let w = parseFloat(ps.state) * (ps.attributes.unit_of_measurement === 'kW' ? 1000 : 1);
        if (this._cfg.invert) w = -w;
        const maxW = (+this._cfg.max_kw || 10) * 1000, idle = Math.abs(w) < 30;
        const col = idle ? 'var(--secondary-text-color)' : w > 0 ? '#30d158' : '#ff453a';
        const txt = Math.abs(w) >= 1000 ? fmt(w / 1000, 2) : fmt(w, 0), unit = Math.abs(w) >= 1000 ? 'kW' : 'W';
        const pct = Math.min(100, Math.abs(w) / maxW * 100);
 pw = `<div class="pw" data-mi="${pid}"><div class="pv" style="color:${col}">${w > 0 && !idle ? '+' : ''}${txt.replace('-', '−')}<span>${unit}</span></div><div class="small">${idle ? 'stojí' : w > 0 ? 'nabíja' : 'vybíja'}</div></div>`;
        pw = [pw, `<div class="pbar"><i style="width:${pct}%;background:${col}"></i></div>`];
      }
      const box = `<div class="box" style="flex-wrap:wrap"><div data-mi="${pa.soc_entity || ''}"><div class="big">${soc != null ? fmt(soc, 0) + ' %' : '–'}</div><div class="small">batéria${minS != null ? ' · min ' + fmt(minS, 0) + ' %' : ''}</div></div>
        <div style="flex:1;min-width:0" data-mi="${E.why}"><div class="why">${esc((this._s(E.why) || {}).state || '')}</div>${next ? `<div class="small">${esc(next)}</div>` : ''}</div>${pw ? pw[0] + pw[1] : ''}</div>`;
      const kwh = (v) => fmt(v / 1000, 3) + ' €/kWh';
      let body = box + `<div class="more" data-set style="padding-top:12px">${this._set ? '▾' : '▸'} Nastavenia</div>`;
      if (this._set) {
        const bm = this._s(E.batMode);
        if (bm) {
          const opts = [['auto', 'Auto (AI)']].concat(Object.keys(MODE).map((k) => [k, MODE[k][0]]));
          let until = '';
          if (bm.state !== 'auto') {
            const u = bm.attributes.rucne_do; const d = u ? new Date(u) : null;
            until = d ? `do ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` : 'natrvalo';
          }
          body += `<div class="sub">Menič${bm.state !== 'auto' ? `<span>ručne ${esc(until)}</span>` : ''}</div>`
            + `<div class="row"><span class="l" data-mi="${E.batMode}">Režim</span><select class="md" data-batmode>${opts.map(([k, t]) => `<option value="${k}" ${k === bm.state ? 'selected' : ''}>${t}</option>`).join('')}</select></div>`;
          const dur = (this._s(E.batDur) || {}).state;
          body += `<div class="row"><span class="l" data-mi="${E.batDur}">Ručný režim na<small>po uplynutí sa vráti na Auto</small></span></div><div class="chips" style="margin-top:-4px">${DUR.map(([k, t]) => `<span class="chip ${k === dur ? 'on' : ''}" data-dur="${k}">${t}</span>`).join('')}</div>`;
        }
        body += `<div class="sub">Batéria</div>`
          + this._toggle(E.opt, 'Optimalizátor plánu', 'plán s najvyšším ziskom namiesto pravidiel – sám rozhodne, kedy nabiť, predať či šetriť')
          + this._slider(E.minSoc, 'Min SOC na konci dňa', '#64d2ff', '%')
          + `<div class="small" style="margin:-2px 2px 6px">predaj skončí tak, aby po spotrebe domu do ďalšej NT ostala batéria na tejto hodnote</div>`
          + this._slider(E.maxSoc, 'Max SOC nabíjania zo siete', '#ff453a', '%')
          + this._stepper(E.marza, 'Požadovaná marža', this._prahHint(pa), 5, kwh)
          + this._stepper(E.wear, 'Opotrebenie batérie', 'na každú kWh vybitú z batérie', 5, kwh)
          + this._toggle(E.vt, 'Nabíjanie aj vo VT', 'keď NT nestihne nabiť a predaj pokryje VT nákup aj maržu')
          + this._toggle(E.cap, 'Predaj len do výšky výroby FVE', 'za deň predá najviac toľko, koľko vyrobí slnko (plánuje optimalizátor)')
          + this._toggle(E.balance, 'Balancovanie batérie', 'v NT nabije na 100 % a drží nabíjanie do konca NT (ak sa nepredáva)')
          + `<div class="sub">Pokročilé</div>`
          + this._stepper(E.chargeKw, 'Nabíjací výkon zo siete', '', 0.5, (v) => fmt(v, 1) + ' kW')
          + this._slider(E.pvCorr, 'Korekcia predpovede FVE', '#ffc53d', '%');
      }
      this._shell('AI nastavenia', 'mdi:home-battery', pill, body);
    }
  }

  class IgyBatteryActionCardEditor extends HTMLElement {
    setConfig(c) { this._cfg = Object.assign({}, c); if (this._f) this._f.data = this._cfg; }
    set hass(h) {
      if (!this._f) {
        const f = this._f = document.createElement('ha-form');
        f.schema = [
          { name: 'title', selector: { text: {} } },
          { name: 'power_entity', selector: { entity: { domain: 'sensor', device_class: 'power' } } },
          { name: 'invert', selector: { boolean: {} } },
          { name: 'max_kw', selector: { number: { min: 1, max: 50, step: 0.5, mode: 'box', unit_of_measurement: 'kW' } } }
        ];
        const L = { title: 'Nadpis', power_entity: 'Výkon batérie', invert: 'Otočiť znamienko', max_kw: 'Stupnica do' };
        const H = { power_entity: 'Kladný = nabíja, záporný = vybíja. Prázdne = nájde sa sám (napr. SmartShunt).', invert: 'Zapni, ak senzor ukazuje vybíjanie kladne.', max_kw: 'Predvolene 10 kW.' };
        f.computeLabel = (x) => L[x.name] || x.name; f.computeHelper = (x) => H[x.name];
        f.addEventListener('value-changed', (e) => {
          e.stopPropagation();
          const v = e.detail.value, c = { type: (this._cfg && this._cfg.type) || 'custom:igy-battery-action-card' };
          Object.keys(v).forEach((k) => { if (k !== 'type' && v[k] !== '' && v[k] != null && v[k] !== false) c[k] = v[k]; });
          this._cfg = c; f.data = c;
          this.dispatchEvent(new CustomEvent('config-changed', { detail: { config: c }, bubbles: true, composed: true }));
        });
        this.appendChild(f);
      }
      this._f.hass = h; this._f.data = this._cfg || {};
    }
  }

  // marža → min. predajná cena (NT, pri zapnutom VT aj VT) + či práve niečo mení
  IgyBatteryActionCard.prototype._prahHint = function (pa) {
    const mp = this._s(E.minPrice), now = Date.now() / 1000;
    const prah = mp ? parseFloat(mp.state) : NaN, a = mp ? mp.attributes : {};
    if (isNaN(prah)) return 'zisk na 1 kWh nad nákup, straty a opotrebenie';
    const k = (v) => fmt(v / 1000, 3);
    let t = `min. predajná cena ${k(prah)} €/kWh` + (a.nabijanie_vt && a.vt ? ` · z VT ${k(a.vt)} €/kWh` : '');
    const w = (pa.okna || []).find((x) => x.od <= now && now < x.do);
    if (!w) return t;
    if (!w.hranica) return t + ' – v tomto okne nie je nič nad ňou';
    if (w.hranica > prah + 0.5) return t + ` – teraz nič nemení, predáva sa od ${k(w.hranica)} €/kWh`;
    return t + ' – teraz obmedzuje predaj';
  };

  IgyBatteryActionCard.prototype._wireExtra = function (r) {
    const sel = r.querySelector('[data-batmode]');
    if (sel) {
      sel.addEventListener('focus', () => { this._busy = true; });
      sel.addEventListener('blur', () => { this._busy = false; });
      sel.addEventListener('change', () => { this._busy = false; this._call('select', 'select_option', { entity_id: E.batMode, option: sel.value }); });
    }
    r.querySelectorAll('[data-dur]').forEach((el) => el.addEventListener('click', async () => {
      await this._call('select', 'select_option', { entity_id: E.batDur, option: el.dataset.dur });
      const bm = this._s(E.batMode);
      if (bm && bm.state !== 'auto') this._call('select', 'select_option', { entity_id: E.batMode, option: bm.state }); // prepočíta koniec
    }));
  };

  // ------------------------------------------------------------------ auto
  class IgyEvActionCard extends Base {
    _render() {
      if (!this._hass || !this._cfg) return;
      if (!this._changed([E.evMode, E.evTime, E.evReady, E.evTarget, E.evA, E.evWhy, E.evCtl, E.evNt, E.evPv, E.evSpot, E.evSpotP])) return;
      const sel = this._s(E.evMode), why = this._s(E.evWhy);
      if (!sel || !why) { this._shell('Auto', 'mdi:car-electric', '', '<div class="msg">Nabíjanie auta nie je nastavené. V AI Energy → Konfigurovať zapni „Mám nabíjačku auta“.</div>'); return; }
      const a = why.attributes, mode = sel.state, ctl = (this._s(E.evCtl) || {}).state === 'on';
      const ph = a.fazy || 3, kw = (amp) => fmt(amp * 230 * ph / 1000, 1);
      const pill = a.nabija ? '<span class="pill" data-mi="sensor.ai_energy_auto_dovod" style="background:#30d15826;color:#30d158">⚡ nabíja</span>'
        : a.pripojene === false ? '<span class="pill" data-mi="sensor.ai_energy_auto_dovod" style="background:rgba(127,127,127,.18);color:var(--secondary-text-color)">odpojené</span>'
        : '<span class="pill" data-mi="sensor.ai_energy_auto_dovod" style="background:#0a84ff26;color:#4da3ff">🔌 pripojené</span>';
      this._fmtOut = { [E.evA]: (v) => `${fmt(v, 0)} A · ${kw(v)} kW` };
      let body = `<div class="seg">${EVM.map(([k, t]) => `<b data-mode="${k}" class="${k === mode ? 'on' : ''}">${t}</b>`).join('')}</div>`;
      if (mode === 'time') {
        const t = (this._s(E.evTime) || {}).state || '';
        body += `<div class="row"><span class="l" data-mi="${E.evTime}">Začať o</span><input type="time" data-time value="${esc(t.slice(0, 5))}"></div>`;
      }
      if (mode === 'now' || mode === 'time') body += this._slider(E.evA, 'Prúd', '#0a84ff', 'A', this._fmtOut[E.evA]);
      if (mode === 'ai') {
        const on = (id) => (this._s(id) || {}).state === 'on';
        body += `<div class="chips">${[[E.evNt, 'Nízka tarifa'], [E.evPv, 'Prebytky FVE'], [E.evSpot, 'Lacný spot']].map(([id, t]) => `<span class="chip ${on(id) ? 'on' : ''}" data-chip="${id}">${on(id) ? '✓ ' : ''}${t}</span>`).join('')}</div>`;
        if (a.soc_auta != null) {
          // plán nabíjania podľa SOC auta
          body += this._slider(E.evTarget, `Cieľ <small style="opacity:.7">(teraz ${fmt(a.soc_auta, 0)} %)</small>`, '#30d158', '%');
          if (!on(E.evNt)) {
            const rt = (this._s(E.evReady) || {}).state || '';
            body += `<div class="row"><span class="l" data-mi="${E.evReady}">Nabité do<small>AI vyberie najvýhodnejšie úseky (aj VT)</small></span><input type="time" data-ready value="${esc(rt.slice(0, 5))}"></div>`;
          }
          const pl = a.plan;
          if (pl && pl.sloty && pl.sloty.length) {
            const hm = (t) => { const d = new Date(t * 1000); return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); };
            const bl = []; pl.sloty.forEach(([t]) => { const l = bl[bl.length - 1]; if (l && l[1] === t) l[1] = t + 900; else bl.push([t, t + 900]); });
            body += `<div class="small" style="margin:2px 2px 6px">Plán: ${bl.map(([x, y]) => hm(x) + '–' + hm(y)).join(', ')} · ${fmt(pl.plan_kwh, 0)} kWh${pl.chyba_kwh > 0.5 ? ` · <span style="color:#ff9f0a">nestihne ${fmt(pl.chyba_kwh, 1)} kWh</span>` : ''}</div>`;
          }
        }
        if (on(E.evSpot)) body += this._stepper(E.evSpotP, 'Lacný spot do', 'nabíja, keď je spot pod touto cenou', 5, (v) => fmt(v / 1000, 3) + ' €/kWh');
      }
      const txt = (why.state || '').replace(/^Len odporúčanie \(Riadenie vypnuté\) – /, '');
      body += `<div class="why ${ctl ? '' : 'warn'}" data-mi="${E.evWhy}" style="padding:8px 2px 2px">${ctl ? '' : '⚠️ Len odporúčanie – '}${esc(txt)}</div>`;
      body += this._toggle(E.evCtl, '<b>Riadiť nabíjačku</b>', 'vypnuté = len odporúča, nič neprepína');
      this._shell('Auto', 'mdi:car-electric', pill, body);
    }
    _wireExtra(r) {
      r.querySelectorAll('[data-mode]').forEach((el) => el.addEventListener('click', () => this._call('select', 'select_option', { entity_id: E.evMode, option: el.dataset.mode })));
      r.querySelectorAll('[data-chip]').forEach((el) => el.addEventListener('click', () => this._sw(el.dataset.chip, !el.classList.contains('on'))));
      const rd = r.querySelector('[data-ready]');
      if (rd) {
        rd.addEventListener('focus', () => { this._busy = true; });
        rd.addEventListener('blur', () => { this._busy = false; });
        rd.addEventListener('change', () => { if (rd.value) this._call('time', 'set_value', { entity_id: E.evReady, time: rd.value + ':00' }); });
      }
      const t = r.querySelector('[data-time]');
      if (t) {
        t.addEventListener('focus', () => { this._busy = true; });
        t.addEventListener('blur', () => { this._busy = false; });
        t.addEventListener('change', () => { if (t.value) this._call('time', 'set_value', { entity_id: E.evTime, time: t.value + ':00' }); });
      }
    }
  }

  // registrácia až keď je HA frontend pripravený (rovnako ako Igy Price Action Card)
  const register = () => {
    const reg = window.customElements;
    if (!reg.get('igy-battery-action-card-editor')) reg.define('igy-battery-action-card-editor', IgyBatteryActionCardEditor);
    if (!reg.get('igy-battery-action-card')) reg.define('igy-battery-action-card', IgyBatteryActionCard);
    if (!reg.get('igy-ev-action-card')) reg.define('igy-ev-action-card', IgyEvActionCard);
  };
  if (window.__haScopedRegistryReady || customElements.get('home-assistant') || !document.querySelector('home-assistant')) {
    register();
  } else {
    let done = false;
    const once = () => { if (!done) { done = true; register(); } };
    customElements.whenDefined('home-assistant').then(() => setTimeout(once, 0));
    setTimeout(once, 10000);
  }
  window.customCards = window.customCards || [];
  [['igy-battery-action-card', 'Igy Battery Action Card', 'AI nastavenia: SOC, výkon batérie, čo sa deje a prečo; nastavenia AI Energy (AI Energy).'],
   ['igy-ev-action-card', 'Igy EV Action Card', 'Nabíjanie auta: režim, čas, prúd, zdroje pre AI a riadenie (AI Energy).']].forEach(([type, name, description]) => {
    if (!window.customCards.some((c) => c.type === type)) window.customCards.push({ type, name, description, preview: true, documentationURL: 'https://github.com/Igypop78/ai-energy' });
  });
  console.info('%c IGY-ACTION-CARDS %c ' + VERSION + ' ', 'background:#30d158;color:#000;border-radius:3px 0 0 3px', 'background:#333;color:#fff;border-radius:0 3px 3px 0');
})();
