// Lovelace module, served by the integration at /blink_security/blink-zones.js.
class BlinkZones extends HTMLElement {
  static getStubConfig(hass) {
    return {entity: Object.keys(hass?.states ?? {}).find(id =>
      id.startsWith('camera.') && hass.entities?.[id]?.platform === 'blink_security') ?? 'camera.'};
  }
  static getConfigForm() {
    return {schema: [{name: 'entity', required: true, selector: {entity: {domain: 'camera', integration: 'blink_security'}}}]};
  }
  setConfig(config) {
    if (!config.entity?.startsWith('camera.')) throw Error('Specify a Blink camera entity');
    this.entity = config.entity;
    this.innerHTML = `<ha-card header="Motion zones"><div style="padding:0 16px 16px">
      <div class="view" style="position:relative;touch-action:none;user-select:none">
        <img alt="" draggable="false" style="width:100%;display:block">
        <div class="grid" style="position:absolute;inset:0;display:grid"></div>
      </div>
      <p class="note">Load the zones, then drag to switch areas on or off. Shaded areas are ignored.</p>
      <button class="load">Load</button> <button class="save" disabled>Save</button>
    </div></ha-card>`;
    this.grid = this.querySelector('.grid');
    this.note = this.querySelector('.note');
    this.loadButton = this.querySelector('.load');
    this.saveButton = this.querySelector('.save');
    this.loadButton.onclick = () => this.request();
    this.saveButton.onclick = () => this.request(this.mask);
    this.grid.onpointerdown = e => { this.paint = null; this.touch(e); };
    this.grid.onpointermove = e => { if (e.buttons) this.touch(e); };
  }
  touch(e) {
    // Cards live in shadow roots, which document.elementFromPoint cannot see.
    const cell = this.grid.getRootNode().elementFromPoint(e.clientX, e.clientY);
    const index = this.cells?.indexOf(cell) ?? -1;
    if (index < 0 || this.busy) return;
    // The first cell decides whether this drag switches areas on or off.
    if (this.paint === null) this.paint = this.mask[index] ? 0 : 1;
    this.mask[index] = this.paint;
    this.shade(index);
    this.saveButton.disabled = false;
  }
  shade(i) { this.cells[i].style.background = this.mask[i] ? 'transparent' : 'rgba(0,0,0,.65)'; }
  async request(mask) {
    if (this.busy) return;
    this.busy = this.loadButton.disabled = this.saveButton.disabled = true;
    this.note.textContent = mask ? 'Saving…' : 'Loading…';
    try {
      const zones = await this.hass.callWS({type: 'blink_security/zones', entity_id: this.entity, ...(mask && {mask})});
      const picture = this.hass.states[this.entity]?.attributes.entity_picture;
      if (picture) this.querySelector('img').src = picture;
      this.mask = zones.mask;
      this.grid.style.gridTemplate = `repeat(${zones.rows}, 1fr) / repeat(${zones.columns}, 1fr)`;
      this.cells = zones.mask.map(() => {
        const cell = document.createElement('div');
        cell.style.outline = '1px solid rgba(255,255,255,.25)';
        return cell;
      });
      this.grid.replaceChildren(...this.cells);
      this.cells.forEach((_, i) => this.shade(i));
      this.note.textContent = mask ? 'Saved. Check the zones in the Blink app too.' : 'Drag to switch areas on or off. Shaded areas are ignored.';
    } catch (err) {
      this.note.textContent = err.message || 'Zones unavailable';
      this.saveButton.disabled = !mask;
    } finally {
      this.busy = this.loadButton.disabled = false;
    }
  }
}
if (!customElements.get('blink-zones')) {
  customElements.define('blink-zones', BlinkZones);
  (window.customCards ??= []).push({type: 'blink-zones', name: 'Blink motion zones', description: 'Choose which areas of the picture detect motion'});
}
