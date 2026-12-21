// Matrica kirajzolása <canvas>-ra: 203 DPI = 8 pont/mm, 1 bites fekete-fehér.
//
// Elrendezés:
//   +-----------+-------+
//   |    #4     | (róka)|
//   +-----------+-------+
//   | Fogyasztható / Consume by |
//   |   2026.12.31. 15:00       |
//   +-------------------+
// A logó halvány pontmintával (Bayer dithering) készül, mert a hőnyomtató
// szürkét nem tud – a halványság a pontok sűrűsége (fix, nincs rá beállítás).

export const DPMM = 8;
export const HEAD_PX = 384;
const FONT = '"Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif';

const BAYER8 = [
  [0, 32, 8, 40, 2, 34, 10, 42], [48, 16, 56, 24, 50, 18, 58, 26],
  [12, 44, 4, 36, 14, 46, 6, 38], [60, 28, 52, 20, 62, 30, 54, 22],
  [3, 35, 11, 43, 1, 33, 9, 41], [51, 19, 59, 27, 49, 17, 57, 25],
  [15, 47, 7, 39, 13, 45, 5, 37], [63, 31, 55, 23, 61, 29, 53, 21],
];

// A logó mindig rákerül a matricára: halványan, de felismerhetően.
const LOGO_URL = "/static/img/fox.png";
// A róka háttér-vízjel (kapcsolható, alapból ki), a márkajel kicsiben a jobb felső sarokban (kapcsolható).
const LOGO_STRENGTH = 0.16;   // a fekete részek ennyi %-a lesz pont → halvány vízjel
const BRAND_URL = "/static/img/brand/logo-mark-positive.svg";
const BRAND_MM = 7;           // a sarokban lévő márkajel mérete

let logoImg = null, brandImg = null;

export async function loadLogo() {
  const img = new Image();
  img.src = LOGO_URL;
  try { await img.decode(); logoImg = img; } catch { logoImg = null; }
  const b = new Image();
  b.src = BRAND_URL;
  try { await b.decode(); brandImg = b; } catch { brandImg = null; }
}

export function labelSizePx(s) {
  let w = Math.round(Number(s.label_width_mm || 40) * DPMM);
  w = Math.min(w, HEAD_PX);
  w -= w % 8;
  const h = Math.max(40, Math.round(Number(s.label_height_mm || 20) * DPMM));
  return { w, h };
}

function fitFont(ctx, text, maxW, maxH, weight) {
  let lo = 6, hi = Math.max(6, Math.floor(maxH));
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    ctx.font = `${weight} ${mid}px ${FONT}`;
    if (ctx.measureText(text).width <= maxW) lo = mid; else hi = mid - 1;
  }
  return lo;
}

/** Logó pontmintával a megadott dobozba (középre, arányosan). */
function drawDitheredLogo(ctx, box, strength) {
  const scale = Math.min(box.w / logoImg.width, box.h / logoImg.height);
  const lw = Math.max(1, Math.round(logoImg.width * scale));
  const lh = Math.max(1, Math.round(logoImg.height * scale));
  const ox = Math.round(box.x + (box.w - lw) / 2), oy = Math.round(box.y + (box.h - lh) / 2);

  const tmp = document.createElement("canvas");
  tmp.width = lw; tmp.height = lh;
  const tctx = tmp.getContext("2d", { willReadFrequently: true });
  tctx.fillStyle = "#fff"; tctx.fillRect(0, 0, lw, lh);
  tctx.drawImage(logoImg, 0, 0, lw, lh);
  const src = tctx.getImageData(0, 0, lw, lh).data;

  const out = ctx.getImageData(0, 0, ctx.canvas.width, ctx.canvas.height);
  const d = out.data, W = ctx.canvas.width;
  for (let y = 0; y < lh; y++) {
    for (let x = 0; x < lw; x++) {
      const i = (y * lw + x) * 4;
      const darkness = 1 - (0.299 * src[i] + 0.587 * src[i + 1] + 0.114 * src[i + 2]) / 255;
      const px = ox + x, py = oy + y;
      if (px < 0 || py < 0 || px >= W || py >= ctx.canvas.height) continue;
      if (darkness * strength > (BAYER8[py % 8][px % 8] + 0.5) / 64) {
        const j = (py * W + px) * 4;
        d[j] = d[j + 1] = d[j + 2] = 0;
      }
    }
  }
  ctx.putImageData(out, 0, 0);
}

const MIN_FONT = 14;   // ennél kisebb betű nyomtatva már nem olvasható: inkább vágjuk a szöveget „…”-ra

function drawLine(ctx, text, box, weight, clearUnder = false) {
  let size = Math.max(fitFont(ctx, text, box.w, box.h, weight), MIN_FONT);
  ctx.font = `${weight} ${size}px ${FONT}`;
  if (ctx.measureText(text).width > box.w) {
    while (text.length > 1 && ctx.measureText(text + "…").width > box.w) text = text.slice(0, -1);
    text = text.trimEnd() + "…";
  }
  const tw = ctx.measureText(text).width;
  const cx = box.x + box.w / 2, cy = box.y + box.h / 2;
  if (clearUnder) {   // a vízjel pontjai a szöveg körül törlődnek (+2 px), hogy a szöveg tisztán olvasható maradjon
    ctx.fillStyle = "#fff";
    ctx.fillRect(Math.floor(cx - tw / 2 - 2), Math.floor(cy - size * 0.55 - 2), Math.ceil(tw + 4), Math.ceil(size * 1.1 + 4));
  }
  ctx.fillStyle = "#000";
  ctx.textAlign = "center"; ctx.textBaseline = "middle";
  ctx.fillText(text, cx, cy);
}

function drawBrand(ctx, w, m) {
  const bs = Math.round(BRAND_MM * DPMM);
  // 4× felbontásban rajzoljuk, majd lekicsinyítjük: így a részletek (vonalkód, hópehely) megmaradnak
  const big = document.createElement("canvas"); big.width = big.height = bs * 4;
  const bctx = big.getContext("2d");
  bctx.fillStyle = "#fff"; bctx.fillRect(0, 0, big.width, big.height);
  bctx.drawImage(brandImg, 0, 0, big.width, big.height);
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(big, w - m - bs, m - 2, bs, bs);
  return bs;
}

/** Kirajzolja a matricát. lines: 1–4 sor; az első sor a sorszám. */
export function renderLabel(canvas, lines, s) {
  const { w, h } = labelSizePx(s);
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, w, h);

  const txt = (lines || []).map((l) => String(l ?? "").trim()).filter(Boolean).slice(0, 4);
  const m = Math.round(Math.min(w, h) * 0.06) + 2;          // margó
  const inner = { x: m, y: m, w: w - 2 * m, h: h - 2 * m };
  const withLogo = !!logoImg && s.label_watermark === "1";                       // vízjel: alapból kikapcsolva
  const withBrand = !!brandImg && s.label_brand_mark !== "0" && w >= 40 * DPMM && h >= 20 * DPMM;

  if (txt.length) {
    const rest = txt.slice(1);
    // felső sáv (sorszám + név) és alsó sorok aránya
    const topH = rest.length ? Math.round(inner.h * (rest.length === 1 ? 0.58 : 0.5)) : inner.h;
    const top = { x: inner.x, y: inner.y, w: inner.w, h: topH };

    if (withLogo) drawDitheredLogo(ctx, { x: -w * 0.05, y: -h * 0.2, w: w * 1.1, h: h * 1.4 }, LOGO_STRENGTH);
    if (withBrand) top.w -= Math.round(BRAND_MM * DPMM) + Math.round(m * 0.8);
    drawLine(ctx, txt[0], { ...top, h: top.h * 0.95 }, 800, withLogo);

    if (rest.length) {
      // a „Consume by” feliratú sor kicsi, a többi teljes magasságú
      const wts = rest.map((t) => (/consume by/i.test(t) ? 0.45 : 1));
      const total = wts.reduce((a, b) => a + b, 0), avail = inner.h - topH;
      let y = inner.y + topH;
      rest.forEach((t, i) => {
        const rowH = avail * wts[i] / total;
        drawLine(ctx, t, { x: inner.x, y, w: inner.w, h: rowH * 0.9 }, wts[i] < 1 ? 600 : 700, withLogo);
        y += rowH;
      });
    }
    if (withBrand) drawBrand(ctx, w, m);
  }

  if (s.label_rotate_180 === "1") {
    const copy = document.createElement("canvas");
    copy.width = w; copy.height = h;
    copy.getContext("2d").drawImage(canvas, 0, 0);
    ctx.save(); ctx.translate(w, h); ctx.rotate(Math.PI); ctx.drawImage(copy, 0, 0); ctx.restore();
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
