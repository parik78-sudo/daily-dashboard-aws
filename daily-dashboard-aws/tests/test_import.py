import io

import pytest
from openpyxl import Workbook

from api import holdings_import as hi


def xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_broker_export_with_preamble_and_series_suffix():
    data = xlsx([
        ["Holdings statement as on 28-11-2026"],
        [],
        ["Instrument", "Qty.", "Avg. cost", "LTP"],
        ["RELIANCE-EQ", 25, 2450, 2512.75],
        ["INFY", 60, 1380, 1842.1],
        ["INFY", 40, 1480, 1842.1],
        ["", None, None, None],
        ["Total", None, None, None],
    ])
    items, skipped = hi.parse("holdings.xlsx", data)
    by = {h["symbol"]: h for h in items}
    assert set(by) == {"RELIANCE.NS", "INFY.NS"}
    assert by["INFY.NS"]["shares"] == 100 and by["INFY.NS"]["avg_cost"] == 1420.0
    assert skipped == ["row 8: Total"]


def test_csv_semicolons_and_us_tickers_without_suffix():
    data = "Ticker;Shares;Average price\nAAPL.US;3;180,5\nTCS.NS;2;3420\n".encode()
    items, _ = hi.parse("h.csv", data, default_suffix=".NS")
    assert [h["symbol"] for h in items] == ["AAPL.US", "TCS.NS"]


def test_no_suffix_option():
    items, _ = hi.parse("h.csv", b"symbol,qty\nAAPL,1\n", default_suffix="")
    assert items[0]["symbol"] == "AAPL" and items[0]["avg_cost"] is None


def test_missing_columns_is_a_clear_error():
    with pytest.raises(hi.ImportError_, match="Couldn't find the columns"):
        hi.parse("h.csv", b"name,price\nfoo,1\n")
    with pytest.raises(hi.ImportError_):
        hi.parse("h.xlsx", b"not a zip")
