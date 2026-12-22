// Gyári lejárat kiolvasása OCR-szövegből. Tiszta függvények (nincs DOM), hogy külön tesztelhetők legyenek.
const MONTHS = { jan: 1, feb: 2, mar: 3, apr: 4, may: 5, maj: 5, jun: 6, jul: 7, aug: 8, sep: 9, szep: 9, oct: 10, okt: 10, nov: 11, dec: 12 };

function valid(y, m, d) {
  const dt = new Date(Date.UTC(y, m - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d;
}

/** Az OCR gyakori tévesztéseit javítja a számok között (O→0, l/I→1), a többi szöveget békén hagyja. */
function fixDigits(text) {
  return text.replace(/(?<=\d[.\-/\s,]?)[Oo](?=[\d.\-/\s,])|(?<=[.\-/,]|^|\s)[Oo](?=\d)/g, "0")
    .replace(/(?<=\d)[lI](?=\d)|(?<=[.\-/])[lI](?=\d)/g, "1");
}

export const MAX_EXPIRY_YEARS = 3;
const EXPIRY_WORD = /(?<![A-ZÁÉÍÓÖŐÚÜŰ])(?:EXP|BBE|BB|MHD|LEJ|FF|FE|EF|MIN|FOGY|BEST|USE)/;

/** Visszaadja az összes elfogadható dátumot ("YYYY-MM-DD"). `today`: Date; az érvényes tartomány: ma − 1 év … ma + 3 év. */
export function findDates(text, today = new Date()) {
  const t = fixDigits(String(text || "")).replace(/[|]/g, "1");
  const ymdNum = (dt) => dt.getFullYear() * 10000 + (dt.getMonth() + 1) * 100 + dt.getDate();
  const shift = (years) => { const d = new Date(today.getFullYear() + years, today.getMonth(), today.getDate()); if (d.getMonth() !== today.getMonth()) d.setDate(0); return ymdNum(d); };
  const lo = shift(-1), hi = shift(MAX_EXPIRY_YEARS);
  const out = new Set();
  const add = (y, m, d) => {
    if (y < 100) y += 2000;
    const n = y * 10000 + m * 100 + d;
    if (n >= lo && n <= hi && valid(y, m, d)) out.add(`${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`);
  };
  const SEP = "[.\\-/,]\\s?|\\s";
  let m;
  const ymd = new RegExp(`(?<!\\d)(20\\d\\d)(?:${SEP})(\\d{1,2})(?:${SEP})(\\d{1,2})(?!\\d)`, "g");
  while ((m = ymd.exec(t))) add(+m[1], +m[2], +m[3]);
  const dmy = new RegExp(`(?<!\\d)(\\d{1,2})(?:${SEP})(\\d{1,2})(?:${SEP})(20\\d\\d|\\d\\d)(?!\\d)`, "g");
  while ((m = dmy.exec(t))) add(+m[3], +m[2], +m[1]);
  const compact = /(?<!\d)(\d{2})(\d{2})(20\d\d)(?!\d)/g;
  while ((m = compact.exec(t))) add(+m[3], +m[2], +m[1]);
  const named = /(?<!\d)(\d{1,2})\s?[.\-/]?\s?([A-Za-z]{3,4})\.?\s?[.\-/]?\s?(20\d\d|\d\d)(?!\d)/g;
  while ((m = named.exec(t))) { const mo = MONTHS[m[2].toLowerCase()]; if (mo) add(+m[3], mo, +m[1]); }
  if (!out.size) {   // pontozott nyomtatás: "FF/08.11.27" -> "FF1081127"; csak ha másként nincs dátum, és a sorban lejáratra utaló szó van
    for (const line of t.split(/\r?\n/)) {
      if (!EXPIRY_WORD.test(line.toUpperCase())) continue;
      const bare = /(?<!\d)[1lI/]?(\d{2})(\d{2})(\d{2})(?!\d)/g;
      while ((m = bare.exec(line))) add(+m[3], +m[2], +m[1]);
    }
  }
  return [...out].sort();
}

/** {date, dates, ambiguous}: a legkésőbbi jelölt, az összes jelölt, és hogy több különböző érvényes dátum volt-e. */
export function analyzeExpiry(text, today = new Date()) {
  const dates = findDates(text, today);
  return { date: dates.length ? dates[dates.length - 1] : null, dates, ambiguous: dates.length > 1 };
}

/** A legvalószínűbb gyári lejárat: a legkésőbbi dátum (a gyártás/csomagolás dátuma korábbi). */
export function parseExpiry(text, today = new Date()) {
  const ds = findDates(text, today);
  return ds.length ? ds[ds.length - 1] : null;
}
