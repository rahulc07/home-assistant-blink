// Lovelace module, served by the integration at /blink_security/blink-talk.js.
const blinkCamera = hass => Object.keys(hass?.states ?? {}).find(id =>
  id.startsWith('camera.') && hass.entities?.[id]?.platform === 'blink_security') ?? 'camera.';

// Live view wakes the camera and drains batteries, so it needs a tap and ends by itself.
const LIVE_MS = 120000;

class BlinkTalk extends HTMLElement {
  static getStubConfig(hass) { return {entity: blinkCamera(hass)}; }
  static getConfigForm() {
    return {schema: [
      {name: 'entity', required: true, selector: {entity: {domain: 'camera', integration: 'blink_security'}}},
      {name: 'video', default: true, selector: {boolean: {}}},
    ]};
  }
  set hass(hass) {
    this._hass = hass;
    if (this.video) this.video.hass = hass;
  }
  get hass() { return this._hass; }
  getCardSize() { return this.config?.video === false ? 1 : 5; }
  async show(live) {
    clearTimeout(this.timer);
    this.live = live;
    this.label();
    if (live) this.timer = setTimeout(() => this.expire(), LIVE_MS);
    // Home Assistant's own camera card, so playback works as elsewhere.
    const config = this.config;
    const helpers = await window.loadCardHelpers?.();
    if (!helpers || this.config !== config || this.live !== live) return;
    const card = {type: 'picture-entity', entity: this.entity, show_state: false, camera_view: live ? 'live' : 'auto'};
    // The usual tap opens a dialog that starts live view, so not on the still picture.
    if (!live) card.tap_action = card.hold_action = card.double_tap_action = {action: 'none'};
    this.video = helpers.createCardElement(card);
    this.video.hass = this._hass;
    this.querySelector('.video').replaceChildren(this.video);
  }
  expire() {
    if (this.press) this.timer = setTimeout(() => this.expire(), 5000);
    else this.show(false);
  }
  // Without its own video the card is only a talk button.
  get ready() { return this.live || this.config.video === false; }
  label(message) {
    this.button.textContent = message ?? (this.ready ? 'Hold to talk' : 'Start live view');
    this.end.hidden = !this.live;
  }
  setConfig(config) {
    if (!config.entity?.startsWith('camera.')) throw Error('Specify a Blink camera entity');
    this.stop();
    this.config = config;
    this.entity = config.entity;
    clearTimeout(this.timer);
    this.video = null;
    this.live = false;
    const make = (tag, className, style, ...children) => {
      const element = document.createElement(tag);
      element.className = className;
      element.style.cssText = style;
      element.append(...children);
      return element;
    };
    const style = 'padding:1em;font:inherit;font-weight:500;cursor:pointer;border:0;touch-action:none;user-select:none;-webkit-user-select:none;';
    this.button = make('button', 'talk', `${style}flex:1;color:var(--text-primary-color,#fff);background:var(--primary-color,#03a9f4)`);
    this.end = make('button', 'end', `${style}color:var(--primary-text-color);background:var(--secondary-background-color,#ddd)`, 'Stop video');
    this.replaceChildren(make('ha-card', '', '', make('div', 'video', ''), make('div', '', 'display:flex', this.button, this.end)));
    this.end.onclick = () => { this.stop(); this.show(false); };
    this.querySelector('.video').onclick = () => { if (!this.live) this.show(true); };
    this.button.onclick = () => { if (!this.ready) this.show(true); };
    if (config.video === false) this.label();
    else this.show(false);
    this.button.onpointerdown = e => {
      if (e.button !== 0 || this.press || !this.ready) return;
      this.button.setPointerCapture(e.pointerId);
      this.start();
    };
    this.button.onpointerup = this.button.onpointercancel = this.button.onlostpointercapture = () => this.stop();
    this.button.oncontextmenu = e => e.preventDefault();
  }
  connectedCallback() { document.addEventListener('visibilitychange', this.hide ??= () => { if (document.hidden && this.live) this.show(false); }); }
  disconnectedCallback() {
    this.stop();
    document.removeEventListener('visibilitychange', this.hide);
    if (this.live) this.show(false);
  }
  async start() {
    if (!this.hass?.user?.is_admin) { this.button.textContent = 'Administrator only'; return; }
    const connection = this.hass.connection;
    const p = this.press = {end: () => this.stop()};
    this.button.textContent = 'Connecting…';
    window.addEventListener('blur', p.end);
    document.addEventListener('visibilitychange', p.end);
    p.timer = setTimeout(p.end, 29000);
    try {
      if (!navigator.mediaDevices) throw Error('Open Home Assistant over HTTPS to use the microphone');
      const ctx = p.ctx = new AudioContext({sampleRate: 16000});
      if (ctx.sampleRate !== 16000) throw Error('16 kHz capture unavailable');
      await ctx.resume();
      if (this.press !== p) return;
      const mic = await navigator.mediaDevices.getUserMedia({audio: {channelCount: 1, echoCancellation: true}});
      if (this.press !== p) { mic.getTracks().forEach(t => t.stop()); return; }
      p.mic = mic;
      mic.getTracks()[0].onended = p.end;
      let handler;
      // Never resubscribe: a reconnect must not reopen the microphone path.
      const unsub = await connection.subscribeMessage(event => {
        if (event.handler) handler = event.handler;
        if (event.ended && this.press === p) this.stop('Talk ended');
      }, {type: 'blink_security/talk', entity_id: this.entity}, {resubscribe: false});
      if (this.press !== p) { unsub().catch(() => {}); return; }
      p.unsub = unsub;
      const node = p.node = ctx.createScriptProcessor(1024, 1, 1);
      node.onaudioprocess = e => {
        if (this.press !== p || !handler) return;
        const socket = connection.socket;
        if (!socket || socket.bufferedAmount > 6 * 2049) { this.stop('Connection too slow'); return; }
        // First byte selects the server handler; PCM is little-endian s16.
        const bytes = new Uint8Array(2049);
        const view = new DataView(bytes.buffer);
        bytes[0] = handler;
        e.inputBuffer.getChannelData(0).forEach((v, i) =>
          view.setInt16(1 + 2 * i, Math.max(-1, Math.min(1, v)) * 32767, true));
        socket.send(bytes);
      };
      ctx.createMediaStreamSource(mic).connect(node).connect(ctx.destination);
      this.button.textContent = 'Talking — release to stop';
    } catch (err) {
      if (this.press === p) this.stop(err.message || 'Microphone unavailable');
    }
  }
  stop(message) {
    const p = this.press;
    if (!p) return;
    this.press = null;
    clearTimeout(p.timer);
    window.removeEventListener('blur', p.end);
    document.removeEventListener('visibilitychange', p.end);
    p.mic?.getTracks().forEach(t => t.stop());
    p.node?.disconnect();
    p.ctx?.close();
    p.unsub?.().catch(() => {});
    this.label(message);
  }
}
// The file may also have been added by hand as a dashboard resource.
if (!customElements.get('blink-talk')) {
  customElements.define('blink-talk', BlinkTalk);
  (window.customCards ??= []).push({type: 'blink-talk', name: 'Blink live view and talk', description: 'Live video with a hold-to-talk button'});
}
