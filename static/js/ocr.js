// Offline szövegfelismerés (helyben tárolt Tesseract.js) – a csomagolásra nyomtatott lejárat kiolvasásához.
import { analyzeExpiry } from "./dateparse.js";

const BASE = "/static/vendor/tesseract";
let workerP = null;

function loadScript(src) {
  return new Promise((res, rej) => {
    if (window.Tesseract) return res();
    const s = document.createElement("script");
    s.src = src; s.onload = res; s.onerror = () => rej(new Error("A szövegfelismerő nem tölthető be."));
    document.head.appendChild(s);
  });
}

const hasSimd = () => { try { return WebAssembly.validate(new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0, 1, 5, 1, 96, 0, 1, 123, 3, 2, 1, 0, 10, 10, 1, 8, 0, 65, 0, 253, 15, 253, 98, 11])); } catch { return false; } };

async function getWorker() {
  if (!workerP) {
    workerP = (async () => {
      await loadScript(`${BASE}/tesseract.min.js`);
      const w = await window.Tesseract.createWorker("eng", 1, {
        workerPath: `${BASE}/worker.min.js`,
        corePath: `${BASE}/tesseract-core-${hasSimd() ? "simd-" : ""}lstm.js`,
        langPath: BASE, gzip: true, workerBlobURL: false,
      });
      await w.setParameters({ tessedit_pageseg_mode: "11", tessedit_char_whitelist: "0123456789./-: ,ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz" });
      return w;
    })().catch((e) => { workerP = null; throw e; });
  }
  return workerP;
}

/** Szürkeárnyalatos, kontrasztnyújtott másolat OCR-hez (max. `maxW` px széles). */
function prepare(src, sw, sh, crop, maxW = 1600) {
  let sx = 0, sy = 0, cw = sw, ch = sh;
  if (crop) { cw = Math.round(sw * crop[2]); ch = Math.round(Math.min(sh, cw * 0.75)); sx = Math.max(0, Math.min(sw - cw, Math.round(sw * crop[0] - cw / 2))); sy = Math.max(0, Math.min(sh - ch, Math.round(sh * crop[1] - ch / 2))); }
  const k = Math.min(crop ? 2 : 1, maxW / cw), w = Math.round(cw * k), h = Math.round(ch * k);
  const c = document.createElement("canvas"); c.width = w; c.height = h;
  const g = c.getContext("2d", { willReadFrequently: true });
  g.drawImage(src, sx, sy, cw, ch, 0, 0, w, h);
  const im = g.getImageData(0, 0, w, h), d = im.data, hist = new Uint32Array(256);
  for (let i = 0; i < d.length; i += 4) { const y = (d[i] * 77 + d[i + 1] * 150 + d[i + 2] * 29) >> 8; d[i] = y; hist[y]++; }
  const n = w * h; let a = 0, lo = 0, hi = 255;
  for (let v = 0; v < 256; v++) { a += hist[v]; if (a > n * 0.01) { lo = v; break; } }
  a = 0; for (let v = 255; v >= 0; v--) { a += hist[v]; if (a > n * 0.01) { hi = v; break; } }
  const sc = 255 / Math.max(40, hi - lo);
  for (let i = 0; i < d.length; i += 4) { const y = Math.max(0, Math.min(255, (d[i] - lo) * sc)); d[i] = d[i + 1] = d[i + 2] = y; }
  g.putImageData(im, 0, 0);
  return c;
}

/** Egy képkockából (video/canvas) kiolvassa a lejáratot: { date: "YYYY-MM-DD" | null, text }. */
export async function readExpiry(src, sw, sh, crop = null) {
  const w = await getWorker();
  const { data } = await w.recognize(prepare(src, sw, sh, crop));
  return { ...analyzeExpiry(data.text), text: data.text };
}

export function preloadOcr() { getWorker().catch(() => {}); }
