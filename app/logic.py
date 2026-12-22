"""Üzleti logika: időszámítás, sorszám, GS1 vonalkód-elemzés, matrica szöveg."""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Budapest")

DATE_FMT = "%Y.%m.%d."
DATETIME_FMT = "%Y.%m.%d. %H:%M"


# ---------------------------------------------------------------------------
# Idő
# ---------------------------------------------------------------------------

def now() -> datetime:
    """Aktuális helyi idő (Europe/Budapest), másodperc nélkül."""
    return datetime.now(TZ).replace(second=0, microsecond=0)


def add_real_time(start: datetime, delta: timedelta) -> datetime:
    """Valós eltelt időt ad hozzá (UTC-ben számol), így az óraátállítás napján
    is pontosan +8 óra = 8 valódi óra marad. Az eredmény helyi időben van."""
    return (start.astimezone(timezone.utc) + delta).astimezone(TZ)


def compute_times(product: dict, removed_at: datetime) -> tuple[datetime, datetime]:
    """Visszaadja: (thawed_at, consume_until) a termék szabálya alapján."""
    thawed_at = add_real_time(removed_at, timedelta(hours=float(product.get("thaw_hours") or 0)))
    base = removed_at if product.get("shelf_life_base") == "removed" else thawed_at
    consume_until = add_real_time(
        base,
        timedelta(
            days=int(product.get("shelf_life_days") or 0),
            hours=int(product.get("shelf_life_hours") or 0),
        ),
    )
    return thawed_at, consume_until


ROUNDING_MODES = ("safe", "minute")


def round_hour(dt: datetime, how: str) -> datetime:
    """Egész órára kerekít: 'floor' (lefelé) vagy 'ceil' (felfelé)."""
    base = dt.replace(minute=0, second=0, microsecond=0)
    if how == "floor" or dt == base:
        return base
    return add_real_time(base, timedelta(hours=1))


def label_times(thawed: datetime, consume: datetime, mode: str) -> tuple[datetime, datetime]:
    """A MATRICÁN szereplő idők (a napló mindig a valódi időt tárolja).
    - minute: nincs kerekítés
    - safe (alapértelmezett): a kiolvadás felfelé (előbb ne kerüljön pultra), a fogyaszthatóság
      lefelé kerekedik, így a matricán soha nem áll későbbi határidő a valódinál.
    Garancia minden módban: label_consume <= consume és label_thawed >= thawed."""
    if mode == "minute":
        return thawed, consume
    return round_hour(thawed, "ceil"), round_hour(consume, "floor")


SEQ_RESET_MODES = ("never", "daily", "monthly")


def seq_period(mode: str, when: datetime) -> str:
    """Melyik „időszakhoz” tartozik a sorszám (ennek váltásakor indul újra 1-től)."""
    if mode == "daily":
        return when.strftime("%Y-%m-%d")
    if mode == "monthly":
        return when.strftime("%Y-%m")
    return "all"


def next_seq(last: int, last_period: str, mode: str, when: datetime) -> int:
    """A következő kiolvasztási sorszám: egyszerű futó szám (1, 2, 3 …)."""
    if mode in ("daily", "monthly") and last_period != seq_period(mode, when):
        return 1
    return max(0, int(last)) + 1


# ---------------------------------------------------------------------------
# Vonalkód / GS1
# ---------------------------------------------------------------------------

GS = "\x1d"

# Fix hosszú AI-k (AI -> adathossz)
_FIXED_2 = {"00": 18, "01": 14, "02": 14, "11": 6, "12": 6, "13": 6, "15": 6, "16": 6, "17": 6, "20": 2}
# Változó hosszú AI-k (AI -> max hossz), FNC1/GS-ig vagy a végéig tartanak
_VAR_2 = {"10": 20, "21": 20, "22": 20, "30": 8, "37": 8, "90": 30, "91": 90, "92": 90, "93": 90,
          "94": 90, "95": 90, "96": 90, "97": 90, "98": 90, "99": 90}
_VAR_3 = {"240": 30, "241": 30, "250": 30, "251": 30, "400": 30, "401": 30, "403": 30, "420": 20}
_FIXED_3 = {"410": 13, "411": 13, "412": 13, "413": 13, "414": 13, "415": 13, "422": 3}
_SYMBOLOGY_PREFIXES = ("]C1", "]e0", "]d2", "]Q3", "]J1")


def gtin_check_ok(gtin: str) -> bool:
    if not gtin.isdigit() or len(gtin) not in (8, 12, 13, 14):
        return False
    digits = [int(d) for d in gtin]
    body, check = digits[:-1], digits[-1]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def parse_gs1(raw: str) -> dict[str, str] | None:
    """GS1 elemzés. Zárójeles ((01)...(17)...) és nyers (01...17..., FNC1=GS) formát is kezel.
    None-t ad vissza, ha a kód nem értelmezhető GS1-ként."""
    s = (raw or "").strip()
    for p in _SYMBOLOGY_PREFIXES:
        if s.startswith(p):
            s = s[len(p):]
            break
    s = s.replace("\\x1d", GS).replace("<GS>", GS).replace("␝", GS)

    result: dict[str, str] = {}
    if "(" in s:
        for ai, val in re.findall(r"\((\d{2,4})\)([^(]*)", s):
            result[ai] = val.strip().strip(GS)
        return result if "01" in result or "02" in result else None

    if not (s.startswith("01") or s.startswith("02")) or len(s) < 16:
        return None

    i = 0
    n = len(s)
    while i < n:
        if s[i] == GS:
            i += 1
            continue
        ai2, ai3, ai4 = s[i:i + 2], s[i:i + 3], s[i:i + 4]
        if ai2 in _FIXED_2:
            ln = _FIXED_2[ai2]
            val = s[i + 2:i + 2 + ln]
            if len(val) != ln:
                break
            result[ai2] = val
            i += 2 + ln
        elif len(ai4) == 4 and ai4[:2] in ("31", "32", "33", "34", "35", "36") and ai4.isdigit():
            val = s[i + 4:i + 10]
            result[ai4] = val
            i += 10
        elif ai3 in _FIXED_3:
            ln = _FIXED_3[ai3]
            result[ai3] = s[i + 3:i + 3 + ln]
            i += 3 + ln
        elif ai3 in _VAR_3 or ai2 in _VAR_2:
            ai = ai3 if ai3 in _VAR_3 else ai2
            maxlen = _VAR_3.get(ai) or _VAR_2[ai]
            start = i + len(ai)
            end = s.find(GS, start)
            if end == -1 or end - start > maxlen:
                end = min(n, start + maxlen) if end == -1 else end
            val = s[start:end]
            if end == n and GS not in s:
                # FNC1 (GS) nélküli olvasó: a mező elnyelheti a utána következő lejáratot (17/15/16 + YYMMDD)
                cut = _split_trailing_date(val)
                if cut is not None:
                    result["_uncertain"] = "1"
                    val, tail = val[:cut], val[cut:]
                    result[ai] = val
                    result[tail[:2]] = tail[2:8]
                    i = n
                    continue
            result[ai] = val
            i = end
        else:
            break  # ismeretlen AI – amit eddig kinyertünk, azt megtartjuk

    gtin = result.get("01") or result.get("02")
    if not gtin or not gtin_check_ok(gtin):
        return None
    return result


def _split_trailing_date(val: str) -> int | None:
    """Az utolsó érvényes dátumot adó „17|15|16 + YYMMDD” minta kezdete a mezőértékben (vagy None).
    Konzervatív: csak akkor vágunk, ha a minta a mező VÉGÉN áll (a mező nem folytatódik utána)."""
    for m in reversed(list(re.finditer(r"(?=(1[567]\d{6}))", val))):
        k = m.start(1)
        if k >= 1 and len(val) - k == 8 and gs1_date(val[k + 2:k + 8]):
            return k
    return None


def gs1_date(yymmdd: str) -> date | None:
    """GS1 YYMMDD -> date. A DD=00 a hónap utolsó napját jelenti."""
    if not yymmdd or len(yymmdd) != 6 or not yymmdd.isdigit():
        return None
    yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:6])
    year = 2000 + yy
    if not 1 <= mm <= 12:
        return None
    if dd == 0:
        dd = calendar.monthrange(year, mm)[1]
    try:
        return date(year, mm, dd)
    except ValueError:
        return None


def clean_barcode(raw: str | None) -> str:
    s = (raw or "").strip()
    for p in _SYMBOLOGY_PREFIXES:
        if s.startswith(p):
            s = s[len(p):]
    return s.replace(GS, "").strip()


def split_barcodes(value: str | None) -> list[str]:
    """Több vonalkód egy mezőben: szóköz, vessző vagy pontosvessző választja el."""
    return [c for c in re.split(r"[\s,;]+", value or "") if c]


def normalize_barcode(code: str | None) -> str:
    """Összehasonlításhoz: numerikus kódnál a vezető nullák nem számítanak
    (EAN-13 == GTIN-14 0-val kezdve), egyébként kis-nagybetű független."""
    s = clean_barcode(code)
    if s.isdigit():
        return s.lstrip("0") or "0"
    return s.upper()


def analyze_barcode(raw: str) -> dict:
    """Visszaadja: {raw, lookup_codes, gtin, factory_expiry, is_gs1, ais}."""
    ais = parse_gs1(raw)
    if ais:
        gtin = ais.get("01") or ais.get("02")
        exp = None
        for ai in ("17", "15", "16", "12"):  # lejárat / minőségmegőrzés / eladhatóság
            d = gs1_date(ais.get(ai, ""))
            if d:
                exp = d
                break
        lookup = [gtin, clean_barcode(raw)]
        uncertain = ais.pop("_uncertain", None) == "1" or exp is None
        return {"raw": raw, "is_gs1": True, "gtin": gtin, "factory_expiry": exp,
                "lookup_codes": lookup, "ais": ais, "expiry_uncertain": uncertain}
    code = clean_barcode(raw)
    return {"raw": raw, "is_gs1": False, "gtin": None, "factory_expiry": None,
            "lookup_codes": [code], "ais": {}, "expiry_uncertain": False}


def find_product(products: list[dict], lookup_codes: list[str]) -> dict | None:
    wanted = {normalize_barcode(c) for c in lookup_codes if c}
    for p in products:
        # egy terméknél több vonalkód is lehet (pl. karton és darab), szóközzel, vesszővel vagy ;-vel elválasztva
        for code in split_barcodes(p.get("barcode")):
            if normalize_barcode(code) in wanted:
                return p
    return None


# ---------------------------------------------------------------------------
# Dátumszerű szöveg felismerése (egyedi és szerkesztett matricákon tiltott)
# ---------------------------------------------------------------------------

_L = "a-záéíóöőúüű"
# Teljes hónapnevek (magyarul ragozva is: „januári”, „szeptemberi”) és angolul.
_MONTH_FULL = (r"január|február|március|április|május|június|július|augusztus|szeptember|október|november|december|"
               r"january|february|march|april|june|july|august|september|october")
# Rövidítések: pont nélkül csak szám mellett számítanak.
_MONTH_ABBR = (r"jan|febr?|már|márc|mar|ápr|apr|máj|may|jún|jun|júl|jul|aug|szept?|sept?|okt|oct|nov|dec")
_MONTH_ABBR_DOT = _MONTH_ABBR.replace("|may", "")
_B = rf"(?<![{_L}])"          # szóhatár előtt
_E = rf"(?![{_L}])"           # szóhatár után
_MON = rf"(?:(?:{_MONTH_FULL})[{_L}]*|(?:{_MONTH_ABBR}))"
DATE_ANY = re.compile(
    r"\d{4}\s*[./-]\s*\d{1,2}\s*[./-]\s*\d{1,2}"          # ÉÉÉÉ.HH.NN  ÉÉÉÉ-HH-NN  ÉÉÉÉ/HH/NN
    r"|\b\d{1,2}\s*[./-]\s*\d{1,2}\s*[./-]\s*\d{4}\b"      # NN.HH.ÉÉÉÉ
    r"|\b\d{1,2}:\d{2}\b"                                     # időpont
    rf"|{_B}(?:{_MONTH_ABBR_DOT})\.(?![{_L}\d])"                # rövidítés ponttal (jan., szept.)
    rf"|{_B}{_MON}{_E}\.?\s*\d"                                 # hónapnév + szám (dec 31, szept. 5)
    rf"|(?<!\d)\d{{1,2}}\.?\s*{_MON}{_E}",                      # szám + hónapnév (31 dec, 5. szept)
    re.IGNORECASE)
_SLASH = re.compile(r"(?<![\d/])(\d{1,2})\s*/\s*(\d{1,2})(?![\d/])")
_SPACED = re.compile(r"(?<!\d)(\d{4})\s+(\d{1,2})\s+(\d{1,2})(?!\d)|(?<!\d)(\d{1,2})\s+(\d{1,2})\s+(\d{4})(?!\d)")
_COMPACT8 = re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)")
_DOTS = re.compile(r"(?<![\d.])(\d{1,2})\.\s?(\d{1,2})\.(?!\d)")


def looks_like_date(text: str) -> bool:
    """Igaz, ha a szöveg dátumnak vagy időpontnak látszik (több formátumban, magyarul és angolul)."""
    text = text or ""
    if DATE_ANY.search(text):
        return True
    for m in _SLASH.finditer(text):               # 12/31, 31/12 igen; 1/2, 3/4 nem (törtek)
        a, b = int(m.group(1)), int(m.group(2))
        if (a > 12 and a <= 31 and 1 <= b <= 12) or (b > 12 and b <= 31 and 1 <= a <= 12):
            return True
    for m in _SPACED.finditer(text):              # 2099 12 31, 31 12 2099
        y, mo, d = ((m.group(1), m.group(2), m.group(3)) if m.group(1) else (m.group(6), m.group(5), m.group(4)))
        if 2000 <= int(y) <= 2099 and 1 <= int(mo) <= 12 and 1 <= int(d) <= 31:
            return True
    for m in _COMPACT8.finditer(text):            # 20991231
        if 1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(3)) <= 31:
            return True
    for m in _DOTS.finditer(text):                # 12.31.  31.12.  érvényes nap/hónap
        a, b = int(m.group(1)), int(m.group(2))
        if (1 <= a <= 12 and 1 <= b <= 31) or (1 <= a <= 31 and 1 <= b <= 12):
            return True
    return False


# ---------------------------------------------------------------------------
# Matrica szöveg
# ---------------------------------------------------------------------------

DEFAULT_LABEL_TEMPLATE = "#{kod} {nev}\nFogyasztható / Consume by\n{fog}"


def template_from_toggles(s: dict) -> str:
    """A Beállítások kapcsolóiból (kód, név, kiolvasztás, fogyasztható, gyári lejárat) összerakott sablon."""
    on = lambda k, d: (s.get(k) if s.get(k) not in (None, "") else d) == "1"
    first = " ".join(x for x, f in (("#{kod}", on("label_show_code", "1")), ("{nev}", on("label_show_name", "1"))) if f)
    lines = [first] if first else []
    thaw = ["Kiolv: {kiolv}"] if on("label_show_thaw", "0") else []
    best = ["Gyári: {gyari}"] if on("label_show_factory", "0") else []
    if on("label_show_fog", "1"):
        fog = ["Fogyasztható / Consume by", "{fog}"]
        if len(lines) + len(thaw) + len(best) + 2 > 4:
            fog = ["Fog: {fog}"]
    else:
        fog = []
    return "\n".join(lines + fog + thaw + best)


def settings_template(s: dict) -> str:
    """Az egész üzlet sablonja: a kézzel írt sablon (haladó) erősebb, mint a kapcsolók."""
    return (s.get("label_template") or "").strip() or template_from_toggles(s) or DEFAULT_LABEL_TEMPLATE


def label_fields(rec: dict) -> dict[str, str]:
    def dt(v):
        if not v:
            return ""
        if isinstance(v, str):
            v = datetime.fromisoformat(v)
        return v.strftime(DATETIME_FMT)

    def d(v):
        if not v:
            return ""
        if isinstance(v, str):
            v = date.fromisoformat(v)
        return v.strftime(DATE_FMT)

    return {
        "kod": rec.get("thaw_code", ""),
        "nev": rec.get("product_name", ""),
        "kategoria": rec.get("category", "") or "",
        "fog": dt(rec.get("label_consume_until") or rec.get("consume_until")),
        "kiolv": dt(rec.get("label_thawed_at") or rec.get("thawed_at")),
        "kivet": dt(rec.get("removed_at")),
        "gyari": d(rec.get("factory_expiry")),
        "db": str(rec.get("quantity", 1)),
    }


def build_label_lines(rec: dict, custom_template: str | None) -> list[str]:
    """A matrica sorai. Egyedi sablon esetén helyőrzők: {kod} {nev} {kategoria}
    {fog} {kiolv} {kivet} {gyari} {db}; a sorokat új sor vagy | választja el."""
    tpl = (custom_template or "").strip() or DEFAULT_LABEL_TEMPLATE
    fields = label_fields(rec)

    class _Safe(dict):
        def __missing__(self, key):
            return "{" + key + "}"

    text = tpl.replace("|", "\n").format_map(_Safe(fields))
    return [ln.strip() for ln in text.splitlines() if ln.strip()][:4]
