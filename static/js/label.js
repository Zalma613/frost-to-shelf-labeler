// Matrica kirajzolása <canvas>-ra: 203 DPI = 8 pont/mm, 1 bites fekete-fehér.
// Opcionális halvány logó-vízjel ritkított pontmintával (Bayer dithering),
// mert a hőnyomtató szürkét nem tud, csak fekete/fehér pontot.

export const DPMM = 8;
export const HEAD_PX = 384;
const FONT = '"Arial", "Roboto", "Helvetica Neue", sans-serif';

const BAYER8 = [
  [0, 32, 8, 40, 2, 34, 10, 42], [48, 16, 56, 24, 50, 18, 58, 26],
  [12, 44, 4, 36, 14, 46, 6, 38], [60, 28, 52, 20, 62, 30, 54, 22],
  [3, 35, 11, 43, 1, 33, 9, 41], [51, 19, 59, 27, 49, 17, 57, 25],
  [15, 47, 7, 39, 13, 45, 5, 37], [63, 31, 55, 23, 61, 29, 53, 21],
];

let logoImg = null;
let logoVersion = 0;

export async function loadLogo(hasLogo) {
  if (hasLogo !== "1") { logoImg = null; return; }
  const img = new Image();
  img.src = `/api/logo?v=${++logoVersion}-${Date.now()}`;
  try { await img.decode(); logoImg = img; } catch { logoImg = null; }
}

export function labelSizePx(s) {
  let w = Math.round(Number(s.label_width_mm || 40) * DPMM);
  w = Math.min(w, HEAD_PX);
  w -= w % 8;
  const h = Math.max(40, Math.round(Number(s.label_height_mm || 20) * DPMM));
  return { w, h };
}

function fitFont(ctx, text, maxW, maxH, bold) {
  let lo = 6, hi = Math.max(6, Math.floor(maxH));
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    ctx.font = `${bold ? 800 : 700} ${mid}px ${FONT}`;
    if (ctx.measureText(text).width <= maxW) lo = mid; else hi = mid - 1;
  }
  return lo;
}

function drawWatermark(ctx, w, h, s) {
  if (!logoImg || s.watermark_enabled !== "1") return;
  const strength = Math.max(0, Math.min(60, Number(s.watermark_strength || 15))) / 100;
  const sizePct = Math.max(20, Math.min(100, Number(s.watermark_size || 90))) / 100;
  const maxH = h * sizePct, maxW = w * 0.95;
  const scale = Math.min(maxW / logoImg.width, maxH / logoImg.height);
  const lw = Math.max(1, Math.round(logoImg.width * scale));
  const lh = Math.max(1, Math.round(logoImg.height * scale));
  const ox = Math.round((w - lw) / 2), oy = Math.round((h - lh) / 2);

  const tmp = document.createElement("canvas");
  tmp.width = lw; tmp.height = lh;
  const tctx = tmp.getContext("2d");
  tctx.fillStyle = "#fff"; tctx.fillRect(0, 0, lw, lh);
  tctx.drawImage(logoImg, 0, 0, lw, lh);
  const src = tctx.getImageData(0, 0, lw, lh).data;

  const out = ctx.getImageData(0, 0, w, h);
  const d = out.data;
  for (let y = 0; y < lh; y++) {
    for (let x = 0; x < lw; x++) {
      const i = (y * lw + x) * 4;
      const lum = 0.299 * src[i] + 0.587 * src[i + 1] + 0.114 * src[i + 2];
      const darkness = 1 - lum / 255;              // 0 = fehér, 1 = fekete
      const level = darkness * strength;           // pontsűrűség
      const px = ox + x, py = oy + y;
      if (level > (BAYER8[py % 8][px % 8] + 0.5) / 64) {
        const j = (py * w + px) * 4;
        d[j] = d[j + 1] = d[j + 2] = 0;
      }
    }
  }
  ctx.putImageData(out, 0, 0);
}

/** Kirajzolja a matricát. lines: 1–4 sor; az első sor kiemelt (azonosító). */
export function renderLabel(canvas, lines, s) {
  const { w, h } = labelSizePx(s);
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, w, h);

  drawWatermark(ctx, w, h, s);

  const txt = (lines || []).map((l) => String(l ?? "").trim()).filter(Boolean).slice(0, 4);
  if (txt.length) {
    const margin = Math.round(Math.min(w, h) * 0.06) + 2;
    const availW = w - 2 * margin, availH = h - 2 * margin;
    const weights = txt.map((_, i) => (i === 0 && txt.length > 1 ? 1.25 : 1));
    const sumW = weights.reduce((a, b) => a + b, 0);
    const sizes = txt.map((t, i) => fitFont(ctx, t, availW, (availH * weights[i]) / sumW * 0.92, i === 0));
    const total = sizes.reduce((a, b) => a + b, 0);
    const gap = (availH - total) / (txt.length + 1);
    let y = margin + gap;
    const halo = s.watermark_enabled === "1" && logoImg;
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    txt.forEach((t, i) => {
      ctx.font = `${i === 0 ? 800 : 700} ${sizes[i]}px ${FONT}`;
      const cy = y + sizes[i] / 2;
      if (halo) {  // fehér körvonal, hogy a vízjel ne zavarja az olvashatóságot
        ctx.lineJoin = "round";
        ctx.lineWidth = Math.max(3, sizes[i] * 0.22);
        ctx.strokeStyle = "#fff";
        ctx.strokeText(t, w / 2, cy);
      }
      ctx.fillStyle = "#000";
      ctx.fillText(t, w / 2, cy);
      y += sizes[i] + gap;
    });
  }
  if (s.label_rotate_180 === "1") {
    const copy = document.createElement("canvas");
    copy.width = w; copy.height = h;
    copy.getContext("2d").drawImage(canvas, 0, 0);
    ctx.save();
    ctx.translate(w, h); ctx.rotate(Math.PI);
    ctx.drawImage(copy, 0, 0);
    ctx.restore();
  }

  // 1 bites küszöbölés: csak tiszta fekete és fehér pont maradjon
  const img = ctx.getImageData(0, 0, w, h);
  const d = img.data;
  for (let i = 0; i < d.length; i += 4) {
    const v = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2] < 140 ? 0 : 255;
    d[i] = d[i + 1] = d[i + 2] = v; d[i + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
  return canvas;
}

/** Nyomtatáshoz: keskenyebb címkénél opcionálisan középre igazítás a 384 px-es fejen. */
export function toPrintCanvas(canvas, s) {
  if (s.label_pad_to_head !== "1" || canvas.width >= HEAD_PX) return canvas;
  const c = document.createElement("canvas");
  c.width = HEAD_PX; c.height = canvas.height;
  const ctx = c.getContext("2d");
  ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, c.width, c.height);
  ctx.drawImage(canvas, Math.floor((HEAD_PX - canvas.width) / 2 / 8) * 8, 0);
  return c;
}

/** Canvas -> 1 bites sorok (1 = fekete pont). */
export function canvasToRows(canvas) {
  const w = canvas.width, h = canvas.height, bpr = Math.ceil(w / 8);
  const d = canvas.getContext("2d").getImageData(0, 0, w, h).data;
  const rows = [];
  for (let y = 0; y < h; y++) {
    const row = new Uint8Array(bpr);
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * 4;
      if (d[i] < 128) row[x >> 3] |= 0x80 >> (x & 7);
    }
    rows.push(row);
  }
  return { width: bpr * 8, height: h, rows };
}
