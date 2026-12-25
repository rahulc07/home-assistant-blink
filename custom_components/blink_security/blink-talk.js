// Lovelace module, served by the integration at /blink_security/blink-talk.js.
const blinkCamera = hass => Object.keys(hass?.states ?? {}).find(id =>
  id.startsWith('camera.') && hass.entities?.[id]?.platform === 'blink_security') ?? 'camera.';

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
  async showVideo() {
    // Home Assistant's own live camera card, so playback works as elsewhere.
    const config = this.config;
    const helpers = await window.loadCardHelpers?.();
    if (!helpers || this.config !== config) return;
    this.video = helpers.createCardElement({type: 'picture-entity', entity: this.entity, camera_view: 'live', show_state: false});
    this.video.hass = this._hass;
    this.querySelector('.video').replaceChildren(this.video);
  }
  setConfig(config) {
    if (!config.entity?.startsWith('camera.')) throw Error('Specify a Blink camera entity');
    this.stop();
    this.config = config;
    this.entity = config.entity;
    this.video = null;
    this.innerHTML = `<ha-card><div class="video"></div><button style="padding:1em;width:100%;font:inherit;font-weight:500;cursor:pointer;border:0;color:var(--text-primary-color,#fff);background:var(--primary-color,#03a9f4);touch-action:none;user-select:none;-webkit-user-select:none">Hold to talk</button></ha-card>`;
    if (config.video !== false) this.showVideo();
    this.button = this.querySelector('button');
    this.button.onpointerdown = e => {
      if (e.button !== 0 || this.press) return;
      this.button.setPointerCapture(e.pointerId);
      this.start();
    };
    this.button.onpointerup = this.button.onpointercancel = this.button.onlostpointercapture = () => this.stop();
    this.button.oncontextmenu = e => e.preventDefault();
  }
  disconnectedCallback() { this.stop(); }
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
  stop(message = 'Hold to talk') {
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
    this.button.textContent = message;
  }
}
// The file may also have been added by hand as a dashboard resource.
if (!customElements.get('blink-talk')) {
  customElements.define('blink-talk', BlinkTalk);
  (window.customCards ??= []).push({type: 'blink-talk', name: 'Blink live view and talk', description: 'Live video with a hold-to-talk button'});
}
