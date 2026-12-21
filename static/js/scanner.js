// Kamerás vonalkód-olvasás. Olvasó: a böngésző beépített BarcodeDetector-a (Chrome Android), ha az nincs (iPhone, Windows),
// a helyben tárolt html5-qrcode könyvtár; mindkettőt a saját kivágó/nagyító hurok táplálja. Nincs CDN, internet nélkül is működik.

const FORMATS = ["ean_13", "ean_8", "code_128", "upc_a", "upc_e", "itf", "code_39", "data_matrix", "qr_code"];
const H5_URL = "/static/vendor/html5-qrcode.min.js";

let overlay, video, stream, rafId, h5, resolveFn;

function ensureOverlay() {
  if (overlay) return;
  overlay = document.createElement("div");
  overlay.className = "scan-overlay hidden";
  overlay.innerHTML = `
    <div class="scan-box">
      <div class="scan-view"><video playsinline muted></video><div id="h5reader"></div><div class="scan-line"></div></div>
      <p class="scan-hint">Tartsd a vonalkódot a kamera elé, a nagyítást az app végzi</p>
      <button type="button" class="btn btn-ghost scan-cancel">Mégse</button>
    </div>`;
  document.body.appendChild(overlay);
  video = overlay.querySelector("video");
  overlay.querySelector(".scan-cancel").addEventListener("click", () => finish(null));
}

function loadScript(src) {
  return new Promise((res, rej) => {
    if ([...document.scripts].some((s) => s.src === src)) return res();
    const s = document.createElement("script");
    s.src = src; s.onload = res; s.onerror = () => rej(new Error("A vonalkód-olvasó könyvtár nem tölthető be ."));
    document.head.appendChild(s);
  });
}

async function stop() {
  cancelAnimationFrame(rafId);
  if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
  if (video) video.srcObject = null;
}

async function finish(value) {
  await stop();
  overlay.classList.add("hidden");
  if (value && navigator.vibrate) navigator.vibrate(80);
  const r = resolveFn; resolveFn = null;
  if (r) r(value);
}

// --- Saját olvasóhurok: a kamera képkockáit a háttérben többféle kivágással és nagyítással próbálja megfejteni ---
// (a böngészők beépített olvasói és a tartalék könyvtár is csak a teljes képet nézik, ezért az apró vagy távoli kód kimarad)
// Kivágások: [középpont x, y, a kép szélességének hányada]
const CROPS = [
  [0.5, 0.5, 1],                                                                       // egész kép
  [0.5, 0.5, 0.6], [0.3, 0.3, 0.6], [0.7, 0.3, 0.6], [0.3, 0.7, 0.6], [0.7, 0.7, 0.6],  // közepe és a négy sarok
  [0.5, 0.5, 0.4], [0.25, 0.25, 0.4], [0.5, 0.25, 0.4], [0.75, 0.25, 0.4], [0.25, 0.5, 0.4],
  [0.75, 0.5, 0.4], [0.25, 0.75, 0.4], [0.5, 0.75, 0.4], [0.75, 0.75, 0.4],              // 3×3 rács, erősebb nagyítás
  [0.5, 0.5, 0.27],
];
const OUT_MIN = 1000, OUT_MAX = 1400;   // a kivágott kép szélessége feldolgozáskor (px)
let decoder = null;

async function makeDecoder() {
  if ("BarcodeDetector" in window) {
    const supported = await window.BarcodeDetector.getSupportedFormats();
    const det = new window.BarcodeDetector({ formats: FORMATS.filter((f) => supported.includes(f)) });
    return async (canvas) => { const r = await det.detect(canvas); return r.length ? r[0].rawValue : null; };
  }
  await loadScript(H5_URL);
  const F = window.Html5QrcodeSupportedFormats;
  h5 = h5 || new window.Html5Qrcode("h5reader", {
    formatsToSupport: [F.EAN_13, F.EAN_8, F.CODE_128, F.UPC_A, F.UPC_E, F.ITF, F.CODE_39, F.DATA_MATRIX, F.QR_CODE], verbose: false,
  });
  return async (canvas) => {
    const blob = await new Promise((res) => canvas.toBlob(res, "image/png"));
    try { return await h5.scanFile(new File([blob], "f.png", { type: "image/png" }), false); } catch { return null; }
  };
}

/** Egy képkockából (video vagy canvas) kivágja a megadott részt, a kívánt méretre állítva. */
function cropTo(src, sw, sh, [cx, cy, frac], work) {
  const cw = Math.round(sw * frac), ch = Math.round(sh * frac);
  const x = Math.max(0, Math.min(sw - cw, Math.round(sw * cx - cw / 2)));
  const y = Math.max(0, Math.min(sh - ch, Math.round(sh * cy - ch / 2)));
  const scale = Math.min(OUT_MAX, Math.max(OUT_MIN, cw)) / cw;
  work.width = Math.round(cw * scale); work.height = Math.round(ch * scale);
  const g = work.getContext("2d", { willReadFrequently: true });
  g.imageSmoothingEnabled = true; g.imageSmoothingQuality = "high";
  g.fillStyle = "#fff"; g.fillRect(0, 0, work.width, work.height);
  g.drawImage(src, x, y, cw, ch, 0, 0, work.width, work.height);
  return work;
}

/** Megkeresi a vonalkódszerű területet (sűrű, egy irányú élek), és visszaadja a kivágandó téglalapokat (forráskép-pixelben). */
function locateBarcodes(src, sw, sh) {
  const W = 480, H = Math.max(1, Math.round(W * sh / sw)), B = 8;
  const c = document.createElement("canvas"); c.width = W; c.height = H;
  const g = c.getContext("2d", { willReadFrequently: true });
  g.drawImage(src, 0, 0, sw, sh, 0, 0, W, H);
  const d = g.getImageData(0, 0, W, H).data;
  const lum = new Float32Array(W * H);
  for (let i = 0; i < W * H; i++) lum[i] = 0.299 * d[i * 4] + 0.587 * d[i * 4 + 1] + 0.114 * d[i * 4 + 2];
  const bw = Math.floor(W / B), bh = Math.floor(H / B);
  const gx = new Float32Array(bw * bh), gy = new Float32Array(bw * bh);
  for (let y = 1; y < bh * B - 1; y++) for (let x = 1; x < bw * B - 1; x++) {
    const i = y * W + x, k = Math.floor(y / B) * bw + Math.floor(x / B);
    gx[k] += Math.abs(lum[i + 1] - lum[i - 1]); gy[k] += Math.abs(lum[i + W] - lum[i - W]);
  }
  const out = [];
  for (const [a, b, rot] of [[gx, gy, false], [gy, gx, true]]) {
    const on = new Uint8Array(bw * bh);
    let max = 0;
    for (let k = 0; k < on.length; k++) max = Math.max(max, a[k] - b[k]);
    if (max < B * B * 12) continue;                                     // nincs elég kontraszt
    for (let k = 0; k < on.length; k++) on[k] = a[k] - b[k] > max * 0.3 && a[k] > 2 * b[k] ? 1 : 0;
    const seen = new Uint8Array(on.length);
    let best = null;
    for (let k0 = 0; k0 < on.length; k0++) {
      if (!on[k0] || seen[k0]) continue;
      const stack = [k0]; seen[k0] = 1;
      let x0 = 1e9, y0 = 1e9, x1 = -1, y1 = -1, n = 0;
      while (stack.length) {
        const k = stack.pop(), x = k % bw, y = (k - x) / bw; n++;
        x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y);
        for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) {   // 2 blokknyi hézagot áthidal
          const xx = x + dx, yy = y + dy;
          if (xx < 0 || yy < 0 || xx >= bw || yy >= bh) continue;
          const kk = yy * bw + xx;
          if (on[kk] && !seen[kk]) { seen[kk] = 1; stack.push(kk); }
        }
      }
      if (n >= 6 && (!best || n > best.n)) best = { n, x0, y0, x1, y1 };
    }
    if (best) {
      const fx = sw / (bw * B), fy = sh / (bh * B), pad = 0.5;
      const rx0 = Math.max(0, (best.x0 - pad) * B * fx), ry0 = Math.max(0, (best.y0 - pad) * B * fy);
      const rx1 = Math.min(sw, (best.x1 + 1 + pad) * B * fx), ry1 = Math.min(sh, (best.y1 + 1 + pad) * B * fy);
      const tight = refineRect(src, { x: rx0, y: ry0, w: rx1 - rx0, h: ry1 - ry0, rot, n: best.n });
      for (const bin of [true, false]) out.push({ ...tight, rot, bin, n: best.n - (bin ? 0 : 0.5) });
    }
  }
  return out.sort((p, q) => q.n - p.n);
}

/** A durva (blokkos) találatot pixelpontosra szűkíti: az élenergia-oszlopok és -sorok határai. */
function refineRect(src, r) {
  const w = Math.max(2, Math.round(r.w)), h = Math.max(2, Math.round(r.h));
  const c = document.createElement("canvas"); c.width = w; c.height = h;
  const g = c.getContext("2d", { willReadFrequently: true });
  g.drawImage(src, r.x, r.y, r.w, r.h, 0, 0, w, h);
  const d = g.getImageData(0, 0, w, h).data;
  const L = (x, y) => { const i = (y * w + x) * 4; return 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2]; };
  // Oszlopenergia: a függőleges élek (a vonalak) egy oszlopban egyirányúak, a zajé és a textúráé véletlenszerű, ezért
  // 12 soros sávonként az előjeles összeget vesszük (a zaj kioltja magát).
  // u = a vonalak sorrendje mentén, v = a vonalak hossza mentén (elforgatott kódnál x és y felcserélődik)
  const U = r.rot ? h : w, V = r.rot ? w : h;
  const Lu = (u, v) => (r.rot ? L(v, u) : L(u, v));
  const dd = (u, v) => Lu(u + 1, v) - Lu(u - 1, v);
  const ex = new Float32Array(U), ey = new Float32Array(V), S = 12;
  for (let u = 1; u < U - 1; u++) for (let v0 = 1; v0 < V - 1; v0 += S) {
    let acc = 0; for (let v = v0; v < Math.min(V - 1, v0 + S); v++) acc += dd(u, v);
    ex[u] += Math.abs(acc);
  }
  const mxE = Math.max(...ex);
  for (let v = 1; v < V - 1; v++) for (let u = 1; u < U - 1; u++) if (ex[u] > mxE * 0.25) ey[v] += Math.abs(dd(u, v));
  // a legnagyobb energiájú összefüggő csoport (a hézag > 5%): a fehér/szürke határ külön „vonalait” levágja
  const span = (a) => {
    const m = Math.max(...a), gap = Math.max(3, Math.round(a.length * 0.05));
    let groups = [], cur = null, last = -1e9;
    for (let i = 0; i < a.length; i++) {
      if (a[i] < m * 0.25) continue;
      if (!cur || i - last > gap) { cur = { lo: i, hi: i, e: 0 }; groups.push(cur); }
      cur.hi = i; cur.e += a[i]; last = i;
    }
    const best = groups.sort((p, q) => q.e - p.e)[0] || { lo: 0, hi: a.length - 1 };
    return [best.lo, best.hi];
  };
  const [u0, u1] = span(ex), [v0, v1] = span(ey);
  const [x0, x1, y0, y1] = r.rot ? [v0, v1, u0, u1] : [u0, u1, v0, v1];
  if (x1 - x0 < 8 || y1 - y0 < 4) return r;
  return { x: r.x + x0, y: r.y + y0, w: x1 - x0 + 1, h: y1 - y0 + 1 };
}
/** Otsu-küszöb: a szürke árnyalatok (0..255) hisztogramjából. */
function otsu(hist, total) {
  let sum = 0; for (let i = 0; i < 256; i++) sum += i * hist[i];
  let wB = 0, sB = 0, best = 0, thr = 128;
  for (let t = 0; t < 256; t++) {
    wB += hist[t]; if (!wB) continue;
    const wF = total - wB; if (!wF) break;
    sB += t * hist[t];
    const mB = sB / wB, mF = (sum - sB) / wF, v = wB * wF * (mB - mF) * (mB - mF);
    if (v > best) { best = v; thr = t; }
  }
  return thr;
}

/** A talált (szűk) téglalapot kivágja, ~1200 px szélesre nagyítja, opcionálisan fekete-fehérre küszöböli, és
 *  köré fehér nyugalmi zónát rak (az olvasó a kód körüli háttérre érzékeny, a fehér keret ezt kiküszöböli). */
function cropRect(src, r, work) {
  const lw = r.rot ? r.h : r.w, scale = Math.min(6, Math.max(1, 1000 / Math.max(1, lw)));
  const w = Math.max(2, Math.round(r.w * scale)), h = Math.max(2, Math.round(r.h * scale));
  const padL = Math.round((r.rot ? h : w) * 0.12), padT = Math.round((r.rot ? w : h) * 0.25);
  const tmp = document.createElement("canvas"); tmp.width = w; tmp.height = h;
  const tg = tmp.getContext("2d", { willReadFrequently: true });
  tg.imageSmoothingEnabled = true; tg.imageSmoothingQuality = "high";
  tg.drawImage(src, r.x, r.y, r.w, r.h, 0, 0, w, h);
  if (r.bin) {
    const img = tg.getImageData(0, 0, w, h), d = img.data, hist = new Uint32Array(256);
    for (let i = 0; i < d.length; i += 4) hist[Math.round(0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2])]++;
    const t = otsu(hist, w * h);
    for (let i = 0; i < d.length; i += 4) { const v = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2] > t ? 255 : 0; d[i] = d[i + 1] = d[i + 2] = v; d[i + 3] = 255; }
    tg.putImageData(img, 0, 0);
  }
  // fehér nyugalmi zóna köré; függőleges (elforgatott) kódnál a keret a forgatás után is a kód körül marad
  const ow = (r.rot ? h : w) + 2 * padL, oh = (r.rot ? w : h) + 2 * padT;
  work.width = ow; work.height = oh;
  const g = work.getContext("2d", { willReadFrequently: true });
  g.fillStyle = "#fff"; g.fillRect(0, 0, ow, oh);
  if (r.rot) { g.save(); g.translate(padL, padT); g.translate(h, 0); g.rotate(Math.PI / 2); g.drawImage(tmp, 0, 0); g.restore(); }
  else g.drawImage(tmp, padL, padT);
  return work;
}

/** Először a vonalkódszerű területet nagyítja ki, aztán a rögzített kivágásokat próbálja végig; az első találatot adja. */
async function decodeFrame(src, sw, sh, decode, alive = () => true) {
  const work = document.createElement("canvas");
  const tries = [];
  try { for (const r of locateBarcodes(src, sw, sh)) tries.push(() => cropRect(src, r, work)); } catch { /* marad a rács */ }
  for (const crop of CROPS) tries.push(() => cropTo(src, sw, sh, crop, work));
  for (const make of tries) {
    if (!alive()) return null;
    try { const t = await decode(make()); if (t) return t; } catch { /* következő kivágás */ }
    await new Promise((r) => setTimeout(r, 0));    // a felület ne akadjon
  }
  return null;
}

/** Tesztekhez: egy állóképet fejt meg ugyanazzal az eljárással, mint az élő kamera. */
export async function scanImageForTest(canvas) {
  ensureOverlay();
  decoder = decoder || await makeDecoder();
  return decodeFrame(canvas, canvas.width, canvas.height, decoder);
}

/** Folyamatos fókusz; ha a kamera hardveres nagyítást tud, a lépcsőit a háttérben végigjárja. */
function setupTrack() {
  const t = stream?.getVideoTracks()[0];
  if (!t?.getCapabilities) return null;
  const caps = t.getCapabilities();
  if (caps.focusMode?.includes?.("continuous")) t.applyConstraints({ advanced: [{ focusMode: "continuous" }] }).catch(() => {});
  if (!(caps.zoom && caps.zoom.max > caps.zoom.min)) return null;
  const { min, max } = caps.zoom;
  const steps = [1, 1.6, 2.5, 4].map((m) => Math.min(max, min * m)).filter((v, i, a) => a.indexOf(v) === i);
  let i = 0;
  return () => { i = (i + 1) % steps.length; t.applyConstraints({ advanced: [{ zoom: steps[i] }] }).catch(() => {}); };
}

async function getStream() {
  const base = { width: { ideal: 1920 }, height: { ideal: 1080 } };
  try { return await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" }, ...base }, audio: false }); }
  catch (e) {
    if (!/NotFound|Overconstrained/i.test(String(e?.name || e))) throw e;
    return navigator.mediaDevices.getUserMedia({ video: true, audio: false });   // nincs hátsó kamera: bármelyik jó
  }
}

async function startCamera() {
  video.style.display = "block";
  overlay.querySelector("#h5reader").style.display = "none";
  stream = await getStream();
  video.srcObject = stream;
  await video.play();
  decoder = decoder || await makeDecoder();
  const nextZoom = setupTrack();
  let miss = 0;
  const alive = () => !!resolveFn;
  const loop = async () => {
    while (alive()) {
      if (video.readyState >= 2 && video.videoWidth) {
        const t = await decodeFrame(video, video.videoWidth, video.videoHeight, decoder, alive);
        if (t) return finish(t);
        if (nextZoom && ++miss % 2 === 0) nextZoom();
      }
      await new Promise((r) => setTimeout(r, 120));
    }
  };
  loop();
}

/** Az olvasó hibái gyakran sima szövegek (nem Error): érthető magyar üzenetet adunk belőlük. */
function cameraError(e) {
  const raw = String(e?.message || e?.name || e || "");
  const name = String(e?.name || raw);
  let msg;
  if (/NotAllowed|Permission|denied/i.test(name + raw)) msg = "Nincs kamera-engedély. Engedélyezd a böngésző címsorában a kamerát, majd próbáld újra.";
  else if (/NotFound|no camera|Requested device/i.test(name + raw)) msg = "Nem találok kamerát ezen az eszközön. Írd be a vonalkódot kézzel, vagy használj kézi olvasót.";
  else if (/NotReadable|TrackStart|in use/i.test(name + raw)) msg = "A kamerát egy másik program használja. Zárd be, és próbáld újra.";
  else if (/könyvtár/.test(raw)) msg = raw;
  else msg = `A kamera nem indult el (${raw || "ismeretlen hiba"}). Írd be a vonalkódot kézzel.`;
  return new Error(msg);
}

/** Megnyitja a kamerát; a beolvasott kódot (vagy null-t) adja vissza. */
export async function scanBarcode() {
  ensureOverlay();
  if (!window.isSecureContext) {
    throw new Error("A kamerához HTTPS vagy localhost kell (lásd README).");
  }
  overlay.classList.remove("hidden");
  const p = new Promise((res) => { resolveFn = res; });
  try {
    await startCamera();
  } catch (e) {
    await finish(null);
    throw cameraError(e);
  }
  return p;
}
