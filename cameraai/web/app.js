// CameraAI: visor web. Sin dependencias; todo el texto dinámico se inserta con textContent (anti-XSS).
const $app = document.getElementById('app');

// ---------------------------------------------------------------- utilidades
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') el.className = v;
    else if (k === 'style') el.style.cssText = v;      // la CSP bloquea style="" como atributo; por CSSOM sí se permite
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v === true) el.setAttribute(k, '');
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null) el.append(kid.nodeType ? kid : document.createTextNode(kid));
  return el;
}

async function api(path, { method = 'GET', body, raw } = {}) {
  const opts = { method, headers: { 'X-CameraAI': '1' }, credentials: 'same-origin' };
  if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  let r;
  try { r = await fetch(path, opts); } catch (_) { throw new Error('No se pudo conectar con el servidor de CameraAI. ¿Sigue en ejecución?'); }
  if (r.status === 401 && path !== '/api/login') { state.user = null; boot(); throw new Error('Sesión requerida'); }
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (_) { /* sin cuerpo */ }
    throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
  }
  return raw ? r : r.json();
}

const state = { user: null, setup: false, cameras: [], layout: localStorage.getItem('layout') || '1x1', slots: [], cells: [] };
const LAYOUTS = { '1x1': [1, 1], '2x2': [2, 2], '3x2': [3, 2], '3x3': [3, 3] };
const ZONE_COLOR = { count: '#38bdf8', ignore: '#f87171' };
const ZONE_PALETTE = ['#38bdf8', '#34d399', '#fbbf24', '#a78bfa', '#f472b6', '#fb923c', '#2dd4bf', '#f87171'];
const ZONE_COLOR_NAMES = ['Celeste', 'Verde', 'Ámbar', 'Violeta', 'Rosa', 'Naranja', 'Turquesa', 'Rojo'];
const zcol = z => z.color || ZONE_COLOR[z.kind];
const ZONE_TXT = { count: 'Contar', ignore: 'Ignorar' };
const HEAT_PERIODS = [[15, '15 min'], [60, '1 hora'], [960, '16 horas']];       // el equipo conserva como máximo 16 h
const HZ_PERIODS = [[60, '1 hora'], [240, '4 horas'], [960, '16 horas']];
const CONSENT_TXT = 'Estimación APROXIMADA de edad y sexo (no identifica a nadie y no guarda imágenes).\n\nPuede estar regulada según el país. ¿El establecimiento cuenta con aviso visible y base legal/consentimiento para usarla?';
function fmtInterval(s) {
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60), r = s % 60;
  return r ? `${m} min ${r} s` : `${m} min`;
}
// Opción activable (casilla + etiqueta en una sola pastilla; verde-claro cuando está activa).
function tg(cb, label, help) {
  return h('label', { class: 'tg' + (cb.checked ? ' on' : '') + (cb.disabled ? ' dis' : ''), title: help },
    cb, h('span', { class: 'box' }, cb.checked ? icon('check', 11) : null), h('span', {}, label));
}
const GENDER_TXT = { F: 'Mujer', M: 'Hombre', '?': 'Indeterminado' };
const STATE_TXT = {
  onvif_rtsp: 'ONVIF y RTSP disponibles (faltan usuario y clave)', onvif: 'ONVIF disponible (RTSP no detectado)',
  rtsp: 'RTSP abierto (sin ONVIF)', isapi: 'Interfaz Hikvision detectada', unknown: 'Posible cámara',
};

// ---------------------------------------------------------------- iconos (SVG estáticos, trazo 1.6)
const ICONS = {
  more: '<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>',
  play: '<path d="M7 5l12 7-12 7z"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
  volume: '<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M16.5 8.5a5 5 0 010 7"/>',
  mute: '<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M17 9l4 6M21 9l-4 6"/>',
  ai: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  capture: '<path d="M4 8h3l1.5-2h7L17 8h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
  expand: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  collapse: '<path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  swap: '<path d="M4 8h14l-3-3M20 16H6l3 3"/>',
  search: '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  minus: '<path d="M5 12h14"/>',
  refresh: '<path d="M20 11a8 8 0 10-2.3 5.7"/><path d="M20 5v6h-6"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 12h10l1-12M9 7V4h6v3"/>',
  up: '<path d="M6 15l6-6 6 6"/>', down: '<path d="M6 9l6 6 6-6"/>',
  left: '<path d="M15 6l-6 6 6 6"/>', right: '<path d="M9 6l6 6-6 6"/>',
  camera: '<rect x="3" y="7" width="13" height="10" rx="2"/><path d="M16 11l5-3v8l-5-3z"/>',
  download: '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
  zone: '<path d="M5 6l9-2 5 6-3 9-10-1z"/><circle cx="5" cy="6" r="1" fill="currentColor"/><circle cx="14" cy="4" r="1" fill="currentColor"/><circle cx="19" cy="10" r="1" fill="currentColor"/><circle cx="16" cy="19" r="1" fill="currentColor"/><circle cx="6" cy="18" r="1" fill="currentColor"/>',
  heat: '<path d="M12 3c1 3 5 5 5 10a5 5 0 01-10 0c0-2 1-3 2-4 0 2 1 3 2 3 0-3-1-6 1-9z"/>',
  undo: '<path d="M9 7L4 12l5 5"/><path d="M4 12h10a6 6 0 010 7h-3"/>',
  check: '<path d="M5 12l5 5 9-10"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6"/><circle cx="12" cy="7.6" r=".6" fill="currentColor"/>',
};
function icon(name, size = 16) {
  const w = document.createElement('span');
  w.className = 'ico';
  w.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name]}</svg>`;
  return w;
}
const withIcon = (name, text, size) => [icon(name, size), h('span', { class: 'lbl' }, text)];
function setLabel(btn, name, text) { btn.replaceChildren(...withIcon(name, text)); }
const tip = (el, text) => { el.setAttribute('data-tip', text); return el; };

// ---------------------------------------------------------------- WebRTC
function waitIce(pc, ms) {
  return new Promise(res => {
    if (pc.iceGatheringState === 'complete') return res();
    const t = setTimeout(res, ms);
    pc.addEventListener('icegatheringstatechange', () => {
      if (pc.iceGatheringState === 'complete') { clearTimeout(t); res(); }
    });
  });
}

async function startWebRTC(camId, quality, video) {
  const pc = new RTCPeerConnection({ iceServers: [] });
  pc.addTransceiver('video', { direction: 'recvonly' });
  pc.addTransceiver('audio', { direction: 'recvonly' });
  const stream = new MediaStream();
  video.srcObject = stream;
  pc.ontrack = e => stream.addTrack(e.track);
  await pc.setLocalDescription(await pc.createOffer());
  await waitIce(pc, 2000);
  const ans = await api(`/api/cameras/${camId}/webrtc?quality=${quality}`, { method: 'POST', body: { sdp: pc.localDescription.sdp } });
  await pc.setRemoteDescription({ type: 'answer', sdp: ans.sdp });
  return pc;
}

// ---------------------------------------------------------------- celda de video
class Cell {
  constructor(index) {
    this.index = index; this.cam = null; this.pc = null; this.timer = null; this.aiTimer = null;
    this.zones = []; this.heatOn = false; this.heatMin = 60; this.heat = null; this.editing = null; this.lastBoxes = []; this.lastDemo = null;
    this.quality = 'sub'; this.retry = 0; this.playing = false; this.ptz = false;
    this.el = h('div', { class: 'cell empty' });
    this.showEmpty();
  }

  showEmpty() {
    this.el.className = 'cell empty';
    this.el.replaceChildren(h('button', { class: 'pick', onclick: () => pickerView(this.index) }, icon('camera', 22), h('span', {}, 'Seleccionar cámara')));
  }

  setCamera(cam) {
    this.exitExpand();
    this.stop();
    clearInterval(this.heatTimer); this.heatOn = false; this.heat = null; this.editing = null; this.hz = null; this.kw = null; clearInterval(this.hzTimer);
    if (this.ro) { this.ro.disconnect(); this.ro = null; }
    this.cam = cam;
    if (!cam) { this.showEmpty(); return; }
    this.quality = (LAYOUTS[state.layout][0] * LAYOUTS[state.layout][1] === 1 && cam.sub_path !== cam.main_path) ? 'main' : 'sub';
    this.build();
    this.play();
    api(`/api/cameras/${cam.id}/ptz`).then(p => { this.ptz = p.supported; this.ptzBox.hidden = !p.supported; }).catch(() => {});
  }

  build() {
    const cam = this.cam;
    this.video = h('video', { autoplay: true, playsinline: true, muted: true });
    this.video.muted = true;
    this.canvas = h('canvas');
    this.zcanvas = h('canvas', { class: 'zcanvas' });
    this.zcanvas.addEventListener('pointerdown', e => this.zoneClick(e));
    this.zcanvas.addEventListener('pointermove', e => this.zoneDrag(e));
    this.zcanvas.addEventListener('contextmenu', e => this.nodeDelete(e));
    this.zcanvas.addEventListener('dblclick', e => this.nodeAdd(e));
    this.zcanvas.addEventListener('pointerup', () => { this.drag = null; });
    this.zcanvas.addEventListener('pointercancel', () => { this.drag = null; });
    this.editor = h('div', { class: 'zone-editor', hidden: true });
    this.count = h('button', { class: 'count off', title: 'Activar o desactivar el conteo de personas con IA', onclick: (e) => { e.stopPropagation(); this.toggleAi(); } }, 'IA apagada');
    this.status = h('div', { class: 'status' });
    this.msg = h('div', { class: 'overlay-msg' }, 'Conectando…');
    this.ptzBox = h('div', { class: 'ptz', hidden: true },
      ...[[0, 1, 0, 'up', 'Arriba'], [-1, 0, 0, 'left', 'Izquierda'], [1, 0, 0, 'right', 'Derecha'], [0, -1, 0, 'down', 'Abajo'], [0, 0, 1, 'plus', 'Acercar'], [0, 0, -1, 'minus', 'Alejar']]
        .map(([pan, tilt, zoom, ic, label]) => {
          const b = h('button', { title: label, 'aria-label': label }, icon(ic, 16));
          const go = () => api(`/api/cameras/${cam.id}/ptz/move`, { method: 'POST', body: { pan: pan * 0.5, tilt: tilt * 0.5, zoom: zoom * 0.5 } }).catch(() => {});
          const stop = () => api(`/api/cameras/${cam.id}/ptz/stop`, { method: 'POST' }).catch(() => {});
          b.addEventListener('pointerdown', go); b.addEventListener('pointerup', stop); b.addEventListener('pointerleave', stop);
          return b;
        }));
    this.btnPlay = tip(h('button', { onclick: () => (this.playing ? this.stop(true) : this.play()) }),
      'Detiene o reanuda la transmisión de video en esta pantalla. No cambia nada en la cámara.');
    setLabel(this.btnPlay, 'stop', 'Detener');
    this.btnMute = h('button', { onclick: () => { this.video.muted = !this.video.muted; this.updateAudioUi(); } });
    this.vol = h('input', { type: 'range', min: 0, max: 1, step: 0.05, value: 0.8, 'aria-label': 'Volumen', oninput: () => { this.video.volume = +this.vol.value; this.video.muted = false; this.updateAudioUi(); } });
    this.sel = h('select', { 'aria-label': 'Calidad', onchange: () => { this.quality = this.sel.value; this.play(); } },
      h('option', { value: 'main' }, 'Calidad: principal'), h('option', { value: 'sub' }, 'Calidad: secundaria'));
    this.sel.value = this.quality;
    this.btnAi = tip(h('button', { onclick: () => this.toggleAi() }),
      'Activa o apaga el agente de IA: cuenta personas y dibuja un recuadro verde en cada una. No guarda imágenes.');
    setLabel(this.btnAi, 'ai', 'IA: conteo');
    this.btnZones = tip(h('button', { onclick: () => { this.toggleMenu(false); this.startEdit(); } }, ...withIcon('zone', 'Configuración de zonas')),
      'Dibuje secciones sobre la imagen y elija qué medir en cada una: personas, sexo, edad y cada cuánto guardar el historial. También sirve para excluir áreas del conteo.');
    this.btnSnap = tip(h('button', { onclick: () => this.snapshot() }),
      'Descarga una foto de este instante (JPG) a su equipo. No se guarda en el servidor.');
    setLabel(this.btnSnap, 'capture', 'Captura');
    this.btnFs = tip(h('button', { onclick: () => this.fullscreen() }), 'Muestra esta cámara a pantalla completa en calidad principal. Esc para salir.');
    setLabel(this.btnFs, 'expand', 'Pantalla completa');
    const btnSwap = tip(h('button', { onclick: () => { this.toggleMenu(false); pickerView(this.index); } }, ...withIcon('swap', 'Cambiar cámara')),
      'Elige otra cámara para mostrar en este espacio.');
    this.btnClose = tip(h('button', { class: 'danger', onclick: () => assign(this.index, null) }, ...withIcon('close', 'Quitar de la rejilla')),
      'Libera este espacio de la rejilla. No borra la cámara ni sus datos.');
    this.menu = h('div', { class: 'menu', hidden: true },
      this.btnPlay,
      tip(h('div', { class: 'audio' }, this.btnMute, this.vol), 'Activa o silencia el audio en vivo y ajusta el volumen. El audio nunca se graba ni se guarda.'),
      tip(h('div', { class: 'opt' }, this.sel), 'Principal: más detalle y más consumo de red. Secundaria: más ligera; es la que usa la rejilla y la IA.'),
      this.btnAi, this.btnZones, this.btnSnap, this.btnFs, btnSwap, this.btnClose);
    this.btnMenu = h('button', { class: 'menu-btn', title: 'Opciones de la cámara', 'aria-label': 'Opciones de la cámara', 'aria-expanded': 'false', onclick: (e) => { e.stopPropagation(); this.toggleMenu(); } }, icon('more', 18));
    this.btnInfo = h('button', { class: 'menu-btn info-btn', title: 'Información del agente de IA', 'aria-label': 'Información del agente de IA', 'aria-expanded': 'false', onclick: (e) => { e.stopPropagation(); this.toggleInfo(); } }, icon('info', 18));
    this.info = h('div', { class: 'menu info-panel', hidden: true });
    this.el.className = 'cell';
    this.el.replaceChildren(
      h('div', { class: 'stage', onclick: () => { this.toggleMenu(false); this.toggleInfo(false); } }, this.video, this.zcanvas, this.canvas,
        h('div', { class: 'title' }, h('span', { class: `dot ${cam.verdict}`, title: cam.verdict || '' }), h('strong', {}, cam.name), this.count),
        this.msg, this.status, this.ptzBox),
      this.editor, this.btnInfo, this.btnMenu, this.menu, this.info);
    this.updateAudioUi();
    this.refreshAi(true);
    this.loadZones();
    if (this.ro) this.ro.disconnect();
    this.ro = new ResizeObserver(() => { this.el.style.setProperty('--tipw', Math.max(120, Math.min(240, this.el.clientWidth - 190 - 40)) + 'px'); this.drawZones(); this.drawBoxes(this.lastBoxes, this.lastDemo); });
    this.ro.observe(this.el);
  }

  // ------------------------------------------------------------ zonas y mapa de calor
  async loadZones() {
    try { this.zones = await api(`/api/cameras/${this.cam.id}/zones`); } catch (_) { this.zones = []; }
    this.drawZones(); this.infoSig = null; this.renderInfo();
  }

  frameRect(c) {
    const cw = c.clientWidth, ch = c.clientHeight, vw = this.video.videoWidth || 16, vh = this.video.videoHeight || 9;
    const s = Math.min(cw / vw, ch / vh), dw = vw * s, dh = vh * s;
    return { cw, ch, dw, dh, ox: (cw - dw) / 2, oy: (ch - dh) / 2 };
  }

  async setHeat(on) {
    this.heatOn = on;
    clearInterval(this.heatTimer);
    if (on) { await this.loadHeat(); this.heatTimer = setInterval(() => this.loadHeat(), 10000); }
    else { this.heat = null; this.drawZones(); }
    this.infoSig = null; this.renderInfo();
  }

  async loadHeat() {
    try { this.heat = await api(`/api/cameras/${this.cam.id}/heatmap?minutes=${this.heatMin}`); } catch (_) { return; }
    this.drawZones(); this.infoSig = null; this.renderInfo();
  }

  async clearHeat() {
    if (!confirm('¿Borrar el mapa de calor acumulado de esta cámara? No se puede deshacer.')) return;
    try { await api(`/api/cameras/${this.cam.id}/heatmap`, { method: 'DELETE' }); await this.loadHeat(); } catch (e) { alert(e.message); }
  }

  heatColor(t) {   // t 0..1 -> [r,g,b,a]
    const stops = [[0, [30, 64, 255]], [0.35, [0, 220, 220]], [0.6, [60, 220, 80]], [0.8, [250, 220, 40]], [1, [240, 50, 40]]];
    let i = 1; while (i < stops.length - 1 && t > stops[i][0]) i++;
    const [t0, c0] = stops[i - 1], [t1, c1] = stops[i], k = Math.min(1, Math.max(0, (t - t0) / (t1 - t0)));
    return [...c0.map((v, j) => Math.round(v + (c1[j] - v) * k)), Math.round(90 + 150 * Math.sqrt(t))];
  }

  drawZones() {
    const c = this.zcanvas; if (!c || !this.video) return;
    const { cw, ch, dw, dh, ox, oy } = this.frameRect(c);
    c.width = cw; c.height = ch;
    const ctx = c.getContext('2d');
    ctx.clearRect(0, 0, cw, ch);
    if (this.heat && this.heat.max > 0) {
      const off = document.createElement('canvas'); off.width = this.heat.cols; off.height = this.heat.rows;
      const octx = off.getContext('2d'), img = octx.createImageData(this.heat.cols, this.heat.rows);
      this.heat.cells.forEach((v, i) => {
        if (v <= 0) return;
        const col = this.heatColor(Math.min(1, Math.sqrt(v / this.heat.max)));
        img.data.set(col, i * 4);
      });
      octx.putImageData(img, 0, 0);
      ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = 'high';
      ctx.filter = 'blur(12px)'; ctx.drawImage(off, ox, oy, dw, dh); ctx.filter = 'none';
    }
    const counts = (this.aiData && this.aiData.latest && this.aiData.latest.age < 5 && this.aiData.latest.zones && this.aiData.latest.zones.zones) || {};
    const det = (this.aiData && this.aiData.latest && this.aiData.latest.age < 5 && this.aiData.latest.zones && this.aiData.latest.zones.detail) || {};
    const list = this.editing ? this.editing.zones : this.zones;
    const path = (pts) => { ctx.beginPath(); pts.forEach(([x, y], i) => (i ? ctx.lineTo(ox + x * dw, oy + y * dh) : ctx.moveTo(ox + x * dw, oy + y * dh))); ctx.closePath(); };
    ctx.font = '12px -apple-system, sans-serif'; ctx.textBaseline = 'middle'; ctx.lineWidth = 1.5;
    for (const [zi, z] of list.entries()) {
      const col = zcol(z);
      ctx.lineWidth = this.editing && this.editing.sel === zi ? 3.5 : 1.5;
      path(z.points); ctx.fillStyle = col + (z.kind === 'ignore' ? '33' : '1f'); ctx.fill();
      ctx.setLineDash(z.kind === 'ignore' ? [6, 4] : []); ctx.strokeStyle = col; ctx.stroke(); ctx.setLineDash([]);
      const [tx, ty] = z.points.reduce((a, p) => [Math.min(a[0], p[0]), Math.min(a[1], p[1])], [1, 1]);
      const n = z.kind === 'count' && z.id != null && counts[z.id] != null ? ` · ${counts[z.id]}` : '';
      const g = z.kind === 'count' && z.gender && z.id != null && det[z.id] && det[z.id].gender ? ` (${det[z.id].gender.F || 0} M · ${det[z.id].gender.M || 0} H)` : '';
      const label = `${z.name}${z.kind === 'ignore' ? ' (ignorada)' : n + g}`;
      const w = ctx.measureText(label).width + 10;
      ctx.fillStyle = col; ctx.fillRect(ox + tx * dw, Math.max(0, oy + ty * dh - 1), w, 18);
      ctx.fillStyle = '#04121a'; ctx.fillText(label, ox + tx * dw + 5, Math.max(0, oy + ty * dh - 1) + 9);
    }
    const ed = this.editing;
    if (ed && ed.sel != null && ed.zones[ed.sel]) {
      ctx.fillStyle = '#fff'; ctx.strokeStyle = zcol(ed.zones[ed.sel]); ctx.lineWidth = 2;
      for (const [x, y] of ed.zones[ed.sel].points) { ctx.beginPath(); ctx.arc(ox + x * dw, oy + y * dh, 6, 0, 7); ctx.fill(); ctx.stroke(); }
    }
    if (ed && ed.draft.length) {
      const col = ed.cfg.color || ZONE_COLOR[ed.kind];
      ctx.strokeStyle = col; ctx.fillStyle = col; ctx.lineWidth = 2; ctx.setLineDash([4, 3]);
      ctx.beginPath(); ed.draft.forEach(([x, y], i) => (i ? ctx.lineTo(ox + x * dw, oy + y * dh) : ctx.moveTo(ox + x * dw, oy + y * dh))); ctx.stroke(); ctx.setLineDash([]);
      ed.draft.forEach(([x, y], i) => { ctx.beginPath(); ctx.arc(ox + x * dw, oy + y * dh, i === 0 ? 6 : 4, 0, 7); ctx.fill(); });
    }
  }

  startEdit() {
    this.editing = { zones: this.zones.map(z => ({ ...z, points: z.points.map(p => [...p]) })), draft: [], kind: 'count', name: '',
                     cfg: { gender: false, age: false, store: true, interval: 60, color: null }, sel: null, consent: false };
    this.editing.cfg.color = this.freeColor();
    this.zcanvas.classList.add('editing'); this.toggleInfo(false);
    this.renderEditor(); this.drawZones();
  }

  stopEdit() {
    this.editing = null; this.zcanvas.classList.remove('editing'); this.editor.hidden = true; this.drawZones();
  }

  normPoint(e) {
    const r = this.zcanvas.getBoundingClientRect(), f = this.frameRect(this.zcanvas);
    return { x: (e.clientX - r.left - f.ox) / f.dw, y: (e.clientY - r.top - f.oy) / f.dh, f };
  }

  hitZone(x, y) {   // zona (índice) bajo el punto; la última dibujada gana
    const ed = this.editing;
    for (let i = ed.zones.length - 1; i >= 0; i--) {
      const p = ed.zones[i].points; let inside = false;
      for (let a = 0, b = p.length - 1; a < p.length; b = a++) {
        if ((p[a][1] > y) !== (p[b][1] > y) && x < (p[b][0] - p[a][0]) * (y - p[a][1]) / (p[b][1] - p[a][1]) + p[a][0]) inside = !inside;
      }
      if (inside) return i;
    }
    return -1;
  }

  select(i) { this.editing.sel = i; this.renderEditor(); this.drawZones(); }

  zoneClick(e) {
    const ed = this.editing; if (!ed) return;
    const { x, y, f } = this.normPoint(e);
    if (ed.sel != null) {                               // zona seleccionada: arrastrar sus vértices o elegir otra
      const pts = ed.zones[ed.sel].points;
      const v = pts.findIndex(([px, py]) => Math.hypot((px - x) * f.dw, (py - y) * f.dh) < 14);
      if (v >= 0) { this.drag = { v }; try { this.zcanvas.setPointerCapture(e.pointerId); } catch (_) {} return; }
      const hit = this.hitZone(x, y);
      if (hit >= 0 && hit !== ed.sel) this.select(hit);
      return;
    }
    if (x < 0 || x > 1 || y < 0 || y > 1) return;
    if (!ed.draft.length && !e.shiftKey) {              // sin dibujo en curso: clic dentro de una zona = seleccionarla
      const hit = this.hitZone(x, y);
      if (hit >= 0) return this.select(hit);
    }
    if (ed.draft.length >= 3) {                         // clic sobre el primer punto cierra la zona
      const [fx, fy] = ed.draft[0];
      if (Math.hypot((fx - x) * f.dw, (fy - y) * f.dh) < 12) return this.finishZone();
    }
    if (ed.draft.length < 60) ed.draft.push([Math.round(x * 10000) / 10000, Math.round(y * 10000) / 10000]);
    this.renderEditor(); this.drawZones();
  }

  // clic derecho sobre un nodo: lo elimina (la zona conserva al menos 3)
  nodeDelete(e) {
    const ed = this.editing; if (!ed) return;
    e.preventDefault();
    const { x, y, f } = this.normPoint(e), near = ([px, py]) => Math.hypot((px - x) * f.dw, (py - y) * f.dh) < 14;
    if (ed.sel != null) {
      const pts = ed.zones[ed.sel].points, v = pts.findIndex(near);
      if (v < 0) return;
      if (pts.length <= 3) { alert('Una zona necesita al menos 3 puntos. Use «Quitar zona» para eliminarla.'); return; }
      pts.splice(v, 1); this.drag = null; this.drawZones();
    } else if (ed.draft.length) {
      const v = ed.draft.findIndex(near);
      if (v >= 0) { ed.draft.splice(v, 1); this.renderEditor(); this.drawZones(); }
    }
  }

  // doble clic sobre una línea de la zona seleccionada: crea un nodo allí
  nodeAdd(e) {
    const ed = this.editing; if (!ed || ed.sel == null) return;
    const { x, y, f } = this.normPoint(e), pts = ed.zones[ed.sel].points;
    if (pts.length >= 60) return;
    let best = null;
    pts.forEach(([ax, ay], i) => {
      const [bx, by] = pts[(i + 1) % pts.length];
      const px = (bx - ax) * f.dw, py = (by - ay) * f.dh, len2 = px * px + py * py;
      if (!len2) return;
      const t = Math.max(0, Math.min(1, (((x - ax) * f.dw) * px + ((y - ay) * f.dh) * py) / len2));
      const d = Math.hypot((ax + (bx - ax) * t - x) * f.dw, (ay + (by - ay) * t - y) * f.dh);
      if (d < 12 && (!best || d < best.d)) best = { d, i, p: [ax + (bx - ax) * t, ay + (by - ay) * t] };
    });
    if (!best) return;
    pts.splice(best.i + 1, 0, [Math.round(best.p[0] * 10000) / 10000, Math.round(best.p[1] * 10000) / 10000]);
    this.drag = null; this.drawZones();
  }

  zoneDrag(e) {
    const ed = this.editing; if (!ed || !this.drag || ed.sel == null) return;
    const { x, y } = this.normPoint(e), q = v => Math.round(Math.min(1, Math.max(0, v)) * 10000) / 10000;
    ed.zones[ed.sel].points[this.drag.v] = [q(x), q(y)];
    this.drawZones();
  }

  finishZone() {
    const ed = this.editing; if (!ed || ed.draft.length < 3) return;
    if (ed.zones.length >= 20) { alert('Máximo 20 zonas por cámara.'); return; }
    const name = (this.nameInput && this.nameInput.value.trim()) || `${ed.kind === 'count' ? 'Zona' : 'Ignorar'} ${ed.zones.length + 1}`;
    const count = ed.kind === 'count';
    ed.zones.push({ id: ed.reid ?? null, name: name.slice(0, 40), kind: ed.kind, points: ed.draft,
                    gender: count && ed.cfg.gender, age: count && ed.cfg.age, store: count && ed.cfg.store, interval: ed.cfg.interval, color: ed.cfg.color });
    ed.kind = 'count'; ed.reid = null; ed.draft = []; ed.name = ''; ed.cfg = { gender: false, age: false, store: true, interval: 60, color: this.freeColor() };   // cada zona nueva parte de cero (sexo/edad es opt-in)
    this.renderEditor(); this.drawZones();
  }

  async saveZones() {
    const ed = this.editing; if (!ed) return;
    try {
      this.zones = await api(`/api/cameras/${this.cam.id}/zones`, { method: 'PUT', body: { zones: ed.zones.map(z => ({
        id: z.id, name: z.name, kind: z.kind, points: z.points, gender: !!z.gender, age: !!z.age, store: !!z.store, interval: z.interval, color: z.color || null })) } });
      this.stopEdit(); this.infoSig = null; this.renderInfo();
      if (this.hz) { this.hz.zoneId = null; }
    } catch (e) { alert('No se pudieron guardar las zonas: ' + e.message); }
  }

  freeColor() {   // primer color de la paleta que no usa ninguna zona
    const used = new Set(((this.editing && this.editing.zones) || []).map(z => z.color));
    return ZONE_PALETTE.find(c => !used.has(c)) || ZONE_PALETTE[0];
  }

  colorRow(obj) {
    const cur = (obj.color || ZONE_COLOR[obj.kind || 'count']).toLowerCase();
    const set = c => { obj.color = c.toLowerCase(); this.renderEditor(); this.drawZones(); };
    const sw = ZONE_PALETTE.map((c, i) => h('button', { type: 'button', class: c === cur ? 'swatch sel' : 'swatch', style: `background:${c}`,
      title: ZONE_COLOR_NAMES[i], 'aria-label': 'Color ' + ZONE_COLOR_NAMES[i], 'aria-pressed': c === cur ? 'true' : 'false', onclick: () => set(c) },
      c === cur ? icon('check', 12) : null));
    const custom = ZONE_PALETTE.includes(cur) ? null : cur;                        // color propio fuera de la paleta
    const pick = h('input', { type: 'color', value: custom || cur, 'aria-label': 'Otro color' });
    pick.addEventListener('change', () => set(pick.value));
    const other = h('label', { class: custom ? 'swatch custom sel' : 'swatch custom', title: 'Otro color…', style: custom ? `background:${custom}` : '' }, pick,
      custom ? icon('check', 12) : icon('plus', 12));
    return h('div', { class: 'row-ed' }, h('span', { class: 'lbl-s' }, 'Color'), h('div', { class: 'swatches' }, ...sw, other));
  }

  // Bloque de funciones de una zona (obj = la zona seleccionada o los valores por defecto de la nueva).
  settingsBlock(obj, kindOf, setKind) {
    const ed = this.editing, avail = !!(this.aiData && this.aiData.demographics_available);
    const feat = (key, label, help) => {
      const cb = h('input', { type: 'checkbox' }); cb.checked = !!obj[key]; cb.disabled = !avail;
      cb.addEventListener('change', () => {
        if (cb.checked && !ed.consent) { if (!confirm(CONSENT_TXT)) { cb.checked = false; return; } ed.consent = true; }
        obj[key] = cb.checked; this.renderEditor();
      });
      return tg(cb, label, avail ? help : 'Faltan los modelos. Ejecute: python tools/fetch_models.py demografia');
    };
    const counting = kindOf() === 'count';
    const pc = h('input', { type: 'checkbox' }); pc.checked = counting;
    pc.addEventListener('change', () => {
      setKind(pc.checked ? 'count' : 'ignore');
      if (!pc.checked) { obj.gender = obj.age = obj.store = false; } else { obj.store = true; }
      this.renderEditor(); this.drawZones();
    });
    const people = tg(pc, 'Personas', 'Activada: se cuentan las personas dentro de la zona. Desactivada: la zona se excluye del conteo (la IA ignora lo que haya allí).');
    if (!counting) {
      return h('div', { class: 'zsettings' }, h('div', { class: 'row-ed' }, h('span', { class: 'lbl-s' }, 'Medir'), people), this.colorRow(obj),
        h('div', { class: 'note' }, 'Zona excluida: las personas dentro de ella no se cuentan (ni en el total, ni en el mapa de calor, ni en otras zonas).'));
    }
    const store = h('input', { type: 'checkbox' }); store.checked = !!obj.store;
    store.addEventListener('change', () => { obj.store = store.checked; this.renderEditor(); });
    const lab = h('span', { class: 'ival' }, obj.store ? `cada ${fmtInterval(obj.interval)}` : 'no se guarda');
    const rng = h('input', { type: 'range', min: 10, max: 600, step: 10, value: obj.interval, disabled: !obj.store,
      title: 'Cada cuánto se guarda un registro: desde 10 segundos hasta 10 minutos.' });
    rng.addEventListener('input', () => { obj.interval = +rng.value; lab.textContent = `cada ${fmtInterval(obj.interval)}`; });
    return h('div', { class: 'zsettings' },
      this.colorRow(obj),
      h('div', { class: 'row-ed' }, h('span', { class: 'lbl-s' }, 'Medir'),
        h('div', { class: 'tgs' }, people,
          feat('gender', 'Sexo', 'Estima el sexo aproximado de cada persona dentro de esta zona (anónimo, sin guardar imágenes).'),
          feat('age', 'Edad', 'Estima el rango de edad aproximado de cada persona dentro de esta zona (anónimo, sin guardar imágenes).'))),
      h('div', { class: 'row-ed' }, h('span', { class: 'lbl-s' }, 'Historial'),
        tg(store, 'Guardar', 'Guarda un registro con el desglose completo (promedio, mínimo y máximo de personas y, si están activados, sexo y edad).'),
        h('span', { class: 'lbl-s' }, 'Frecuencia'), rng, lab));
  }

  renderEditor() {
    const ed = this.editing; if (!ed) return;
    this.editor.hidden = false;
    const chips = ed.zones.map((z, i) => h('button', { class: ed.sel === i ? 'chip sel' : 'chip', style: `border-color:${zcol(z)}`,
      title: 'Seleccionar para cambiar su nombre, tipo y funciones', onclick: () => { ed.sel = ed.sel === i ? null : i; this.renderEditor(); this.drawZones(); } }, z.name));
    const parts = [];
    if (ed.sel != null) {
      const z = ed.zones[ed.sel];
      const nm = h('input', { maxlength: 40, value: z.name, 'aria-label': 'Nombre de la zona', oninput: () => { z.name = nm.value.trim() || z.name; } });
      parts.push(h('div', { class: 'row-ed' }, h('strong', {}, 'Zona seleccionada'), nm),
        this.settingsBlock(z, () => z.kind, k => { z.kind = k; }),
        h('div', { class: 'note' }, 'Arrastre los puntos blancos para cambiar la forma. Doble clic sobre una línea crea un punto; clic derecho sobre un punto lo elimina.'),
        h('div', { class: 'row-ed' },
          h('button', { title: 'Borra la forma actual y vuelve a dibujarla conservando nombre, funciones e historial', onclick: () => {
            ed.zones.splice(ed.sel, 1); Object.assign(ed, { reid: z.id, kind: z.kind, name: z.name, draft: [], sel: null,
              cfg: { gender: !!z.gender, age: !!z.age, store: z.kind === 'count' ? !!z.store : true, interval: z.interval || 60, color: z.color || this.freeColor() } });
            this.renderEditor(); this.drawZones(); } }, ...withIcon('undo', 'Redibujar')),
          h('button', { class: 'danger', onclick: () => { ed.zones.splice(ed.sel, 1); ed.sel = null; this.renderEditor(); this.drawZones(); } }, ...withIcon('trash', 'Quitar zona')),
          h('button', { onclick: () => { ed.sel = null; this.renderEditor(); this.drawZones(); } }, 'Listo')));
    } else {
      this.nameInput = h('input', { placeholder: 'Nombre (p. ej. Caja)', maxlength: 40, value: ed.name, oninput: () => { ed.name = this.nameInput.value; } });
      parts.push(h('div', { class: 'row-ed' }, this.nameInput,
          h('button', { disabled: ed.draft.length < 3, onclick: () => this.finishZone() }, ...withIcon('check', 'Cerrar zona')),
          h('button', { disabled: !ed.draft.length, title: 'Deshacer el último punto', onclick: () => { ed.draft.pop(); this.renderEditor(); this.drawZones(); } }, icon('undo', 15))),
        this.settingsBlock(ed.cfg, () => ed.kind, k => { ed.kind = k; }),
        h('div', { class: 'note' }, ed.draft.length < 3 ? `Haga clic en la imagen para marcar los puntos de la zona (${ed.draft.length}/3 mínimo). Clic dentro de una zona existente para editarla (Mayús+clic para dibujar encima).` : 'Clic en el primer punto o en «Cerrar zona» para terminarla.',
          ' Se cuenta a la persona por la posición de sus pies. «No contar» tiene prioridad; si hay zonas de conteo, solo se cuenta dentro de ellas.'));
    }
    this.editor.classList.toggle('mini', !!ed.min);
    const toggle = h('button', { class: 'ed-min', 'aria-label': ed.min ? 'Restaurar' : 'Minimizar', title: ed.min ? 'Restaurar la configuración' : 'Minimizar para dibujar sin estorbos',
      onclick: () => { ed.min = !ed.min; this.renderEditor(); } }, icon(ed.min ? 'expand' : 'minus', 15));
    const head = h('div', { class: 'ed-head' }, h('span', { class: 'ed-title' }, 'Configuración de zonas'),
      ...(ed.min ? [h('span', { class: 'ed-sub' }, ed.draft.length ? `${ed.draft.length} puntos` : `${ed.zones.length} zonas`)] : []), toggle);
    if (ed.min) { this.editor.replaceChildren(head); return; }
    this.editor.replaceChildren(head, ...parts,
      ...(chips.length ? [h('div', { class: 'chips' }, h('span', { class: 'lbl-s' }, 'Zonas'), ...chips,
        h('button', { class: ed.sel == null ? 'chip add sel' : 'chip add', title: 'Agregar una zona nueva: marque sus puntos sobre la imagen', 'aria-label': 'Agregar zona',
          onclick: () => { ed.sel = null; this.renderEditor(); this.drawZones(); if (this.nameInput) this.nameInput.focus(); } }, icon('plus', 13)))] : []),
      h('div', { class: 'row-ed end' }, h('button', { onclick: () => this.stopEdit() }, 'Cancelar'),
        h('button', { class: 'primary', onclick: () => this.saveZones() }, 'Guardar zonas')));
  }

  zoneRows(lat, row) {
    const out = [];
    const det = (lat.zones && lat.zones.detail) || {};
    const GL = { F: 'Mujeres', M: 'Hombres', '?': 'Indeterminado', sin_rostro: 'Sin rostro' };
    for (const z of this.zones.filter(z => z.kind === 'count')) {
      out.push(row(`Zona «${z.name}»`, String(lat.zones.zones[z.id] ?? 0)));
      const d = det[z.id];
      if (d && d.gender) out.push(h('div', { class: 'sub' }, Object.entries(d.gender).map(([k, v]) => `${GL[k] || k} ${v}`).join(' · ') || 'sin personas'));
      if (d && d.age) out.push(h('div', { class: 'sub' }, Object.entries(d.age).map(([k, v]) => `${k === 'sin_rostro' ? 'Sin rostro' : k + ' años'}: ${v}`).join(' · ') || 'sin personas'));
    }
    if (lat.zones.excluded) out.push(row('Fuera de zona (no contadas)', String(lat.zones.excluded)));
    return out;
  }

  // ---- palabras en el audio (POC, opt-in): solo se guardan eventos, nunca audio ni texto
  async loadKeywords() {
    try { this.kw = await api(`/api/cameras/${this.cam.id}/keywords?minutes=60`); } catch (_) { return; }
    this.infoSig = null; this.renderInfo();
  }

  async kwSet(body) {
    try { this.kw = await api(`/api/cameras/${this.cam.id}/keywords`, { method: 'POST', body }); this.loadKeywords(); }
    catch (e) { alert('Palabras en el audio: ' + e.message); this.loadKeywords(); }
  }

  kwSection(kids, row) {
    const k = this.kw, on = !!(k && k.enabled);
    kids.push(h('div', { class: 'info-sep' }),
      h('div', { class: 'info-head' }, h('span', {}, 'Palabras en el audio'),
        h('button', { class: on ? 'pill on' : 'pill', disabled: !(k && k.available), title: 'Escucha el audio en vivo y avisa cuando se dice una palabra de la lista. No graba audio ni guarda lo que se dice.',
          onclick: () => {
            if (!on && !confirm('Se analizará el audio en vivo de esta cámara para detectar palabras. No se graba audio ni se guarda lo que se dice: solo se registra qué palabra de la lista se detectó y cuándo.\n\nPuede estar regulado según el país (grabación/interceptación de conversaciones, privacidad laboral). ¿El establecimiento cuenta con aviso visible y base legal/consentimiento?')) return;
            this.kwSet({ enabled: !on });
          } }, on ? 'Activo' : 'Apagado')));
    if (!k) { kids.push(h('div', { class: 'note' }, 'Cargando…')); return; }
    if (!k.available) { kids.push(h('div', { class: 'note' }, 'Modelo de voz no instalado. Ejecute: pip install vosk y python tools/fetch_models.py voz')); return; }
    const chk = h('input', { type: 'checkbox' }); chk.checked = k.profanity;
    chk.addEventListener('change', () => this.kwSet({ profanity: chk.checked }));
    const inp = h('input', { type: 'text', placeholder: 'robo, ayuda, nombre de un producto…', value: (k.words || []).join(', '), 'aria-label': 'Palabras específicas', maxlength: 600 });
    const save = h('button', { class: 'pill', title: 'Guardar la lista de palabras específicas', onclick: () => this.kwSet({ words: inp.value.split(',').map(x => x.trim()).filter(Boolean) }) }, 'Guardar');
    kids.push(
      h('label', { class: 'chk', title: 'Lista básica: ' + k.profanity_list.join(', ') }, chk, 'Palabras mal sonantes (lista básica)'),
      h('div', { class: 'note' }, 'Palabras o frases específicas, separadas por coma:'),
      h('div', { class: 'kv' }, inp, save));
    if (!on) { kids.push(h('div', { class: 'note' }, 'Opcional y apagado por defecto. Requiere aviso y consentimiento según la ley local. No se graba audio ni texto: solo los eventos.')); return; }
    const ST = { escuchando: 'Escuchando', sin_audio: 'La cámara no entrega audio', error: 'Error de audio', inactivo: 'Iniciando…' };
    kids.push(row('Estado', ST[k.status] || k.status));
    if (!k.counts.length) kids.push(h('div', { class: 'note' }, 'Sin detecciones en la última hora.'));
    else {
      kids.push(...k.counts.map(c => row(c.cat === 'mal_sonante' ? `«${c.word}» (mal sonante)` : `«${c.word}»`, String(c.n))));
      kids.push(h('div', { class: 'sub' }, 'Últimas: ' + k.recent.slice(0, 5).map(e => `${fmtClock(e.ts)} ${e.word}`).join(' · ')));
    }
    kids.push(h('a', { class: 'link', href: `/api/cameras/${this.cam.id}/keywords/events.csv?minutes=960`, download: '' }, ...withIcon('download', 'Exportar detecciones (CSV)')));
  }

  // ---- historial por zona (datos guardados con su desglose)
  hzZones() { return this.zones.filter(z => z.kind === 'count' && z.store); }

  async loadZoneHistory() {
    const zs = this.hzZones();
    if (!this.hz) this.hz = { zoneId: null, minutes: 60, data: null };
    if (!zs.length) { this.hz.data = null; this.hz.zoneId = null; this.infoSig = null; this.renderInfo(); return; }
    if (!zs.some(z => z.id === this.hz.zoneId)) { this.hz.zoneId = zs[0].id; this.hz.data = null; }
    try { this.hz.data = await api(`/api/cameras/${this.cam.id}/zones/${this.hz.zoneId}/history?minutes=${this.hz.minutes}`); } catch (_) { return; }
    this.infoSig = null; this.renderInfo();
  }

  hzChart(points) {
    const NS = 'http://www.w3.org/2000/svg', W = 300, H = 70, P = 4;
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'chart'); svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', 'Personas presentes en la zona a lo largo del tiempo');
    if (points.length < 2) {
      const t = document.createElementNS(NS, 'text'); t.setAttribute('x', W / 2); t.setAttribute('y', H / 2); t.setAttribute('text-anchor', 'middle');
      t.setAttribute('class', 'chart-empty'); t.textContent = points.length ? 'Se necesitan más registros' : 'Sin registros todavía'; svg.append(t); return svg;
    }
    const t0 = points[0].ts, t1 = points[points.length - 1].ts, top = Math.max(1, ...points.map(p => p.max));
    const X = ts => P + ((ts - t0) / Math.max(1, t1 - t0)) * (W - 2 * P), Y = v => H - P - (v / top) * (H - 2 * P);
    const line = (key, cls) => { const p = document.createElementNS(NS, 'polyline'); p.setAttribute('class', cls); p.setAttribute('fill', 'none');
      p.setAttribute('points', points.map(q => `${X(q.ts).toFixed(1)},${Y(q[key]).toFixed(1)}`).join(' ')); return p; };
    svg.append(line('max', 'ln-max'), line('avg', 'ln-avg'));
    const lbl = document.createElementNS(NS, 'text'); lbl.setAttribute('x', P + 1); lbl.setAttribute('y', 9); lbl.setAttribute('class', 'chart-lbl'); lbl.textContent = `pico ${top}`; svg.append(lbl);
    return svg;
  }

  hzSection(kids, row) {
    const zs = this.hzZones();
    kids.push(h('div', { class: 'info-sep' }), h('div', { class: 'info-head' }, h('span', {}, 'Historial por zona')));
    if (!zs.length) { kids.push(h('div', { class: 'note' }, 'Cree una zona de conteo con «Guardar historial» en la configuración de zonas.')); return; }
    if (!this.hz) this.hz = { zoneId: zs[0].id, minutes: 60, data: null };
    const zsel = h('select', { title: 'Zona', onchange: () => { zsel.blur(); this.hz.zoneId = +zsel.value; this.hz.data = null; this.loadZoneHistory(); } },
      ...zs.map(z => h('option', { value: z.id }, z.name)));
    zsel.value = this.hz.zoneId ?? zs[0].id;
    const psel = h('select', { title: 'Periodo', onchange: () => { psel.blur(); this.hz.minutes = +psel.value; this.loadZoneHistory(); } },
      ...HZ_PERIODS.map(([m, t]) => h('option', { value: m }, t)));
    psel.value = this.hz.minutes;
    kids.push(h('div', { class: 'kv' }, zsel, psel));
    const d = this.hz.data;
    if (!d) { kids.push(h('div', { class: 'note' }, 'Cargando…')); return; }
    const z = d.zone, sm = d.summary;
    kids.push(this.hzChart(d.points));
    kids.push(h('div', { class: 'note' }, `Registro cada ${fmtInterval(z.interval)} · línea clara: promedio · tenue: pico`));
    if (!sm.samples) { kids.push(h('div', { class: 'note' }, 'Sin registros en este periodo.')); }
    else {
      kids.push(row('Personas presentes (promedio)', String(sm.avg)), row('Pico · mínimo', `${sm.max} · ${sm.min}`), row('Registros', String(d.records)));
      const GL = { F: 'Mujeres', M: 'Hombres', '?': 'Indeterminado', sin_rostro: 'Sin rostro' };
      if (sm.gender) kids.push(h('div', { class: 'sub' }, 'Sexo (promedio): ' + Object.entries(sm.gender).map(([k, v]) => `${GL[k] || k} ${v}`).join(' · ')));
      if (sm.age) kids.push(h('div', { class: 'sub' }, 'Edad (promedio): ' + Object.entries(sm.age).map(([k, v]) => `${k === 'sin_rostro' ? 'Sin rostro' : k} ${v}`).join(' · ')));
      if (sm.cross) {
        const ages = [...new Set(Object.keys(sm.cross).filter(k => k.includes('|')).map(k => k.split('|')[1]))];
        const gens = ['F', 'M', '?'];
        kids.push(h('table', { class: 'cross' }, h('thead', {}, h('tr', {}, h('th', {}, ''), ...ages.map(a => h('th', {}, a)))),
          h('tbody', {}, ...gens.map(g => h('tr', {}, h('th', {}, GL[g]), ...ages.map(a => h('td', {}, String(sm.cross[`${g}|${a}`] ?? 0))))))));
      }
    }
    kids.push(h('a', { class: 'link', href: `/api/cameras/${this.cam.id}/zones/${z.id}/history.csv?minutes=${this.hz.minutes}`, download: '' }, ...withIcon('download', 'Exportar desglose (CSV)')));
  }

  toggleInfo(open) {
    const show = open ?? this.info.hidden;
    if (show) this.toggleMenu(false);
    this.info.hidden = !show;
    this.btnInfo.setAttribute('aria-expanded', String(show));
    this.btnInfo.classList.toggle('on', show);
    clearInterval(this.hzTimer);
    if (show) {
      this.infoSig = null; this.refreshAi(false); this.renderInfo(); this.loadZoneHistory(); this.loadKeywords();
      this.hzTimer = setInterval(() => { this.loadZoneHistory(); this.loadKeywords(); }, 15000);
    }
  }

  async setDemographics(on) {
    if (on && !confirm('Estimación APROXIMADA de edad y género (no identifica a nadie y no guarda imágenes).\n\nPuede estar regulada según el país. ¿El establecimiento cuenta con aviso visible y base legal/consentimiento para usarla?')) return;
    try {
      await api(`/api/cameras/${this.cam.id}/ai`, { method: 'POST', body: { demographics: on } });
      await this.refreshAi(true);
    } catch (e) { alert('Edad y género: ' + e.message); }
  }

  renderInfo() {
    if (this.info.hidden) return;
    const fa = document.activeElement;
    if (fa && ['SELECT', 'INPUT', 'TEXTAREA'].includes(fa.tagName) && this.info.contains(fa)) return;   // no cerrar un desplegable abierto
    const ai = this.aiData;
    const st = this.lastStats || {};
    const v = st.video, a = st.audio;
    const lat = ai && ai.latest && ai.latest.age < 5 ? ai.latest : null;
    const sig = JSON.stringify([this.zones.map(z => [z.id, z.name, z.kind, z.store, z.interval]), this.kw && [this.kw.enabled, this.kw.status, this.kw.counts, this.kw.profanity, this.kw.words, this.kw.available], this.hz && this.hz.data && [this.hz.data.records, this.hz.data.summary.avg, this.hz.zoneId, this.hz.minutes],  this.heatOn, this.heatMin, this.heat && this.heat.total, lat && lat.zones, ai && ai.enabled, ai && ai.demographics, ai && ai.demographics_available, lat && [lat.count, lat.fps, lat.model, lat.demo], Math.floor(Date.now() / 3000), v && v.frameWidth, a && a.bytesReceived > 0]);
    if (sig === this.infoSig) return;
    this.infoSig = sig;
    const row = (k, val) => h('div', { class: 'kv' }, h('span', {}, k), h('strong', {}, val));
    const on = !!(ai && ai.enabled), demo = !!(ai && ai.demographics);
    const kids = [
      h('div', { class: 'info-head' }, h('span', {}, 'Agente de IA'),
        h('button', { class: on ? 'pill on' : 'pill', onclick: () => this.toggleAi() }, on ? 'Activo' : 'Apagado')),
      row('Personas detectadas', on && lat ? String(lat.count) : '—'),
      row('Modelo', lat ? `${lat.model} · ${lat.fps.toFixed(1)} fps` : '—'),
      row('Actualizado', lat ? `hace ${Math.round(lat.age)} s` : (on ? 'esperando…' : '—')),
      ...(lat && lat.zones && (this.zones.length || lat.zones.excluded) ? this.zoneRows(lat, row) : []),
      row('Transmisión', v ? `${v.frameWidth || '?'}×${v.frameHeight || '?'} · ${Math.round(v.framesPerSecond || 0)} fps · ${a && a.bytesReceived > 0 ? 'con audio' : 'sin audio'}` : '—'),
      h('div', { class: 'info-sep' }),
      h('div', { class: 'info-head' }, h('span', {}, 'Edad y género (aprox.)'),
        h('button', { class: demo ? 'pill on' : 'pill', disabled: !(ai && ai.demographics_available), onclick: () => this.setDemographics(!demo) }, demo ? 'Activo' : 'Apagado')),
    ];
    if (ai && !ai.demographics_available) kids.push(h('div', { class: 'note' }, 'Modelos no instalados. Ejecute: python tools/fetch_models.py demografia'));
    else if (!demo) kids.push(h('div', { class: 'note' }, 'Opcional y apagado por defecto. Requiere aviso y consentimiento según la ley local.'));
    else if (!on) kids.push(h('div', { class: 'note' }, 'Active el agente de IA para estimar.'));
    else if (!lat) kids.push(h('div', { class: 'note' }, 'Esperando datos…'));
    else {
      const people = lat.boxes.map((_, i) => (lat.demo || [])[i] || null);
      if (!people.length) kids.push(h('div', { class: 'note' }, 'Sin personas en escena.'));
      else {
        const f = people.filter(p => p && p.g === 'F').length, m = people.filter(p => p && p.g === 'M').length;
        const u = people.filter(p => p && p.g === '?').length, none = people.filter(p => !p).length;
        kids.push(row('Mujeres · Hombres', `${f} · ${m}`));
        if (u) kids.push(row('Indeterminado', String(u)));
        if (none) kids.push(row('Rostro no visible', String(none)));
        kids.push(h('div', { class: 'people' }, ...people.map((p, i) => h('div', { class: 'person' },
          h('span', {}, `Persona ${i + 1}`),
          h('span', {}, p ? `${GENDER_TXT[p.g]} · ${p.a} años${p.g === '?' ? '' : ` · ${Math.round(p.gc * 100)} %`}` : 'rostro no visible')))));
      }
    }
    kids.push(h('div', { class: 'note' }, 'Estimación aproximada y anónima: no identifica a nadie y no se guardan imágenes ni rostros.'));
    kids.push(h('div', { class: 'info-sep' }),
      h('div', { class: 'info-head' }, h('span', {}, 'Mapa de calor'),
        h('button', { class: this.heatOn ? 'pill on' : 'pill', onclick: () => this.setHeat(!this.heatOn) }, this.heatOn ? 'Activo' : 'Apagado')));
    const per = h('select', { title: 'Periodo del mapa de calor', onchange: () => { this.heatMin = +per.value; if (this.heatOn) this.loadHeat(); } },
      ...HEAT_PERIODS.map(([m, t]) => h('option', { value: m }, t)));
    per.value = this.heatMin;
    kids.push(h('div', { class: 'kv' }, h('span', {}, 'Periodo'), per),
      row('Presencia acumulada', this.heat ? `${Math.round(this.heat.total / 60)} personas·min` : '—'),
      h('div', { class: 'kv' }, h('span', {}, 'Configuración de zonas'), h('button', { class: 'pill', title: 'Dibujar zonas y elegir qué medir en cada una', onclick: () => { this.toggleInfo(false); this.startEdit(); } }, 'Editar')),
      h('div', { class: 'kv' }, h('span', {}, 'Datos acumulados'), h('button', { class: 'pill', onclick: () => this.clearHeat() }, 'Borrar')));
    this.hzSection(kids, row);
    this.kwSection(kids, row);
    this.info.replaceChildren(...kids);
  }

  toggleMenu(open) {
    const show = open ?? this.menu.hidden;
    if (show) this.toggleInfo(false);
    this.menu.hidden = !show;
    this.btnMenu.setAttribute('aria-expanded', String(show));
    this.btnMenu.classList.toggle('on', show);
  }

  updateAudioUi() { if (this.video.muted) setLabel(this.btnMute, 'mute', 'Audio: silenciado'); else setLabel(this.btnMute, 'volume', 'Audio: activo'); }

  async play() {
    if (!this.cam) return;
    this.cleanup();
    this.playing = true; setLabel(this.btnPlay, 'stop', 'Detener');
    this.msg.hidden = false; this.msg.textContent = 'Conectando…';
    try {
      this.pc = await startWebRTC(this.cam.id, this.quality, this.video);
      this.pc.addEventListener('connectionstatechange', () => {
        const s = this.pc && this.pc.connectionState;
        if (s === 'connected') { this.retry = 0; this.msg.hidden = true; }
        if ((s === 'failed' || s === 'disconnected') && this.playing) this.reconnect();
      });
      this.video.play().catch(() => {});
      this.timer = setInterval(() => this.stats(), 2000);
    } catch (e) {
      this.msg.hidden = false; this.msg.textContent = 'Sin video: ' + e.message;
      if (this.playing) this.reconnect();
    }
  }

  reconnect() {
    clearTimeout(this.rt);
    this.retry += 1;
    const wait = Math.min(15000, 1000 * 2 ** this.retry);
    this.msg.hidden = false; this.msg.textContent = `Reconectando en ${Math.round(wait / 1000)} s…`;
    this.rt = setTimeout(() => this.playing && this.play(), wait);
  }

  async stats() {
    if (!this.pc) return;
    try {
      let v = null, a = null;
      (await this.pc.getStats()).forEach(r => { if (r.type === 'inbound-rtp') { if (r.kind === 'video') v = r; else if (r.kind === 'audio') a = r; } });
      const parts = [];
      if (v) parts.push(`${v.frameWidth || '?'}×${v.frameHeight || '?'} · ${Math.round(v.framesPerSecond || 0)} fps`);
      parts.push(a && a.bytesReceived > 0 ? 'con audio' : 'sin audio');
      this.status.textContent = parts.join(' · ');
      this.lastStats = { video: v, audio: a };
      this.renderInfo();
    } catch (_) { /* conexión cerrada */ }
  }

  cleanup() {
    clearInterval(this.timer); clearTimeout(this.rt);
    if (this.pc) { try { this.pc.close(); } catch (_) { /* nada */ } this.pc = null; }
    if (this.video) this.video.srcObject = null;
  }

  stop(manual = false) {
    this.playing = false; this.cleanup(); clearInterval(this.aiTimer); clearInterval(this.heatTimer); clearInterval(this.hzTimer);
    if (manual && this.btnPlay) { setLabel(this.btnPlay, 'play', 'Reproducir'); this.msg.hidden = false; this.msg.textContent = 'Detenido'; }
  }

  async snapshot() {
    try {
      const r = await api(`/api/cameras/${this.cam.id}/snapshot?quality=${this.quality}`, { raw: true });
      const url = URL.createObjectURL(await r.blob());
      const a = h('a', { href: url, download: `${this.cam.name.replace(/[^\w-]+/g, '_')}_${Date.now()}.jpg` });
      document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 5000);
    } catch (e) { alert('No se pudo capturar: ' + e.message); }
  }

  // Pantalla completa. Usa la API nativa; si el navegador la bloquea (p. ej. paneles integrados
  // o iframes sin permiso) amplía la celda para cubrir toda la ventana. Esc cierra ambas.
  fullscreen() {
    if (this.expanded) return this.exitExpand();
    this.prevQuality = this.quality;
    if (this.quality === 'sub' && this.cam.sub_path !== this.cam.main_path) { this.quality = 'main'; this.sel.value = 'main'; this.play(); }
    this.toggleMenu(false); this.toggleInfo(false);
    this.expanded = true;
    this.keyHandler = e => { if (e.key === 'Escape') this.exitExpand(); };
    document.addEventListener('keydown', this.keyHandler);
    const css = () => { this.native = false; this.el.classList.add('expanded'); setLabel(this.btnFs, 'collapse', 'Salir de pantalla completa'); this.drawBoxes([]); };
    const req = this.el.requestFullscreen || this.el.webkitRequestFullscreen;
    if (!req) return css();
    let p;
    try { p = req.call(this.el); } catch (_) { return css(); }
    Promise.resolve(p).then(() => {
      if (!(document.fullscreenElement || document.webkitFullscreenElement)) return css();
      this.native = true; setLabel(this.btnFs, 'collapse', 'Salir de pantalla completa');
      this.fsHandler = () => { if (!(document.fullscreenElement || document.webkitFullscreenElement)) this.exitExpand(true); };
      document.addEventListener('fullscreenchange', this.fsHandler);
      document.addEventListener('webkitfullscreenchange', this.fsHandler);
    }).catch(css);
  }

  exitExpand(fromEvent = false) {
    if (!this.expanded) return;
    this.expanded = false;
    if (this.native && !fromEvent && (document.fullscreenElement || document.webkitFullscreenElement)) {
      (document.exitFullscreen || document.webkitExitFullscreen).call(document);
    }
    this.el.classList.remove('expanded');
    document.removeEventListener('keydown', this.keyHandler);
    document.removeEventListener('fullscreenchange', this.fsHandler);
    document.removeEventListener('webkitfullscreenchange', this.fsHandler);
    if (this.btnFs) setLabel(this.btnFs, 'expand', 'Pantalla completa');
    if (this.prevQuality && this.quality !== this.prevQuality) { this.quality = this.prevQuality; this.sel.value = this.prevQuality; this.play(); }
  }

  async toggleAi() {
    try {
      const cur = await api(`/api/cameras/${this.cam.id}/ai`);
      await api(`/api/cameras/${this.cam.id}/ai`, { method: 'POST', body: { enabled: !cur.enabled } });
      this.refreshAi(true);
    } catch (e) { alert('IA: ' + e.message); }
  }

  async refreshAi(restart) {
    if (restart) { clearInterval(this.aiTimer); }
    try {
      const ai = await api(`/api/cameras/${this.cam.id}/ai`);
      this.aiData = ai; this.renderInfo(); if (!this.editing) this.drawZones();
      setLabel(this.btnAi, 'ai', ai.enabled ? 'IA: activa' : 'IA: conteo');
      this.count.classList.toggle('off', !ai.enabled);
      if (!ai.enabled) { this.count.textContent = 'IA apagada'; this.lastBoxes = []; this.drawBoxes([]); return; }
      if (restart) this.aiTimer = setInterval(() => this.refreshAi(false), 1000);
      if (ai.latest && ai.latest.age < 5) {
        this.count.textContent = `${ai.latest.count} pers.`;
        this.lastBoxes = ai.latest.boxes; this.lastDemo = ai.demographics ? ai.latest.demo : null;
        this.lastOut = (ai.latest.zones && ai.latest.zones.out) || [];
        this.drawBoxes(this.lastBoxes, this.lastDemo);
      } else { this.count.textContent = '…'; this.lastOut = [];; this.lastBoxes = []; this.drawBoxes([]); }
    } catch (_) { /* sesión o red */ }
  }

  drawBoxes(boxes, demo) {
    const c = this.canvas, cw = c.clientWidth, ch = c.clientHeight;
    c.width = cw; c.height = ch;
    const ctx = c.getContext('2d');
    ctx.clearRect(0, 0, cw, ch);
    const vw = this.video.videoWidth || 16, vh = this.video.videoHeight || 9;
    const s = Math.min(cw / vw, ch / vh), dw = vw * s, dh = vh * s, ox = (cw - dw) / 2, oy = (ch - dh) / 2;
    ctx.strokeStyle = '#22c55e'; ctx.lineWidth = 2;
    ctx.font = '12px -apple-system, sans-serif'; ctx.textBaseline = 'middle';
    ctx.save(); ctx.strokeStyle = '#9aa4b2'; ctx.lineWidth = 1.2; ctx.setLineDash([5, 4]); ctx.globalAlpha = 0.8;   // personas fuera de zona: no se cuentan
    for (const [x1, y1, x2, y2] of (this.lastOut || [])) ctx.strokeRect(ox + x1 * dw, oy + y1 * dh, (x2 - x1) * dw, (y2 - y1) * dh);
    ctx.restore();
    boxes.forEach(([x1, y1, x2, y2], i) => {
      const bx = ox + x1 * dw, by = oy + y1 * dh;
      ctx.strokeRect(bx, by, (x2 - x1) * dw, (y2 - y1) * dh);
      const p = demo && demo[i];
      if (!p) return;
      const txt = `${p.g === 'F' ? 'M' : p.g === 'M' ? 'H' : '?'} · ${p.a}`;
      const tw = ctx.measureText(txt).width + 10;
      ctx.fillStyle = '#22c55e'; ctx.fillRect(bx, Math.max(0, by - 18), tw, 18);
      ctx.fillStyle = '#04120a'; ctx.fillText(txt, bx + 5, Math.max(0, by - 18) + 9);
    });
  }
}

// ---------------------------------------------------------------- rejilla
function layoutCount() { const [c, r] = LAYOUTS[state.layout]; return c * r; }

function assign(index, cam) {
  state.slots[index] = cam ? cam.id : null;
  localStorage.setItem('slots', JSON.stringify(state.slots));
  state.cells[index].setCamera(cam);
}

function showCamera(cam) {
  let i = state.pickIndex;
  if (i == null || i >= layoutCount()) i = state.slots.slice(0, layoutCount()).findIndex(id => id == null);
  if (i < 0) i = 0;
  assign(i, cam);
}

function buildGrid() {
  const grid = document.getElementById('grid');
  const [cols, rows] = LAYOUTS[state.layout];
  grid.style.gridTemplateColumns = `repeat(${cols}, 1fr)`;
  grid.style.gridTemplateRows = `repeat(${rows}, 1fr)`;
  state.cells.forEach(c => c.stop());
  state.cells = Array.from({ length: layoutCount() }, (_, i) => new Cell(i));
  grid.replaceChildren(...state.cells.map(c => c.el));
  const saved = JSON.parse(localStorage.getItem('slots') || '[]');
  state.slots = Array.from({ length: layoutCount() }, (_, i) => saved[i] ?? null);
  state.slots.forEach((id, i) => { const cam = state.cameras.find(c => c.id === id); if (cam) state.cells[i].setCamera(cam); });
}

// ---------------------------------------------------------------- pantallas
function authView() {
  const err = h('div', { class: 'err' });
  const user = h('input', { autocomplete: 'username', maxlength: 64 });
  const pass = h('input', { type: 'password', autocomplete: state.setup ? 'new-password' : 'current-password' });
  const submit = async (e) => {
    e.preventDefault(); err.textContent = '';
    try {
      await api(state.setup ? '/api/setup' : '/api/login', { method: 'POST', body: { username: user.value, password: pass.value } });
      await boot();
    } catch (ex) { err.textContent = ex.message; }
  };
  $app.replaceChildren(h('div', { class: 'center' }, h('form', { class: 'card', onsubmit: submit },
    h('h1', {}, 'CameraAI'),
    h('div', { class: 'muted' }, state.setup ? 'Primer uso: cree el usuario administrador (contraseña de 10 caracteres o más).' : 'Inicie sesión para ver las cámaras.'),
    h('label', {}, 'Usuario'), user, h('label', {}, 'Contraseña'), pass,
    h('div', { class: 'err' }, err), h('button', { class: 'primary', type: 'submit' }, state.setup ? 'Crear administrador' : 'Entrar'))));
  user.focus();
}

async function loadCameras() { state.cameras = await api('/api/cameras'); }

function modal(title, ...body) {
  const bg = h('div', { class: 'modal-bg', onclick: e => { if (e.target === bg) bg.remove(); } },
    h('div', { class: 'modal' },
      h('div', { class: 'modal-head' }, h('h2', {}, title),
        h('button', { class: 'x', title: 'Cerrar', 'aria-label': 'Cerrar', onclick: () => bg.remove() }, icon('close', 16))),
      ...body));
  document.body.append(bg);
  return bg;
}

function pickerView(index) {
  state.pickIndex = index;
  const list = h('div', { class: 'camlist' });
  const bg = modal('Seleccionar cámara',
    list,
    h('button', { class: 'add', onclick: () => { bg.remove(); addForm(); } }, ...withIcon('plus', 'Agregar')));
  const draw = () => {
    if (!state.cameras.length) { list.replaceChildren(h('div', { class: 'muted empty-list' }, 'Sin cámaras registradas. Use «Buscar cámaras» o «Agregar».')); return; }
    list.replaceChildren(...state.cameras.map(cam => h('div', { class: 'cam' },
      h('div', { class: 'info', onclick: () => { bg.remove(); showCamera(cam); } },
        h('div', { class: 'name' }, h('span', { class: `dot ${cam.verdict}`, title: cam.verdict || '' }), cam.name),
        h('div', { class: 'sub' }, `${cam.ip}${cam.model ? ' · ' + cam.model : ''}`)),
      h('button', { title: 'Editar', 'aria-label': 'Editar', onclick: () => { bg.remove(); addForm({}, cam); } }, icon('edit', 15)),
      h('button', { title: 'Volver a probar', 'aria-label': 'Volver a probar', onclick: async () => { try { await api(`/api/cameras/${cam.id}/test`, { method: 'POST' }); await loadCameras(); draw(); } catch (e) { alert(e.message); } } }, icon('refresh', 15)),
      h('button', { class: 'danger', title: 'Eliminar', 'aria-label': 'Eliminar', onclick: async () => {
        if (!confirm(`¿Eliminar la cámara «${cam.name}»?`)) return;
        await api(`/api/cameras/${cam.id}`, { method: 'DELETE' });
        state.slots = state.slots.map(id => (id === cam.id ? null : id));
        state.cells.forEach(c => { if (c.cam && c.cam.id === cam.id) c.setCamera(null); });
        await loadCameras(); draw();
      } }, icon('trash', 15)))));
  };
  draw();
  loadCameras().then(draw).catch(() => {});
}

function addForm(prefill = {}, editCam = null) {
  if (editCam) prefill = { name: editCam.name, ip: editCam.ip, brand: editCam.brand, kind: editCam.kind, http_port: editCam.http_port, rtsp_port: editCam.rtsp_port, onvif_port: editCam.onvif_port };
  const f = {}; const field = (k, label, attrs = {}) => { f[k] = h('input', attrs); if (prefill[k] != null) f[k].value = prefill[k]; return [h('label', {}, label), f[k]]; };
  const brand = h('select', {}, h('option', { value: 'hikvision' }, 'Hikvision'), h('option', { value: 'generica' }, 'Otra marca (RTSP/ONVIF)'));
  brand.value = prefill.brand || 'hikvision';
  const kind = h('select', {}, h('option', { value: 'camara' }, 'Cámara'), h('option', { value: 'nvr' }, 'NVR / DVR'));
  const force = h('input', { type: 'checkbox' });
  const err = h('div', { class: 'err' });
  const save = h('button', { class: 'primary' }, 'Probar y guardar');
  const bg = modal(editCam ? 'Editar cámara' : 'Agregar cámara',
    ...(editCam ? [] : [h('button', { class: 'search', onclick: () => { bg.remove(); discoverView(); } }, ...withIcon('search', 'Buscar cámaras en la red'))]),
    h('div', { class: 'muted' }, editCam ? 'Deje usuario y clave vacíos para conservar los actuales. Si cambia algo de la conexión, la cámara se vuelve a probar.' : 'Use un usuario de solo lectura. La clave se guarda cifrada y nunca se muestra de nuevo.'),
    h('div', { class: 'row' }, h('div', {}, ...field('name', 'Nombre', { maxlength: 80 })), h('div', {}, ...field('ip', 'Dirección IP', { placeholder: '192.168.1.64' }))),
    h('div', { class: 'row' }, h('div', {}, h('label', {}, 'Marca'), brand), h('div', {}, h('label', {}, 'Tipo'), kind)),
    h('div', { class: 'row3' }, h('div', {}, ...field('http_port', 'Puerto HTTP', { type: 'number', placeholder: '80' })), h('div', {}, ...field('rtsp_port', 'Puerto RTSP', { type: 'number', placeholder: '554' })), h('div', {}, ...field('onvif_port', 'Puerto ONVIF', { type: 'number', placeholder: 'igual al HTTP' }))),
    h('div', { class: 'row' }, h('div', {}, ...field('username', 'Usuario', { autocomplete: 'off', placeholder: editCam ? '(sin cambios)' : '' })), h('div', {}, ...field('password', 'Clave', { type: 'password', autocomplete: 'new-password', placeholder: editCam ? '(sin cambios)' : '' }))),
    ...field('rtsp_url', 'URL RTSP (opcional, solo si ONVIF no la entrega). Ej.: rtsp://{user}:{pass}@{ip}:{port}/stream1', {}),
    h('label', { class: 'check' }, force, 'Guardar aunque no responda'), err, save);
  save.addEventListener('click', async () => {
    err.textContent = ''; save.disabled = true; save.textContent = 'Probando…';
    const num = v => (v === '' ? null : Number(v));
    try {
      const body = { name: f.name.value, ip: f.ip.value, brand: brand.value, kind: kind.value, http_port: num(f.http_port.value),
        rtsp_port: num(f.rtsp_port.value), onvif_port: num(f.onvif_port.value), username: f.username.value,
        password: f.password.value, rtsp_url: f.rtsp_url.value, force: force.checked };
      if (editCam) {
        await api(`/api/cameras/${editCam.id}`, { method: 'PUT', body });
        bg.remove(); await loadCameras();
        const upd = state.cameras.find(c => c.id === editCam.id);
        state.cells.forEach(c => { if (c.cam && c.cam.id === editCam.id) c.setCamera(upd); });   // reinicia la reproducción con los datos nuevos
        pickerView(state.pickIndex);
        return;
      }
      const cam = await api('/api/cameras', { method: 'POST', body });
      bg.remove(); await loadCameras(); showCamera(state.cameras.find(c => c.id === cam.id));
    } catch (e) { err.textContent = e.message; }
    save.disabled = false; save.textContent = 'Probar y guardar';
  });
}

async function discoverView() {
  const body = h('div', {}, h('div', { class: 'muted' }, 'Buscando cámaras en la red local (puede tardar unos 10 segundos)…'));
  const bg = modal('Buscar cámaras', body);
  try {
    const res = await api('/api/discover', { method: 'POST', body: { scan: true, ws: true } });
    const rows = res.devices.map(d => h('tr', {},
      h('td', {}, d.ip), h('td', {}, STATE_TXT[d.state] || d.state),
      h('td', {}, d.open_ports.join(', ') || '—'), h('td', {}, d.brand_hint || d.name || '—'),
      h('td', {}, d.registered ? h('span', { class: 'badge VERDE' }, 'Registrada') :
        h('button', { class: 'primary', onclick: () => { bg.remove(); addForm({ ip: d.ip, brand: d.brand_hint || 'generica', http_port: d.onvif_port || 80, rtsp_port: d.rtsp_port || '', onvif_port: d.onvif_port || '' }); } }, 'Agregar'))));
    body.replaceChildren(
      h('div', { class: 'muted' }, `Redes exploradas: ${res.networks.join(', ') || 'ninguna'} · Multicast ONVIF: ${res.methods.ws_discovery ? 'respondió' : 'sin respuesta (se usó escaneo de puertos)'}`),
      res.devices.length
        ? h('table', {}, h('thead', {}, h('tr', {}, ...['IP', 'Estado', 'Puertos', 'Marca/nombre', ''].map(t => h('th', {}, t)))), h('tbody', {}, ...rows))
        : h('p', {}, 'No se encontraron cámaras. Verifique que estén encendidas, en esta misma red y que el router no tenga activado el «aislamiento de clientes». Si ONVIF/RTSP está desactivado en la cámara, actívelo en su app.'),
      h('p', {}, h('a', { class: 'link', href: '/api/discover/report.csv', download: 'descubrimiento.csv' }, ...withIcon('download', 'Exportar informe (CSV, sin claves)'))));
  } catch (e) { body.replaceChildren(h('div', { class: 'err' }, e.message)); }
}

const BACKUP_STEPS = [5, 10, 15, 30, 60, 120, 180, 360, 720, 960];   // minutos entre envíos al servidor
function fmtMinutes(m) {
  if (m < 60) return `${m} min`;
  const hh = Math.floor(m / 60), r = m % 60;
  return r ? `${hh} h ${r} min` : `${hh} h`;
}

// Hora (HH:MM:SS) en la franja configurada; vacío = la del navegador/equipo.
function fmtClock(ts) {
  try { return new Date(ts * 1000).toLocaleTimeString([], { timeZone: state.timezone || undefined }); }
  catch (_) { return new Date(ts * 1000).toLocaleTimeString(); }
}
function ago(ts) {
  if (!ts) return '—';
  const d = Math.max(0, Date.now() / 1000 - ts);
  if (d < 60) return 'hace unos segundos';
  if (d < 3600) return `hace ${Math.round(d / 60)} min`;
  if (d < 86400) return `hace ${Math.round(d / 3600)} h`;
  return `hace ${Math.round(d / 86400)} d`;
}
const INGEST_STATE = { inactivo: ['Inactivo', 'Falta la dirección del servidor o la API Key.'], ok: ['Conectado', ''], error: ['Con error', ''], enviando: ['Enviando…', ''] };

// Interruptor con etiqueta que se vuelve a pintar al cambiar; onChange(valor) puede devolver false para cancelar.
function toggle(initial, label, help, onChange) {
  const cb = h('input', { type: 'checkbox' }); cb.checked = initial;
  const node = h('span', {}, tg(cb, label, help));
  cb.addEventListener('change', () => {
    if (onChange && onChange(cb.checked) === false) { cb.checked = !cb.checked; return; }
    node.replaceChildren(tg(cb, label, help));
  });
  return { node, cb, set(v) { cb.checked = v; node.replaceChildren(tg(cb, label, help)); } };
}

function ingestStatusView(st) {
  const [name, hint] = INGEST_STATE[st.state] || ['—', ''];
  const row = (k, v, cls) => h('div', { class: 'kv' }, h('span', {}, k), h('span', { class: cls || '' }, v));
  const kids = [row('Estado', name, 'st-' + st.state)];
  if (hint) kids.push(h('div', { class: 'muted' }, hint));
  if (st.configured) {
    kids.push(row('Último envío correcto', ago(st.last_success)), row('Eventos pendientes', String(st.pending)),
      row('Enviados · duplicados · rechazados', `${st.sent} · ${st.duplicates} · ${st.rejected}`));
    if (st.state !== 'enviando' && st.next_attempt && st.state !== 'inactivo') {
      const s = Math.round(st.next_attempt - Date.now() / 1000);
      kids.push(row('Próximo envío', s <= 5 ? 'en unos segundos' : `en ${fmtMinutes(Math.max(1, Math.round(s / 60)))}`));
    }
  }
  if (st.last_error) kids.push(h('div', { class: 'err' }, st.last_error));
  if ((st.last_rejected || []).length) {
    kids.push(h('div', { class: 'muted' }, 'Eventos rechazados por el servidor (error de formato; avise a soporte):'),
      ...st.last_rejected.map(r => h('div', { class: 'muted mono' }, `${r.type} · ${r.reason}`)));
  }
  return kids;
}

async function settingsView() {
  const body = h('div', {}, h('div', { class: 'muted' }, 'Cargando…'));
  const bg = modal('Configuración', body);
  let cur;
  try { cur = await api('/api/settings'); } catch (e) { body.replaceChildren(h('div', { class: 'err' }, e.message)); return; }
  const tzData = await api('/api/timezones').catch(() => ({ system: { name: '', offset_min: 0 }, zones: [] }));
  const tzLabel = m => `UTC${m < 0 ? '−' : '+'}${String(Math.floor(Math.abs(m) / 60)).padStart(2, '0')}:${String(Math.abs(m) % 60).padStart(2, '0')}`;
  const tz = h('select', { 'aria-label': 'Franja horaria de la aplicación' },
    h('option', { value: '' }, `Automática (la del equipo: ${tzData.system.name || 'sistema'}, ${tzLabel(tzData.system.offset_min)})`));
  const groups = {};
  for (const z of tzData.zones) (groups[z.name.includes('/') ? z.name.split('/')[0] : 'Otras'] ||= []).push(z);
  for (const g of Object.keys(groups).sort()) {
    tz.append(h('optgroup', { label: g }, ...groups[g].map(z => h('option', { value: z.name }, `${z.name.includes('/') ? z.name.slice(z.name.indexOf('/') + 1) : z.name} (${tzLabel(z.offset_min)})`))));
  }
  tz.value = cur.timezone || '';
  if (tz.value !== (cur.timezone || '')) tz.append(h('option', { value: cur.timezone }, cur.timezone)), tz.value = cur.timezone;   // zona guardada que ya no está en la lista
  const tzNow = h('span', { class: 'muted' });
  const paintTz = () => {
    try { tzNow.textContent = 'Hora actual en esa franja: ' + new Date().toLocaleString('es', { timeZone: tz.value || undefined, dateStyle: 'medium', timeStyle: 'medium' }); }
    catch (_) { tzNow.textContent = ''; }
  };
  tz.addEventListener('change', paintTz); paintTz();
  const tzTimer = setInterval(() => { if (!document.body.contains(bg)) clearInterval(tzTimer); else paintTz(); }, 1000);
  const name = h('input', { maxlength: 60, placeholder: 'Ej.: Farmacia Centro', value: cur.site_name || '', autocomplete: 'off' });
  const host = h('input', { maxlength: 300, placeholder: '192.168.1.50 o eventos.ejemplo.com:8443', value: cur.server_host || '', autocomplete: 'off', spellcheck: 'false' });
  const key = h('input', { type: 'password', maxlength: 400, autocomplete: 'new-password', spellcheck: 'false',
    placeholder: cur.api_key_set ? '•••••••• (configurada; déjela vacía para conservarla)' : 'Pegue aquí la API Key que genera el portal del servidor' });
  let clearKey = false, keyIsSet = cur.api_key_set;
  const keyNote = h('div', { class: 'muted' });
  const keyBtn = h('button', { type: 'button', class: 'danger', title: 'Quita la API Key guardada: se dejará de enviar', onclick: () => {
    clearKey = true; key.value = ''; key.placeholder = 'Se quitará al guardar'; keyBtn.hidden = true; } }, ...withIcon('trash', 'Quitar'));
  keyBtn.hidden = !cur.api_key_set;
  const https = toggle(cur.server_https, 'Usar HTTPS', 'Conexión cifrada con el servidor (recomendado). Apáguelo solo para pruebas en una red local de confianza.',
    v => (v || confirm('Sin HTTPS la API Key y los datos viajan sin cifrar.\n\nÚselo solo en una red local de confianza. ¿Continuar?')));
  const kw = toggle(cur.send_keywords, 'Enviar eventos de palabras detectadas', 'Envía al servidor solo la palabra, su categoría y la hora (nunca audio ni frases). Solo desde que se activa.',
    v => (!v || confirm('Las palabras detectadas en el audio son un dato SENSIBLE.\n\nActívelo solo si el cliente lo autorizó y avisó a sus visitantes según la normativa local. Solo se envía la palabra, su categoría y la hora; nunca el audio. ¿Confirma que cuenta con esa autorización?')));
  const del = toggle(cur.delete_after_send, 'Eliminar del equipo lo ya enviado', 'Cuando el servidor confirma la recepción, esos datos se borran de este equipo. Las gráficas locales (historial por zona, mapa de calor, conteos) solo mostrarán lo que aún no se ha enviado.',
    v => (!v || confirm('Al activar esto, los datos que el servidor confirme se ELIMINARÁN de este equipo.\n\nLas gráficas de historial, el mapa de calor y los conteos de la aplicación solo mostrarán lo pendiente de envío. Los datos ya borrados no se pueden recuperar aquí.\n\n¿Desea activarlo?')));
  let idx = BACKUP_STEPS.reduce((best, v, i) => Math.abs(v - cur.backup_minutes) < Math.abs(BACKUP_STEPS[best] - cur.backup_minutes) ? i : best, 0);
  const lab = h('span', { class: 'ival' }, `cada ${fmtMinutes(BACKUP_STEPS[idx])}`);
  const rng = h('input', { type: 'range', min: 0, max: BACKUP_STEPS.length - 1, step: 1, value: idx, 'aria-label': 'Frecuencia de envío al servidor' });
  rng.addEventListener('input', () => { idx = +rng.value; lab.textContent = `cada ${fmtMinutes(BACKUP_STEPS[idx])}`; });
  const err = h('div', { class: 'err' }), ok = h('div', { class: 'okmsg' });
  const stBox = h('div', { class: 'ingest-status' });
  const testBox = h('div', { class: 'ingest-test' });
  const save = h('button', { class: 'primary' }, 'Guardar');
  const btnTest = h('button', { type: 'button' }, 'Probar conexión');
  const btnNow = h('button', { type: 'button' }, 'Enviar ahora');

  const paint = async () => {
    try { stBox.replaceChildren(...ingestStatusView(await api('/api/ingest/status'))); } catch (_) { /* sesión vencida u otro error: se ignora */ }
  };
  const timer = setInterval(() => { if (!document.body.contains(bg)) clearInterval(timer); else paint(); }, 3000);

  async function persist() {            // guarda y devuelve los valores vigentes; la API Key solo viaja si se escribió o se quitó
    const bodyJson = { site_name: name.value, server_host: host.value, backup_minutes: BACKUP_STEPS[idx], server_https: https.cb.checked, send_keywords: kw.cb.checked, delete_after_send: del.cb.checked, timezone: tz.value };
    if (key.value.trim()) bodyJson.api_key = key.value.trim(); else if (clearKey) bodyJson.clear_api_key = true;
    const r = await api('/api/settings', { method: 'PUT', body: bodyJson });
    name.value = r.site_name; host.value = r.server_host; https.set(r.server_https); key.value = ''; clearKey = false; keyIsSet = r.api_key_set;
    key.placeholder = r.api_key_set ? '•••••••• (configurada; déjela vacía para conservarla)' : 'Pegue aquí la API Key que genera el portal del servidor';
    keyBtn.hidden = !r.api_key_set;
    state.siteName = r.site_name; state.timezone = r.timezone; const b = document.querySelector('header .site'); if (b) b.textContent = r.site_name;
    return r;
  }
  const guard = fn => async () => {
    err.textContent = ''; ok.textContent = ''; testBox.replaceChildren();
    [save, btnTest, btnNow].forEach(b => { b.disabled = true; });
    try { await fn(); } catch (e) { err.textContent = e.message; }
    [save, btnTest, btnNow].forEach(b => { b.disabled = false; });
    paint();
  };
  save.addEventListener('click', guard(async () => { await persist(); ok.textContent = 'Guardado.'; }));
  btnTest.addEventListener('click', guard(async () => {
    await persist();
    btnTest.textContent = 'Probando…';
    try {
      const r = await api('/api/ingest/test', { method: 'POST' });
      testBox.replaceChildren(h('div', { class: r.ok ? 'okmsg' : 'err' }, r.message),
        ...(r.steps || []).map(s => h('div', { class: 'muted' }, `${s.ok ? '✓' : '✗'} ${s.name}: ${s.detail}`)));
    } finally { btnTest.textContent = 'Probar conexión'; }
  }));
  btnNow.addEventListener('click', guard(async () => {
    await persist();
    await api('/api/ingest/send-now', { method: 'POST' });
    ok.textContent = 'Envío solicitado; el estado se actualiza en unos segundos.';
  }));

  body.replaceChildren(
    h('label', {}, 'Nombre del local'), name,
    h('label', {}, 'Franja horaria de la aplicación'), tz, tzNow,
    h('div', { class: 'muted' }, 'Define cómo se muestran las horas y las descargas CSV. Los datos se guardan y se envían al servidor en UTC.'),
    h('div', { class: 'set-sep' }),
    h('h3', {}, 'Envío de datos al servidor'),
    h('div', { class: 'muted' }, 'Se envían solo resúmenes (conteos, historial por zona, mapa de calor y, si lo autoriza, palabras detectadas); nunca imágenes ni audio. Déjelo vacío para no enviar nada.'),
    h('label', {}, 'Servidor de eventos (IP o nombre, con puerto opcional)'), h('div', { class: 'row-ed' }, host, https.node),
    h('label', {}, 'API Key'), h('div', { class: 'row-ed' }, key, keyBtn), keyNote,
    h('label', {}, 'Frecuencia de envío al servidor (si falla, se reintenta hasta la siguiente actualización)'),
    h('div', { class: 'row-ed' }, rng, lab),
    h('div', { class: 'row-ed' }, kw.node),
    h('div', { class: 'row-ed' }, del.node),
    h('div', { class: 'set-sep' }),
    stBox,
    h('div', { class: 'row-ed' }, btnTest, btnNow),
    testBox, err, ok, save,
    h('div', { class: 'set-sep' }),
    h('div', { class: 'kv' }, h('div', {}, h('div', {}, 'Diagnóstico del equipo'),
      h('div', { class: 'muted' }, 'Revisa el sistema, la IA, ffmpeg, go2rtc, la red y los puertos libres.')),
      h('button', { onclick: doctorView }, 'Ver diagnóstico')));
  paint();
}

async function doctorView() {
  const body = h('pre', {}, 'Revisando…');
  modal('Diagnóstico del equipo', body);
  try { body.textContent = JSON.stringify(await api('/api/doctor'), null, 2); } catch (e) { body.textContent = e.message; }
}

function mainView() {
  const layoutSel = h('select', { onchange: () => { state.layout = layoutSel.value; localStorage.setItem('layout', state.layout); buildGrid(); } },
    ...Object.keys(LAYOUTS).map(k => h('option', { value: k }, k === '1x1' ? 'Una cámara' : `Rejilla ${k}`)));
  layoutSel.value = state.layout;
  $app.replaceChildren(h('div', { class: 'shell' },
    h('header', {}, h('span', { class: 'brand' }, 'CameraAI · Servitecsa'), h('span', { class: 'site muted' }, state.siteName || ''), h('span', { class: 'spacer' }),
      h('span', { class: 'muted' }, state.user.username), h('button', { onclick: settingsView }, 'Configuración'),
      h('button', { onclick: async () => { await api('/api/logout', { method: 'POST' }); state.user = null; state.cells.forEach(c => c.stop()); render(); } }, 'Salir')),
    h('main', {}, h('div', { class: 'toolbar' }, h('span', { class: 'muted' }, 'Vista:'), layoutSel,
      h('span', { class: 'muted hint' }, 'En rejilla se usa el stream secundario; al ampliar, el principal.')), h('div', { class: 'grid', id: 'grid' }))));
  buildGrid();
  loadCameras().then(buildGrid);
  api('/api/settings').then(r => { state.siteName = r.site_name; state.timezone = r.timezone; const b = document.querySelector('header .site'); if (b) b.textContent = r.site_name; }).catch(() => {});
}

function render() { if (!state.user) { authView(); } else { mainView(); } }

async function boot() {
  const s = await api('/api/state');
  state.user = s.user; state.setup = s.setup_needed; state.siteName = s.site_name || ''; state.timezone = s.timezone || '';
  render();
}
boot();
window.__cameraai = state;   // inspección en depuración
