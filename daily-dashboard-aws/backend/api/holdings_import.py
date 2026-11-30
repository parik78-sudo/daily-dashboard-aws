"""Reads a holdings spreadsheet (.csv or .xlsx) with only the standard library.

Works with simple sheets and typical broker exports (Zerodha, Groww, Upstox...): it looks for a
header row in the first 25 rows with a symbol column, a quantity column and an average-cost column.
"""
import csv
import io
import re
import zipfile
import xml.etree.ElementTree as ET

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"

SYMBOL_HEADERS = {"symbol", "ticker", "instrument", "stock", "scrip", "tradingsymbol", "stocksymbol", "nsesymbol", "scripcode", "stockcode"}
QTY_HEADERS = {"qty", "quantity", "shares", "units", "quantityavailable", "noofshares", "netqty", "holdingqty", "totalquantity"}
AVG_HEADERS = {"avgcost", "averagecost", "avgprice", "averageprice", "buyaverage", "buyavg", "buyprice", "costprice", "avgbuyprice", "averagebuyprice", "avgbuycost"}
SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-&^=]{0,19}$")
MAX_ROWS = 500


class ImportError_(ValueError):
    pass


def _norm(h):
    return re.sub(r"[^a-z0-9]", "", str(h or "").lower())


def _number(v):
    if v is None:
        return None
    s = re.sub(r"[^0-9.\-]", "", str(v))
    try:
        return float(s) if s not in ("", "-", ".") else None
    except ValueError:
        return None


# ---------- readers ----------
def _rows_from_csv(data):
    text = data.decode("utf-8-sig", errors="replace")
    dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t") if text.strip() else csv.excel
    return [row for row in csv.reader(io.StringIO(text), dialect)][: MAX_ROWS + 25]


def _col_index(ref):
    letters = re.match(r"[A-Z]+", ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _rows_from_xlsx(data):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ImportError_("That file isn't a valid .xlsx workbook")
    names = set(z.namelist())
    shared = []
    if "xl/sharedStrings.xml" in names:
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
            shared.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))
    # first sheet in workbook order
    sheet_path = "xl/worksheets/sheet1.xml"
    try:
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        first = wb.find("m:sheets/m:sheet", NS)
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        target = next(r.get("Target") for r in rels if r.get("Id") == first.get(REL_NS))
        sheet_path = target.lstrip("/") if target.startswith("/") else "xl/" + target
    except Exception:
        pass
    if sheet_path not in names:
        raise ImportError_("Couldn't find a worksheet in the workbook")
    rows = []
    for row in ET.fromstring(z.read(sheet_path)).iter(f"{{{NS['m']}}}row"):
        r = int(row.get("r") or len(rows) + 1)
        while len(rows) < r - 1:  # keep spreadsheet row numbers when blank rows are left out
            rows.append([])
        cells = {}
        for c in row.findall("m:c", NS):
            t, v = c.get("t"), c.find("m:v", NS)
            if t == "s" and v is not None:
                value = shared[int(v.text)]
            elif t == "inlineStr":
                value = "".join(x.text or "" for x in c.iter(f"{{{NS['m']}}}t"))
            else:
                value = v.text if v is not None else ""
            cells[_col_index(c.get("r", "A1"))] = value
        rows.append([cells.get(i, "") for i in range(max(cells) + 1)] if cells else [])
        if len(rows) > MAX_ROWS + 25:
            break
    return rows


# ---------- mapping ----------
def _find_header(rows):
    for i, row in enumerate(rows[:25]):
        heads = [_norm(h) for h in row]
        sym = next((j for j, h in enumerate(heads) if h in SYMBOL_HEADERS), None)
        qty = next((j for j, h in enumerate(heads) if h in QTY_HEADERS or h.startswith("qty")), None)
        avg = next((j for j, h in enumerate(heads) if h in AVG_HEADERS), None)
        if sym is not None and qty is not None:
            return i, sym, qty, avg
    raise ImportError_("Couldn't find the columns. Use headers like Symbol, Quantity and Avg cost.")


def normalise_symbol(raw, default_suffix):
    s = str(raw or "").strip().upper().replace(" ", "")
    s = re.sub(r"-(EQ|BE|BZ|SM)$", "", s)  # NSE series suffixes in broker exports
    if s and "." not in s and default_suffix:
        s += default_suffix
    return s


def parse(filename, data, default_suffix=".NS"):
    name = (filename or "").lower()
    if name.endswith(".csv"):
        rows = _rows_from_csv(data)
    elif name.endswith(".xlsx"):
        rows = _rows_from_xlsx(data)
    else:
        raise ImportError_("Upload a .xlsx or .csv file")

    start, sym_i, qty_i, avg_i = _find_header(rows)
    merged, skipped = {}, []
    for n, row in enumerate(rows[start + 1:], start=start + 2):
        cell = lambda i: row[i] if i is not None and i < len(row) else None  # noqa: E731
        raw_symbol = cell(sym_i)
        if not str(raw_symbol or "").strip():
            continue
        symbol = normalise_symbol(raw_symbol, default_suffix)
        qty, avg = _number(cell(qty_i)), _number(cell(avg_i))
        if not SYMBOL_RE.match(symbol) or not qty or qty <= 0:
            skipped.append(f"row {n}: {str(raw_symbol)[:30]}")
            continue
        prev = merged.get(symbol)
        if prev:  # same stock on two rows: add up, weighted average cost
            total = prev["shares"] + qty
            if prev["avg_cost"] is not None and avg is not None:
                prev["avg_cost"] = round((prev["avg_cost"] * prev["shares"] + avg * qty) / total, 4)
            prev["shares"] = total
        else:
            merged[symbol] = {"symbol": symbol, "shares": qty, "avg_cost": avg}
        if len(merged) > MAX_ROWS:
            raise ImportError_(f"Too many rows (max {MAX_ROWS})")
    if not merged:
        raise ImportError_("No holdings found under the header row")
    return sorted(merged.values(), key=lambda h: h["symbol"]), skipped
