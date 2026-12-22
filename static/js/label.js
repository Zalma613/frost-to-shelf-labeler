// Matrica kirajzolása <canvas>-ra: 203 DPI = 8 pont/mm, 1 bites fekete-fehér.
//
// Elrendezés: első sor (sorszám + név), alatta a „Fogyasztható / Consume by” felirat és a határidő.
// Opcionális logó (s.label_show_logo = "1"): bal oldalon, mellette a szöveg. Saját logó: s.label_logo (data URL), különben az alaplogó.

export const DPMM = 8;
export const HEAD_PX = 384;
const FONT = '"Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif';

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

const MIN_FONT = 14;   // ennél kisebb betű nyomtatva már nem olvasható: inkább vágjuk a szöveget „…”-ra

function drawLine(ctx, text, box, weight) {
  let size = Math.max(fitFont(ctx, text, box.w, box.h, weight), MIN_FONT);
  ctx.font = `${weight} ${size}px ${FONT}`;
  if (ctx.measureText(text).width > box.w) {
    while (text.length > 1 && ctx.measureText(text + "…").width > box.w) text = text.slice(0, -1);
    text = text.trimEnd() + "…";
  }
  const tw = ctx.measureText(text).width;
  const cx = box.x + box.w / 2, cy = box.y + box.h / 2;
  ctx.fillStyle = "#000";
  ctx.textAlign = "center"; ctx.textBaseline = "middle";
  ctx.fillText(text, cx, cy);
}

const DEFAULT_LOGO = "/static/img/brand/logo-mark-positive.svg";
const logoCache = new Map();   // src -> Image (betöltve) | null (hiba)
export const logoSrc = (s) => s.label_logo || DEFAULT_LOGO;

/** Betölti a logót (nyomtatás előtt kell megvárni). Mindig teljesül. */
export function loadLogo(s) {
  if (s.label_show_logo !== "1") return Promise.resolve();
  const src = logoSrc(s);
  if (logoCache.has(src)) return Promise.resolve();
  return new Promise((res) => {
    const im = new Image();
    im.onload = () => { logoCache.set(src, im); res(); window.dispatchEvent(new Event("logoready")); };
    im.onerror = () => { logoCache.set(src, null); res(); };
    im.src = src;
  });
}

/** Kirajzolja a matricát. lines: 1–4 sor; az első sor a sorszám. */
export function renderLabel(canvas, lines, s) {
  const { w, h } = labelSizePx(s);
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, w, h);

  const txt = (lines || []).map((l) => String(l ?? "").trim()).filter(Boolean).slice(0, 4);
  const m = Math.round(Math.min(w, h) * 0.06) + 2;          // margó
  let inner = { x: m, y: m, w: w - 2 * m, h: h - 2 * m };

  if (s.label_show_logo === "1") {
    const im = logoCache.get(logoSrc(s));
    if (im === undefined) loadLogo(s);                       // betöltés után a „logoready” esemény újrarajzoltatja
    else if (im) {
      const lh = inner.h, lw = Math.min(Math.round(inner.w * 0.32), Math.round(lh * im.width / im.height));
      const sc = Math.min(lw / im.width, lh / im.height), dw = Math.round(im.width * sc), dh = Math.round(im.height * sc);
      ctx.drawImage(im, inner.x, inner.y + Math.round((lh - dh) / 2), dw, dh);
      const gap = Math.max(4, Math.round(m / 2));
      inner = { ...inner, x: inner.x + dw + gap, w: inner.w - dw - gap };
    }
  }

  if (txt.length) {
    const rest = txt.slice(1);
    // felső sáv (sorszám + név) és alsó sorok aránya
    const topH = rest.length ? Math.round(inner.h * (rest.length === 1 ? 0.58 : 0.5)) : inner.h;
    const top = { x: inner.x, y: inner.y, w: inner.w, h: topH };

    drawLine(ctx, txt[0], { ...top, h: top.h * 0.95 }, 800);

    if (rest.length) {
      // a „Consume by” feliratú sor kicsi, a többi teljes magasságú
      const wts = rest.map((t) => (/consume by/i.test(t) ? 0.45 : 1));
      const total = wts.reduce((a, b) => a + b, 0), avail = inner.h - topH;
      let y = inner.y + topH;
      rest.forEach((t, i) => {
        const rowH = avail * wts[i] / total;
        drawLine(ctx, t, { x: inner.x, y, w: inner.w, h: rowH * 0.9 }, wts[i] < 1 ? 600 : 700);
        y += rowH;
      });
    }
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
