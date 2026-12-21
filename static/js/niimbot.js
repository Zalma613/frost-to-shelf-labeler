// Niimbot B1 – Web Bluetooth kliens (Chrome Androidon, Bluefy iOS-en).
// Ugyanaz a csomagprotokoll, mint a szerver app/printer.py moduljában.

const SERVICE = "e7810a71-73ae-499d-8c15-faa9aef0c3f2";
const CHAR = "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f";

const Cmd = {
  START_PRINT: 0x01, START_PAGE_PRINT: 0x03, SET_DIMENSION: 0x13, SET_DENSITY: 0x21,
  SET_LABEL_TYPE: 0x23, PRINT_STATUS: 0xa3, IMAGE_ROW: 0x85, END_PAGE: 0xe3, END_PRINT: 0xf3,
  HEARTBEAT: 0xdc, ERROR: 0xdb,
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function packet(cmd, data = []) {
  const d = Uint8Array.from(data);
  let chk = cmd ^ d.length;
  for (const b of d) chk ^= b;
  const p = new Uint8Array(d.length + 7);
  p.set([0x55, 0x55, cmd, d.length]); p.set(d, 4);
  p.set([chk & 0xff, 0xaa, 0xaa], 4 + d.length);
  return p;
}
const u16 = (n) => [(n >> 8) & 0xff, n & 0xff];

export class NiimbotBle extends EventTarget {
  constructor() {
    super();
    this.device = null; this.char = null; this.buf = [];
    this.waiters = []; this.busy = false; this.hb = null;
  }

  namePrefix = "B1";

  get supported() { return !!navigator.bluetooth; }
  get connected() { return !!(this.device && this.device.gatt.connected && this.char); }

  _emit() { this.dispatchEvent(new Event("change")); }

  /** Eszközválasztóval csatlakozik (felhasználói koppintásból kell hívni). */
  async connect() {
    if (!this.supported) {
      throw new Error("Ez a böngésző nem támogatja a Web Bluetooth-t. Androidon Chrome, iPhone-on Bluefy kell, HTTPS-en vagy localhoston.");
    }
    const device = await navigator.bluetooth.requestDevice({
      filters: [{ namePrefix: this.namePrefix || "B1" }, { services: [SERVICE] }],
      optionalServices: [SERVICE],
    });
    await this._attach(device);
    try { localStorage.setItem(DEVICE_KEY, device.id); } catch { /* privát mód */ }
  }

  /** Eszközválasztó nélküli újracsatlakozás a már ismert nyomtatóhoz. */
  async reconnect() {
    if (this.connected) return true;
    let device = this.device;
    if (!device && navigator.bluetooth?.getDevices) {
      // csak a korábban kiválasztott, elmentett azonosítójú nyomtatóhoz csatlakozunk
      let saved = null;
      try { saved = localStorage.getItem(DEVICE_KEY); } catch { /* privát mód */ }
      if (!saved) return false;
      const list = await navigator.bluetooth.getDevices();
      device = list.find((d) => d.id === saved) || null;
    }
    if (!device) return false;
    try { await this._attach(device); return true; } catch { return false; }
  }

  async _attach(device) {
    // a kezelőket eszközönként/karakterisztikánként egyszer regisztráljuk (újracsatlakozáskor előbb levesszük)
    if (this.device && this._onDisc) this.device.removeEventListener("gattserverdisconnected", this._onDisc);
    if (this.char && this._onVal) this.char.removeEventListener("characteristicvaluechanged", this._onVal);
    this.device = device;
    this._onDisc = () => { this.char = null; clearInterval(this.hb); this._emit(); };
    this._onVal = (e) => {
      const v = e.target.value;
      this._feed(new Uint8Array(v.buffer, v.byteOffset, v.byteLength));
    };
    device.addEventListener("gattserverdisconnected", this._onDisc);
    const server = await device.gatt.connect();
    const svc = await server.getPrimaryService(SERVICE);
    this.char = await svc.getCharacteristic(CHAR);
    await this.char.startNotifications();
    this.char.addEventListener("characteristicvaluechanged", this._onVal);
    clearInterval(this.hb);
    this.hb = setInterval(() => {
      if (this.connected && !this.busy) this._write(packet(Cmd.HEARTBEAT, [1])).catch(() => {});
    }, 10000);
    this._emit();
  }

  disconnect() {
    clearInterval(this.hb);
    if (this.device?.gatt.connected) this.device.gatt.disconnect();
    this.char = null; this._emit();
  }

  _feed(bytes) {
    this.buf.push(...bytes);
    for (;;) {
      let i = -1;
      for (let k = 0; k < this.buf.length - 1; k++) if (this.buf[k] === 0x55 && this.buf[k + 1] === 0x55) { i = k; break; }
      if (i < 0) { this.buf = this.buf.slice(-1); return; }
      if (i) this.buf = this.buf.slice(i);
      if (this.buf.length < 4) return;
      const len = this.buf[3], total = len + 7;
      if (this.buf.length < total) return;
      const pkt = this.buf.slice(0, total);
      this.buf = this.buf.slice(total);
      if (pkt[total - 2] !== 0xaa || pkt[total - 1] !== 0xaa) continue;
      const cmd = pkt[2], data = pkt.slice(4, 4 + len);
      for (const w of [...this.waiters]) {
        if (cmd === Cmd.ERROR || w.codes.includes(cmd)) {
          this.waiters.splice(this.waiters.indexOf(w), 1);
          clearTimeout(w.timer);
          if (cmd === Cmd.ERROR) w.reject(new Error(`Nyomtatóhiba (kód: ${data[0] ?? "?"}). Van címke, zárva a fedél?`));
          else w.resolve(data);
          break;
        }
      }
    }
  }

  async _write(bytes) {
    if (!this.char) throw new Error("A nyomtató nincs csatlakoztatva.");
    if (this.char.writeValueWithoutResponse) await this.char.writeValueWithoutResponse(bytes);
    else await this.char.writeValue(bytes);
  }

  _transceive(cmd, data, offset = 1, timeout = 3000) {
    const codes = [(cmd + offset) & 0xff];
    return new Promise((resolve, reject) => {
      const w = { codes, resolve, reject };
      w.timer = setTimeout(() => {
        this.waiters.splice(this.waiters.indexOf(w), 1);
        reject(new Error(`A nyomtató nem válaszolt (0x${cmd.toString(16)}).`));
      }, timeout);
      this.waiters.push(w);
      this._write(packet(cmd, data)).catch((e) => { clearTimeout(w.timer); reject(e); });
    });
  }

  /** bitmap: {width, height, rows:Uint8Array[]} (1 = fekete). */
  async print(bitmap, quantity = 1, density = 3, onProgress = () => {}) {
    if (!this.connected) throw new Error("A nyomtató nincs csatlakoztatva.");
    if (this.busy) throw new Error("Már folyamatban van egy nyomtatás.");
    this.busy = true;
    const q = Math.max(1, Math.min(99, quantity | 0));
    try {
      await this._transceive(Cmd.SET_DENSITY, [Math.max(1, Math.min(5, density | 0))], 16);
      await this._transceive(Cmd.SET_LABEL_TYPE, [1], 16);
      await this._transceive(Cmd.START_PRINT, [...u16(q), 0, 0, 0, 0, 0]);
      await this._transceive(Cmd.START_PAGE_PRINT, [1]);
      await this._transceive(Cmd.SET_DIMENSION, [...u16(bitmap.height), ...u16(bitmap.width), ...u16(q)]);
      for (let y = 0; y < bitmap.rows.length; y++) {
        const r = bitmap.rows[y], n = r.length;
        const counts = [r.slice(0, n / 3 | 0), r.slice(n / 3 | 0, 2 * n / 3 | 0), r.slice(2 * n / 3 | 0)]
          .map((p) => Math.min(255, p.reduce((a, b) => a + popcnt(b), 0)));
        await this._write(packet(Cmd.IMAGE_ROW, [...u16(y), ...counts, 1, ...r]));
        if (y % 4 === 3) await sleep(10);
        if (y % 20 === 0) onProgress(y / bitmap.rows.length * 0.7);
      }
      await this._transceive(Cmd.END_PAGE, [1]);
      // a nyomtatás csak akkor sikeres, ha a nyomtató igazolja a kész oldalakat
      const deadline = Date.now() + 15000 + 4000 * q;
      let page = 0;
      while (Date.now() < deadline) {
        try {
          const st = await this._transceive(Cmd.PRINT_STATUS, [1], 16, 1500);
          page = (st[0] << 8) | st[1];
          onProgress(0.7 + 0.3 * Math.min(1, page / q));
          if (page >= q) break;
        } catch { /* nincs státusz – várunk tovább */ }
        await sleep(300);
      }
      // hiba esetén is lezárjuk a nyomtatót (END_PRINT), és csak utána dobjuk az eredeti hibát
      const failure = page < q ? new Error(`A nyomtató nem igazolta a nyomtatást (${page}/${q} kész). Van címke, zárva a fedél?`) : null;
      let ended = false;
      for (let i = 0; i < (failure ? 3 : 20) && !ended; i++) {
        try { const r = await this._transceive(Cmd.END_PRINT, [1], 1, failure ? 500 : 1000); ended = !!r[0]; } catch { /* újra */ }
        if (!ended) await sleep(failure ? 100 : 200);
      }
      if (failure) throw failure;
      if (!ended) throw new Error("A nyomtatás lezárása nem sikerült. Ellenőrizd a nyomtatót.");
      onProgress(1);
    } finally {
      this.busy = false;
    }
  }
}

const DEVICE_KEY = "niimbotDeviceId";

function popcnt(b) { let c = 0; while (b) { c += b & 1; b >>= 1; } return c; }
