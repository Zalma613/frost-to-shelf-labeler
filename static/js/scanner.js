// Kamerás vonalkód-olvasás. Olvasó: a böngésző beépített BarcodeDetector-a (Chrome Android), ha az nincs (iPhone, Windows),
// a helyben tárolt html5-qrcode könyvtár; mindkettőt a saját kivágó/nagyító hurok táplálja. Nincs CDN, internet nélkül is működik.

const FORMATS = ["ean_13", "ean_8", "code_128", "upc_a", "upc_e", "itf", "code_39", "data_matrix", "qr_code"];
import { readExpiry as localExpiry } from "./ocr.js";
const H5_URL = "/static/vendor/html5-qrcode.min.js";

const stats = { fps: 0, frames: 0, tries: 0, regions: 0, sharp: 0, mean: 0, err: "", mode: "", dec: "", size: "", enc: 0, rtt: 0, kb: 0, srv: 0 };
let paused = false, photoIn, msgEl, dbgEl;
let overlay, video, stream, rafId, h5, resolveFn, torchBtn, titleEl, lastFrame = null, lastDate = null, lastCands = null, lastDateCands = null;

function ensureOverlay() {
  if (overlay) return;
  overlay = document.createElement("div");
  overlay.className = "scan-overlay hidden";
  overlay.innerHTML = `
    <div class="scan-box">
      <div class="scan-title hidden"></div>
      <div class="scan-view"><video playsinline muted></video><div id="h5reader"></div><div class="scan-line"></div><div class="scan-ok"></div>
        <button type="button" class="scan-torch hidden" aria-label="Vaku">Vaku</button></div>
      <div class="scan-msg hidden"></div>
      <div class="scan-actions"><button type="button" class="btn btn-go scan-photo">Fotó</button>
        <button type="button" class="btn btn-ghost scan-cancel">Mégse</button></div>
      <input type="file" accept="image/*" capture="environment" class="hidden scan-file">
      <pre class="scan-debug hidden"></pre>
    </div>`;
  document.body.appendChild(overlay);
  video = overlay.querySelector("video");
  overlay.querySelector(".scan-cancel").addEventListener("click", () => finish(null));
  torchBtn = overlay.querySelector(".scan-torch");
  msgEl = overlay.querySelector(".scan-msg"); dbgEl = overlay.querySelector(".scan-debug");
  photoIn = overlay.querySelector(".scan-file");
  overlay.querySelector(".scan-photo").addEventListener("click", () => { paused = true; photoIn.value = ""; photoIn.click(); });
  photoIn.addEventListener("change", onPhoto);
  photoIn.addEventListener("cancel", () => { paused = false; });
  titleEl = overlay.querySelector(".scan-title");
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

let audioCtx = null;
/** Sípszó (Web Audio): a hangot a Beolvasás gombnyomásakor „ébresztjük fel”, különben az iPhone némán hagyja. */
function unlockAudio() {
  try { audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)(); audioCtx.resume?.(); } catch { /* nincs hang */ }
}
function beep() {
  if (!audioCtx) return;
  try {
    const o = audioCtx.createOscillator(), g = audioCtx.createGain();
    o.type = "sine"; o.frequency.value = 1100; g.gain.value = 0.25;
    o.connect(g); g.connect(audioCtx.destination); o.start(); o.stop(audioCtx.currentTime + 0.14);
  } catch { /* nincs hang */ }
}

async function finish(value) {
  const r = resolveFn; resolveFn = null;      // innentől nincs több olvasás
  if (value) {
    beep();
    if (navigator.vibrate) navigator.vibrate(80);            // iPhone-on (Safari/Brave) nincs rezgés: ott a hang és a zöld jelzés van
    const okEl = overlay.querySelector(".scan-ok");
    okEl.textContent = typeof value === "string" ? `✓ ${value.length > 24 ? value.slice(0, 22) + "…" : value}` : "✓";
    overlay.classList.add("ok");
    await new Promise((res) => setTimeout(res, 550));
    overlay.classList.remove("ok");
  }
  await stop();
  overlay.classList.add("hidden");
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
// a lejárat keresésekor váltakozva: egész kép, majd a közepe és a felső/alsó sáv nagyítva (az apró dátum így is kiolvasható)
const OCR_CROPS = [null, [0.5, 0.5, 0.6], [0.5, 0.3, 0.7], [0.5, 0.7, 0.7], [0.5, 0.5, 0.4]];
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

const DEG = Math.PI / 180;
/** Termékkód-szerű-e: a kartonok QR-kódja és a szöveges kódok (pontot, szóközt, perjelet tartalmaznak) nem kellenek. */
const plausible = (t) => /^[A-Za-z0-9\-_()\x1d]{4,}$/.test(String(t).trim());

/** Megkeresi a vonalkódszerű területeket: sűrű, egy irányba rendezett élek (nem kell, hogy vízszintesek legyenek).
 *  Minden találathoz megadja a körülvevő téglalapot és a vonalak dőlésszögét (radián). */
function locateBarcodes(src, sw, sh, minEn = 0.15, minCoh = 0.8, W = 640) {
  const H = Math.max(1, Math.round(W * sh / sw)), B = 8;
  const c = document.createElement("canvas"); c.width = W; c.height = H;
  const g = c.getContext("2d", { willReadFrequently: true });
  g.drawImage(src, 0, 0, sw, sh, 0, 0, W, H);
  const d = g.getImageData(0, 0, W, H).data;
  const lum = new Float32Array(W * H);
  for (let i = 0; i < W * H; i++) lum[i] = 0.299 * d[i * 4] + 0.587 * d[i * 4 + 1] + 0.114 * d[i * 4 + 2];
  const bw = Math.floor(W / B), bh = Math.floor(H / B), N = bw * bh;
  const jxx = new Float32Array(N), jyy = new Float32Array(N), jxy = new Float32Array(N);
  for (let y = 1; y < bh * B - 1; y++) for (let x = 1; x < bw * B - 1; x++) {
    const i = y * W + x, k = Math.floor(y / B) * bw + Math.floor(x / B);
    const gx = lum[i + 1] - lum[i - 1], gy = lum[i + W] - lum[i - W];
    jxx[k] += gx * gx; jyy[k] += gy * gy; jxy[k] += gx * gy;
  }
  const en = new Float32Array(N), coh = new Float32Array(N);
  let emax = 0;
  for (let k = 0; k < N; k++) {
    en[k] = jxx[k] + jyy[k];
    coh[k] = en[k] > 0 ? Math.hypot(jxx[k] - jyy[k], 2 * jxy[k]) / en[k] : 0;
    emax = Math.max(emax, en[k]);
  }
  if (emax < B * B * 200) return [];                                    // nincs elég kontraszt
  // Blokkonként a vonalak iránya: a függőleges-közeli (±40°) és a vízszintes-közeli osztályt külön vizsgáljuk, mert a szöveg-
  // sorok (vízszintes élek) különben összeolvadnak a függőleges vonalakkal. A dőlt kódok az első osztályba esnek.
  const ph = new Float32Array(N);
  for (let k = 0; k < N; k++) ph[k] = 0.5 * Math.atan2(2 * jxy[k], jxx[k] - jyy[k]);
  const fx = sw / (bw * B), fy = sh / (bh * B), out = [];
  for (const cls of ["v", "h"]) {
    const on = new Uint8Array(N);
    for (let k = 0; k < N; k++) {
      if (!(en[k] > emax * minEn && coh[k] > minCoh)) continue;
      const a = Math.abs(ph[k]) / DEG;
      on[k] = (cls === "v" ? a < 40 : a > 50) ? 1 : 0;
    }
    const seen = new Uint8Array(N), comps = [];
    for (let k0 = 0; k0 < N; k0++) {
      if (!on[k0] || seen[k0]) continue;
      const stack = [k0]; seen[k0] = 1;
      let x0 = 1e9, y0 = 1e9, x1 = -1, y1 = -1, n = 0, sxx = 0, syy = 0, sxy = 0, sc = 0;
      while (stack.length) {
        const k = stack.pop(), x = k % bw, y = (k - x) / bw; n++; sc += coh[k];
        x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y);
        sxx += jxx[k]; syy += jyy[k]; sxy += jxy[k];
        for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) {   // 2 blokknyi hézagot áthidal
          const xx = x + dx, yy = y + dy;
          if (xx < 0 || yy < 0 || xx >= bw || yy >= bh) continue;
          const kk = yy * bw + xx;
          if (on[kk] && !seen[kk]) { seen[kk] = 1; stack.push(kk); }
        }
      }
      const bwid = x1 + 1 - x0, bhei = y1 + 1 - y0;
      // egy vonalkód nem lehet az egész kép (szövegmező, táblázat): legfeljebb a kép fele, és legalább 6×2 blokk
      if (n >= 8 && Math.max(bwid, bhei) <= Math.max(bw, bh) * 0.7 && Math.min(bwid, bhei) >= 2) comps.push({ n, x0, y0, x1, y1, phi: 0.5 * Math.atan2(2 * sxy, sxx - syy), score: (sc / n) * (n / (bwid * bhei)) });
    }
    for (const q of comps.sort((p, q2) => q2.n - p.n).slice(0, 3)) {
      out.push({ x: q.x0 * B * fx, y: q.y0 * B * fy, w: (q.x1 + 1 - q.x0) * B * fx, h: (q.y1 + 1 - q.y0) * B * fy, phi: q.phi, score: q.score });
    }
  }
  return out;
}

/** A területet „kiegyenesíti”: úgy forgatja, hogy a vonalak függőlegesek legyenek (phi = a becsült dőlés, radián). */
function deskew(src, r, phi) {
  const cx = r.x + r.w / 2, cy = r.y + r.h / 2;
  const side = Math.min(1800, Math.ceil(Math.hypot(r.w, r.h) * 1.15));
  const c = document.createElement("canvas"); c.width = c.height = side;
  const g = c.getContext("2d", { willReadFrequently: true });
  g.fillStyle = "#fff"; g.fillRect(0, 0, side, side);
  g.imageSmoothingEnabled = true; g.imageSmoothingQuality = "high";
  g.translate(side / 2, side / 2); g.rotate(-phi); g.translate(-cx, -cy);
  g.drawImage(src, 0, 0);
  return c;
}

/** Dőlésszög-finomítás: kis felbontáson végigpróbál szögeket; ott a legélesebb a vonalak oszlopprofilja,
 *  ahol a kód valóban függőleges (a gradiens-alapú becslést a perspektíva és a képzaj eltéríti). */
function bestAngle(src, r, phi0) {
  const side0 = Math.ceil(Math.hypot(r.w, r.h) * 1.15), S = Math.min(520, side0), f = S / side0;
  const c = document.createElement("canvas"); c.width = c.height = S;
  const g = c.getContext("2d", { willReadFrequently: true });
  const cx = r.x + r.w / 2, cy = r.y + r.h / 2;
  const score = (phi) => {
    g.setTransform(1, 0, 0, 1, 0, 0); g.fillStyle = "#fff"; g.fillRect(0, 0, S, S);
    g.translate(S / 2, S / 2); g.scale(f, f); g.rotate(-phi); g.translate(-cx, -cy); g.drawImage(src, 0, 0);
    const d = g.getImageData(0, 0, S, S).data, col = new Float32Array(S);
    for (let y = 1; y < S - 1; y++) for (let x = 1; x < S - 1; x++) {
      const i = (y * S + x) * 4, a = d[i + 4] * 0.299 + d[i + 5] * 0.587 + d[i + 6] * 0.114, b = d[i - 4] * 0.299 + d[i - 3] * 0.587 + d[i - 2] * 0.114;
      col[x] += Math.abs(a - b);
    }
    let m = 0; for (const v of col) m += v; m /= S;
    let v = 0; for (const x of col) v += (x - m) * (x - m);
    return v;
  };
  let best = phi0, bs = -1;
  for (let dd = -9; dd <= 9; dd += 1.5) { const sc = score(phi0 + dd * DEG); if (sc > bs) { bs = sc; best = phi0 + dd * DEG; } }
  const c0 = best;
  for (let dd = -1.25; dd <= 1.25; dd += 0.5) { const sc = score(c0 + dd * DEG); if (sc > bs) { bs = sc; best = c0 + dd * DEG; } }
  return best;
}

/** A (kiegyenesített) képen pixelpontosra szűkíti a kódot: a vonalak oszlopenergiája adja a határokat. */
function refineRect(img) {
  const w = img.width, h = img.height;
  const d = img.getContext("2d", { willReadFrequently: true }).getImageData(0, 0, w, h).data;
  const L = (x, y) => { const i = (y * w + x) * 4; return 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2]; };
  // Oszlopenergia: a függőleges élek egy oszlopban egyirányúak, a zajé véletlenszerű → 12 soros sávonként előjeles összeg.
  const ex = new Float32Array(w), ey = new Float32Array(h), S = 12;
  for (let x = 1; x < w - 1; x++) for (let y0 = 1; y0 < h - 1; y0 += S) {
    let acc = 0; for (let y = y0; y < Math.min(h - 1, y0 + S); y++) acc += L(x + 1, y) - L(x - 1, y);
    ex[x] += Math.abs(acc);
  }
  // egyetlen nagyon erős oszlop (a címke vagy doboz széle) ne nyomja el a vonalakat: a felső értékeket levágjuk
  const sorted = Array.from(ex).filter((v) => v > 0).sort((p, q) => p - q);
  if (sorted.length) { const cap = sorted[Math.floor(sorted.length * 0.9)] * 1.5; for (let x = 0; x < w; x++) if (ex[x] > cap) ex[x] = cap; }
  const mxE = Math.max(...ex);
  if (mxE <= 0) return null;
  for (let y = 1; y < h - 1; y++) for (let x = 1; x < w - 1; x++) if (ex[x] > mxE * 0.25) ey[y] += Math.abs(L(x + 1, y) - L(x - 1, y));
  // Simított energia: a vonalak területén folyamatosan magas, a fehér/szürke határ egy-két oszlopos „vonala” viszont
  // elsimul. A legnagyobb összefüggő, küszöb feletti szakasz adja a kódot (kis hézagokat áthidal).
  const span = (a) => {
    const n = a.length, k = Math.max(3, Math.round(n * 0.04)), sm = new Float32Array(n);
    let acc = 0;
    for (let i = 0; i < n + k; i++) { if (i < n) acc += a[i]; if (i >= 2 * k + 1) acc -= a[i - 2 * k - 1]; if (i - k >= 0 && i - k < n) sm[i - k] = acc; }
    const m = Math.max(...sm), gap = Math.max(2, Math.round(n * 0.012));
    let bestRun = null, cur = null, last = -1e9;
    for (let i = 0; i < n; i++) {
      if (sm[i] < m * 0.3) continue;
      if (!cur || i - last > gap) { cur = { lo: i, hi: i, e: 0 }; if (!bestRun) bestRun = cur; }
      cur.hi = i; cur.e += sm[i]; last = i;
      if (cur.e > bestRun.e) bestRun = cur;
    }
    if (!bestRun) return null;
    // a simítás kiszélesíti a szakaszt: pontosítás az eredeti energiára (az első/utolsó valódi vonalig)
    let lo = bestRun.lo, hi = bestRun.hi;
    const thr = Math.max(...a.slice(lo, hi + 1)) * 0.2;
    while (lo < hi && a[lo] < thr) lo++;
    while (hi > lo && a[hi] < thr) hi--;
    return [lo, hi];
  };
  const sx = span(ex), sy = span(ey);
  if (!sx || !sy || sx[1] - sx[0] < 20 || sy[1] - sy[0] < 8) return null;
  return { x: sx[0], y: sy[0], w: sx[1] - sx[0] + 1, h: sy[1] - sy[0] + 1 };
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

/** A szűk téglalapot kivágja, ~1000 px szélesre nagyítja, opcionálisan fekete-fehérre küszöböli, és köré fehér
 *  nyugalmi zónát rak (az olvasó a kód körüli háttérre érzékeny, a fehér keret ezt kiküszöböli). */
function cropRect(src, r, work, bin) {
  const scale = Math.min(6, Math.max(1, 1000 / Math.max(1, r.w)));
  const w = Math.max(2, Math.round(r.w * scale)), h = Math.max(2, Math.round(r.h * scale));
  const padL = Math.round(w * 0.12), padT = Math.round(h * 0.25);
  const tmp = document.createElement("canvas"); tmp.width = w; tmp.height = h;
  const tg = tmp.getContext("2d", { willReadFrequently: true });
  tg.imageSmoothingEnabled = true; tg.imageSmoothingQuality = "high";
  tg.drawImage(src, r.x, r.y, r.w, r.h, 0, 0, w, h);
  if (bin) {
    const img = tg.getImageData(0, 0, w, h), d = img.data, hist = new Uint32Array(256);
    for (let i = 0; i < d.length; i += 4) hist[Math.round(0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2])]++;
    const t = otsu(hist, w * h);
    for (let i = 0; i < d.length; i += 4) { const v = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2] > t ? 255 : 0; d[i] = d[i + 1] = d[i + 2] = v; d[i + 3] = 255; }
    tg.putImageData(img, 0, 0);
  }
  work.width = w + 2 * padL; work.height = h + 2 * padT;
  const g = work.getContext("2d", { willReadFrequently: true });
  g.fillStyle = "#fff"; g.fillRect(0, 0, work.width, work.height);
  g.drawImage(tmp, padL, padT);
  return work;
}

/** Először a vonalkódszerű területeket egyenesíti ki és nagyítja (a becsült dőlésszöggel és kissé eltérő szögekkel is),
 *  aztán a rögzített kivágásokat próbálja végig; az első találatot adja. */
async function decodeFrame(src, sw, sh, decode, alive = () => true, budget = 3500) {
  const work = document.createElement("canvas");
  const tries = [];
  let regions = [];
  try {   // két felbontáson és háromféle szigorúsággal keres: a nagy felbontás a kis, távoli kódot, a durva a nagyot találja meg
    const hi = Math.min(1600, sw);
    regions = [...locateBarcodes(src, sw, sh), ...locateBarcodes(src, sw, sh, 0.1, 0.75, hi), ...locateBarcodes(src, sw, sh, 0.05, 0.7, hi),
               ...locateBarcodes(src, sw, sh, 0.06, 0.6)];
  } catch { /* marad a rács */ }
  // Minden területhez szögsor: a finomított dőlés körül sűrűn (a kód életlenül csak ~±1°-os ablakban olvasható),
  // vízszintes vonalaknál 180°-os fordítással is. Először a fekete-fehér, utána a szürkeárnyalatos változatok.
  // a közel azonos területeket egynek vesszük (a különböző felbontású keresések ugyanazt találhatják)
  const uniq = [];
  for (const r of regions) {
    const dup = uniq.some((q) => { const ix = Math.max(0, Math.min(q.x + q.w, r.x + r.w) - Math.max(q.x, r.x)), iy = Math.max(0, Math.min(q.y + q.h, r.y + r.h) - Math.max(q.y, r.y));
      return ix * iy > 0.6 * Math.min(q.w * q.h, r.w * r.h); });
    if (!dup) uniq.push(r);
  }
  // a vonalkódhoz leginkább hasonló (1,3–7 oldalarányú, nem túl kicsi) területek kerülnek előre
  const likeness = (r) => { const ar = Math.max(r.w, r.h) / Math.max(1, Math.min(r.w, r.h)); return (ar >= 1.3 && ar <= 7 ? 0 : 1) * 10 - (r.score || 0); };
  uniq.sort((p, q) => likeness(p) - likeness(q));
  const perRegion = uniq.slice(0, 8).map((r) => {
    const out = [];
    const mk = (pf) => { const pad = Math.max(r.w, r.h) * pf; return { x: Math.max(0, r.x - pad), y: Math.max(0, r.y - pad), w: Math.min(sw, r.w + 2 * pad), h: Math.min(sh, r.h + 2 * pad) }; };
    const bigs = [mk(0.15), mk(0.5)];       // szűk (a szomszédos QR/szöveg nélkül) és tág (ha a kód szélesebb a talált résznél)
    let phi = r.phi;
    try { phi = bestAngle(src, bigs[0], r.phi); } catch { /* marad a becslés */ }
    const angs = [[phi, 0], [phi, Math.PI]];
    for (const dd of [0.5, -0.5, 1, -1, 1.5, -1.5, 2, -2, 3, -3, 5, -5]) angs.push([phi + dd * DEG, 0]);
    if (Math.abs(phi - r.phi) > 1.5 * DEG) for (const dd of [0, 1, -1]) angs.push([r.phi + dd * DEG, 0]);
    for (const [ph, dp] of angs) for (const big of bigs) out.push({ big, ang: ph + dp, r });
    return out;
  });
  // szögszint szerint sorban: előbb minden terület a legvalószínűbb szöggel, aztán a következő szögekkel (így nem ragad egy területnél)
  const specs = [];
  for (const group of [perRegion.slice(0, 3), perRegion.slice(3)]) {
    for (let i = 0; i < 40; i++) for (const list of group) for (let j = 0; j < 2; j++) if (list[i * 2 + j]) specs.push(list[i * 2 + j]);
  }
  for (const gray of [false, true]) {
    for (const sp of specs) {
      tries.push(() => {
        const dsk = deskew(src, sp.big, sp.ang);
        const rects = [];
        const t = refineRect(dsk);
        if (t) {
          const px = Math.round(t.w * 0.05);                   // az első/utolsó vonal ne vágódjon le: kissé szélesebb változat is
          rects.push(t, { x: Math.max(0, t.x - px), y: t.y, w: Math.min(dsk.width - Math.max(0, t.x - px), t.w + 2 * px), h: t.h });
        }
        {   // maga a megtalált terület (a finomítás néha mellé fog: címke széle, szomszédos szöveg) – a forgatás középpontjából számolva
          const r = sp.r, b = sp.big, dx = r.x + r.w / 2 - (b.x + b.w / 2), dy = r.y + r.h / 2 - (b.y + b.h / 2);
          const c = Math.cos(-sp.ang), sn = Math.sin(-sp.ang);
          const cx = dsk.width / 2 + dx * c - dy * sn, cy = dsk.height / 2 + dx * sn + dy * c;
          const q = 0.04 * r.w;
          for (const m of [q, 3 * q]) rects.push({ x: Math.max(0, cx - r.w / 2 - m), y: Math.max(0, cy - r.h / 2 - m / 2), w: Math.min(dsk.width, r.w + 2 * m), h: Math.min(dsk.height, r.h + m) });
        }
        return rects.map((rc) => () => cropRect(dsk, rc, work, !gray));
      });
    }
  }
  for (const crop of CROPS) tries.push(() => cropTo(src, sw, sh, crop, work));
  for (const ang of [-20, 20, -35, 35]) {   // nincs jó találat: a kép közepét a leggyakoribb szögekkel elforgatva is megnézzük
    tries.push(() => deskew(src, { x: sw * 0.1, y: sh * 0.1, w: sw * 0.8, h: sh * 0.8 }, ang * DEG));
  }
  const t0 = performance.now();
  stats.regions = uniq.length;
  for (const make of tries) {
    if (!alive() || performance.now() - t0 > budget) return null;   // lejárt az idő: új képkocka jön, a legígéretesebb próbák elölről
    try {
      const out = make();
      if (!out) continue;
      for (const item of Array.isArray(out) ? out : [out]) {
        const cv = typeof item === "function" ? item() : item;
        stats.tries++;
        const t = await decode(cv); if (t && plausible(t)) return t;
      }
    } catch { /* következő kivágás */ }
    await new Promise((r) => setTimeout(r, 0));    // a felület ne akadjon
  }
  return null;
}

/** Tesztekhez: egy állóképet fejt meg ugyanazzal az eljárással, mint az élő kamera. */
export async function scanImageForTest(canvas, budget = 3500) {
  ensureOverlay();
  decoder = decoder || await makeDecoder();
  return decodeFrame(canvas, canvas.width, canvas.height, decoder, () => true, budget);
}

/** Folyamatos fókusz, hardveres nagyítás lépcsői és vaku (ha a kamera tudja; iPhone-on/Safariban nincs vaku). */
function setupTrack() {
  const t = stream?.getVideoTracks()[0];
  const out = { nextZoom: null, torch: null, track: t };
  if (!t?.getCapabilities) return out;
  const caps = t.getCapabilities();
  if (caps.focusMode?.includes?.("continuous")) t.applyConstraints({ advanced: [{ focusMode: "continuous" }] }).catch(() => {});
  if (caps.torch) {
    let on = false, manual = false;
    const set = (v) => { on = v; t.applyConstraints({ advanced: [{ torch: v }] }).catch(() => {}); torchBtn.classList.toggle("on", v); };
    torchBtn.classList.remove("hidden");
    torchBtn.onclick = () => { manual = true; set(!on); };
    out.torch = { auto: (dark) => { if (!manual && dark && !on) set(true); } };
  }
  return out;
}

/** Élesség (Laplace-szórás) és átlagos fényesség egy kicsinyített képkockából. */
function frameStats(src, sw, sh) {
  const W = 160, H = Math.max(8, Math.round(sh * W / sw));
  const c = frameStats.c || (frameStats.c = document.createElement("canvas"));
  c.width = W; c.height = H;
  const g = c.getContext("2d", { willReadFrequently: true });
  g.drawImage(src, 0, 0, W, H);
  const d = g.getImageData(0, 0, W, H).data, y = new Float32Array(W * H);
  let mean = 0;
  for (let i = 0; i < W * H; i++) { y[i] = d[i * 4] * 0.3 + d[i * 4 + 1] * 0.59 + d[i * 4 + 2] * 0.11; mean += y[i]; }
  mean /= W * H;
  let acc = 0, n = 0;
  for (let r = 1; r < H - 1; r++) for (let q = 1; q < W - 1; q++) {
    const k = r * W + q, l = 4 * y[k] - y[k - 1] - y[k + 1] - y[k - W] - y[k + W]; acc += l * l; n++;
  }
  return { sharp: acc / n, mean };
}

function snapshot() {
  const c = document.createElement("canvas");
  c.width = video.videoWidth; c.height = video.videoHeight;
  c.getContext("2d").drawImage(video, 0, 0);
  return c;
}

/** Éles állókép a kamerától (ha a böngésző tudja: Chrome Android); egyébként null. */
async function stillPhoto(track) {
  if (!track || !window.ImageCapture) return null;
  try {
    const bmp = await new window.ImageCapture(track).takePhoto().then((b) => createImageBitmap(b));
    const c = document.createElement("canvas"); c.width = bmp.width; c.height = bmp.height;
    c.getContext("2d").drawImage(bmp, 0, 0);
    return c;
  } catch { return null; }
}

async function getStream() {
  const base = { width: { ideal: 3840 }, height: { ideal: 2160 } };   // nagy felbontás: a kicsi kódot kivágva is olvasni lehet
  try { return await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" }, ...base }, audio: false }); }
  catch (e) {
    if (!/NotFound|Overconstrained/i.test(String(e?.name || e))) throw e;
    return navigator.mediaDevices.getUserMedia({ video: true, audio: false });   // nincs hátsó kamera: bármelyik jó
  }
}

// --- Szerveroldali olvasás: a telefon képet küld, a gép dekódol (gyorsabb és erősebb). Ha a szerver nem éri el, helyben olvasunk. ---
let serverOk = null, serverRetry = 0;
/** rect = [x, y, w, h] a forrásból (alapból az egész); outW = a feltöltött kép szélessége; fast = a szerver kevesebb változatot próbál. */
async function serverScan(src, mode, { rect = null, outW = 1600, q = 0.85, fast = false, expiry = false } = {}) {
  if (serverOk === false && performance.now() < serverRetry) return null;
  const sw = src.videoWidth || src.width, sh = src.videoHeight || src.height;
  const [rx, ry, rw, rh] = rect || [0, 0, sw, sh];
  const k = Math.min(1, outW / rw);
  const c = serverScan.c || (serverScan.c = document.createElement("canvas"));
  c.width = Math.round(rw * k); c.height = Math.round(rh * k);
  c.getContext("2d").drawImage(src, rx, ry, rw, rh, 0, 0, c.width, c.height);
  const t0 = performance.now();
  try {
    const url = c.toDataURL("image/jpeg", q);
    const t1 = performance.now();
    const r = await fetch("/api/scan", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ image: url, mode, fast, expiry }) });
    if (r.status === 503) return { busy: true };      // a szerver foglalt: csak ezt a képkockát hagyjuk ki (ha az olvasó nincs telepítve, 501 jön, és a telefon olvas)
    if (!r.ok) throw new Error(String(r.status));
    serverOk = true; stats.dec = "szerver";
    const j = await r.json();
    stats.enc = Math.round(t1 - t0); stats.rtt = Math.round(performance.now() - t1); stats.kb = Math.round(url.length / 1024); stats.srv = j.ms;
    return j;
  } catch (e) { serverOk = false; serverRetry = performance.now() + 60000; stats.err = `szerver: ${e?.message || e}`; return null; }
}

/** Lejárat egy képből: előbb a szerver, ha az nem érhető el, a böngészőbeli szövegfelismerő. */
export async function readExpiry(src, sw, sh) {
  const sr = await serverScan(src, "expiry");
  if (sr && !sr.busy) return { date: sr.date, text: sr.text, dates: sr.dates || (sr.date ? [sr.date] : []), ambiguous: !!sr.ambiguous };
  return localExpiry(src, sw, sh);
}

/** Lejárat-olvasás a hurokban: a szerver az egész képet nézi, a helyi olvasó váltakozva nagyított kivágásokat. */
async function readExpiry2(f, crop) {
  const sr = await serverScan(f, "expiry");
  if (sr?.busy) return null;       // foglalt a szerver: ezt a képkockát kihagyjuk
  if (sr) return { date: sr.date, dates: sr.dates || (sr.date ? [sr.date] : []), ambiguous: !!sr.ambiguous };
  return localExpiry(f, f.width, f.height, crop);
}

const debugOn = () => localStorage.getItem("scanDebug") === "1";
function showDebug() {
  if (!dbgEl) return;
  dbgEl.classList.toggle("hidden", !debugOn());
  if (!debugOn()) return;
  dbgEl.textContent = `${stats.mode} · ${stats.dec}\nkocka: ${stats.frames} (${stats.fps}/s) ${stats.size}\nkísérlet: ${stats.tries} · terület: ${stats.regions}\néles: ${stats.sharp} · fény: ${stats.mean}\nkódolás: ${stats.enc} ms · hálózat+szerver: ${stats.rtt} ms (szerver ${stats.srv ?? "?"} ms) · ${stats.kb} kB\nhiba: ${stats.err || "–"}`;
}

function setMsg(t) { msgEl.textContent = t || ""; msgEl.classList.toggle("hidden", !t); }

/** Fotó a készülék saját kamera-alkalmazásából (teljes felbontás, éles): ezt fejtjük meg. */
async function onPhoto() {
  const file = photoIn.files?.[0];
  if (!file) { paused = false; return; }
  setMsg("Feldolgozás…");
  try {
    const bmp = await createImageBitmap(file);
    const k = Math.min(1, 2600 / Math.max(bmp.width, bmp.height));
    const c = document.createElement("canvas"); c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    if (stats.mode === "code") {
      const sr = await serverScan(c, "code");
      if (sr?.code) { lastFrame = c; return finish(sr.code); }
      decoder = decoder || await makeDecoder();
      const t = await decodeFrame(c, c.width, c.height, decoder, () => !!resolveFn, 9000);
      if (t) { lastFrame = c; return finish(t); }
      setMsg("Nem találtam vonalkódot. Próbáld közelebbről.");
    } else {
      const r = await readExpiry(c, c.width, c.height);
      if (r.date) return finish({ date: r.date, dates: r.dates, ambiguous: r.ambiguous });
      setMsg("Nem találtam dátumot. Próbáld közelebbről.");
    }
  } catch (e) { stats.err = String(e?.message || e); setMsg("A fotót nem sikerült feldolgozni."); }
  paused = false;
}

async function startCamera(mode) {
  video.style.display = "block";
  overlay.querySelector("#h5reader").style.display = "none";
  stream = await getStream();
  video.srcObject = stream;
  await video.play();
  const trk = setupTrack();   // a nagyítást/lencsét nem váltogatjuk: iPhone-on ettől ugrálna a kamera
  let best = 0, skipped = 0, dark = 0, lastStill = performance.now(), seen = null;
  const alive = () => !!resolveFn;
  let fpsT = performance.now(), fpsN = 0, round = 0, localTick = 0;
  lastDate = null; stats.mode = mode; stats.dec = mode === "code" ? "szerver" : "OCR";
  stats.frames = 0; stats.tries = 0; stats.err = "";
  const ready = () => !paused && video.readyState >= 2 && video.videoWidth;

  // Vonalkód: a szerver olvas, két kérés fut egyszerre. A képet közvetlenül a videóból vágjuk (nincs teljes képkocka-másolat):
  //  A) a közepe natív felbontásban (kicsi, távoli kód), B) a középső sáv kicsinyítve (nagy kód), C) ritkán az egész kép.
  let inflight = 0, tick = 0;
  const codeLoop = async () => {
    while (alive()) {
      if (ready() && inflight < 2 && serverOk !== false) {
        const W = video.videoWidth, H = video.videoHeight, kind = "ABABAC"[tick++ % 6];
        let opt;
        if (kind === "A") { const w = Math.min(W, 1280), h = Math.min(H, 720); opt = { rect: [(W - w) / 2, (H - h) / 2, w, h], outW: 1280, q: 0.7, fast: true }; }
        else if (kind === "B") opt = { rect: [0, H * 0.225, W, H * 0.55], outW: 960, q: 0.7, fast: true };
        else opt = { outW: 1600, q: 0.8, fast: false, expiry: true };   // az egész képen a lejáratot is keressük (a gyári dátum a vonalkód közelében van)
        inflight++; stats.frames++; fpsN++;
        serverScan(video, "code", opt).then((sr) => {
          if (sr?.date) { lastDate = sr.date; lastDateCands = sr.dates || [sr.date]; }
          if (sr?.code && alive()) { lastFrame = snapshot(); finish(sr.code); }
        }).finally(() => { inflight--; });
      }
      if (performance.now() - fpsT > 1000) { stats.fps = fpsN; fpsN = 0; fpsT = performance.now(); }
      stats.size = video.videoWidth ? `${video.videoWidth}x${video.videoHeight}` : "";
      showDebug();
      await new Promise((r) => setTimeout(r, 40));
    }
  };

  // Helyi hurok: lejárat-olvasás, illetve vonalkód, ha a szerver nem érhető el.
  const loop = async () => {
    while (alive()) {
      try {
        const local = mode === "expiry" || serverOk === false;
        if (ready() && local) {
          const snap = snapshot();
          stats.size = `${snap.width}x${snap.height}`; stats.frames++;
          const st = frameStats(snap, snap.width, snap.height);
          stats.sharp = Math.round(st.sharp); stats.mean = Math.round(st.mean);
          dark = st.mean < 55 ? dark + 1 : 0;
          if (dark >= 3) trk.torch?.auto(true);
          best = Math.max(best * 0.97, st.sharp);
          if (st.sharp < 0.5 * best && skipped < 3) { skipped++; await new Promise((r) => setTimeout(r, 80)); continue; }   // életlen kocka: kihagyjuk
          skipped = 0;
          let frames = [snap];
          if (performance.now() - lastStill > 4000) {           // egy ideje nincs találat: éles állókép a kamerától
            lastStill = performance.now();
            const still = await stillPhoto(trk.track);
            if (still) frames = [still, snap];
          }
          for (const f of frames) {
            if (mode === "code") {
              decoder = decoder || await makeDecoder();
              const t = await decodeFrame(f, f.width, f.height, decoder, alive);
              if (t) { lastFrame = f; return finish(t); }
            } else {
              const r = await readExpiry2(f, OCR_CROPS[round++ % OCR_CROPS.length]).catch((e) => { stats.err = String(e?.message || e); return null; });
              if (r?.date) { if (seen === r.date) return finish({ date: r.date, dates: r.dates, ambiguous: r.ambiguous }); seen = r.date; }   // kétszer ugyanaz: elfogadjuk
            }
            if (!alive()) return;
          }
        } else if (ready() && mode === "code") {          // szerveres olvasás közben csak a fényt figyeljük (vaku)
          const st = frameStats(video, video.videoWidth, video.videoHeight);
          stats.sharp = Math.round(st.sharp); stats.mean = Math.round(st.mean);
          dark = st.mean < 55 ? dark + 1 : 0;
          if (dark >= 3) trk.torch?.auto(true);
        }
      } catch (e) { stats.err = String(e?.message || e); }      // egy hibás kocka ne állítsa le a hurkot
      showDebug();
      await new Promise((r) => setTimeout(r, mode === "code" ? 300 : 120));
    }
  };
  if (mode === "code") codeLoop();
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

async function openScanner(mode, title) {
  unlockAudio();
  ensureOverlay();
  if (!window.isSecureContext) {
    throw new Error("A kamerához HTTPS vagy localhost kell (lásd README).");
  }
  titleEl.textContent = title || ""; titleEl.classList.toggle("hidden", !title);
  torchBtn.classList.add("hidden"); torchBtn.classList.remove("on");
  lastFrame = null; paused = false; setMsg("");
  overlay.classList.remove("hidden");
  const p = new Promise((res) => { resolveFn = res; });
  try {
    await startCamera(mode);
  } catch (e) {
    await finish(null);
    throw cameraError(e);
  }
  return p;
}

/** Megnyitja a kamerát; a beolvasott kódot (vagy null-t) adja vissza. */
export function scanBarcode() { return openScanner("code"); }

/** Megnyitja a kamerát a csomagolásra nyomtatott lejárat olvasásához; "YYYY-MM-DD" vagy null. */
export async function scanExpiry() {
  const r = await openScanner("expiry", "Lejárat");
  lastCands = r?.date ? (r.dates?.length ? r.dates : [r.date]) : null;
  return r?.date || null;
}

/** A legutóbbi sikeres vonalkód-olvasás képkockája (a lejárat háttérben történő kereséséhez). */
/** A vonalkód olvasása közben véletlenül már megtalált lejárat ("YYYY-MM-DD") vagy null; egyszer adja vissza. */
export function takeLastDate() { const d = lastDate; lastDate = null; return d; }
/** Az utoljára olvasott lejárat összes jelölt dátuma (több különböző dátum esetén a felület mindet felkínálja); egyszer adja vissza. */
export function takeLastCandidates() { const c = lastCands || lastDateCands; lastCands = lastDateCands = null; return c; }
export function takeLastFrame() { const f = lastFrame; lastFrame = null; return f; }
