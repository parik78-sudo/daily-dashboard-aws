"""Stock quotes with no extra libraries, from Yahoo Finance's public chart endpoint.

The endpoint is unofficial and can change or rate-limit. To use a keyed provider
(Finnhub, Alpha Vantage, ...) instead, replace fetch_chart() and keep get_quote()'s output.
"""
import json
import urllib.parse
import urllib.request

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=1y&interval=1d"


def fetch_chart(symbol):
    url = CHART_URL.format(symbol=urllib.parse.quote(symbol))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (daily-dashboard)"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read())
    chart = data.get("chart") or {}
    if chart.get("error"):
        raise RuntimeError(chart["error"].get("description") or "quote lookup failed")
    results = chart.get("result") or []
    if not results:
        raise RuntimeError("no data for symbol")
    return results[0]


def _num(v):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _avg(values):
    return round(sum(values) / len(values), 2) if values else None


def get_quote(holding):
    symbol = holding["symbol"]
    shares, avg_cost = _num(holding.get("shares")), _num(holding.get("avg_cost"))
    q = {"symbol": symbol, "shares": shares, "avg_cost": avg_cost}
    try:
        res = fetch_chart(symbol)
        meta = res.get("meta", {})
        closes = [c for c in (((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []) if c is not None]
        price = _num(meta.get("regularMarketPrice")) or (closes[-1] if closes else None)
        prev = closes[-2] if len(closes) >= 2 else _num(meta.get("previousClose"))
        month = closes[-22:]  # about one trading month
        q.update({
            "name": meta.get("longName") or meta.get("shortName"),
            "currency": meta.get("currency"),
            "price": price,
            "low_52w": _num(meta.get("fiftyTwoWeekLow")),
            "high_52w": _num(meta.get("fiftyTwoWeekHigh")),
            "dma_50": _avg(closes[-50:]) if len(closes) >= 50 else None,
            "dma_200": _avg(closes[-200:]) if len(closes) >= 200 else None,
            "history": [round(c, 2) for c in closes[-30:]],
        })
        if price and prev:
            q["change_pct"] = round((price - prev) / prev * 100, 2)
            if shares:
                q["day_change"] = round((price - prev) * shares, 2)
        if price and month:
            q["month_change_pct"] = round((price - month[0]) / month[0] * 100, 2)
        if price and shares:
            q["value"] = round(shares * price, 2)
            if avg_cost:
                q["invested"] = round(shares * avg_cost, 2)
                q["pl"] = round((price - avg_cost) * shares, 2)
                q["pl_pct"] = round((price - avg_cost) / avg_cost * 100, 2)
    except Exception as e:  # bad symbol, network, rate limit
        q["error"] = str(e)[:200]
    return q


def add_weights(quotes):
    """Share of the portfolio by value, per currency (so INR and USD aren't mixed)."""
    totals = {}
    for q in quotes:
        if q.get("value"):
            totals[q.get("currency")] = totals.get(q.get("currency"), 0) + q["value"]
    for q in quotes:
        total = totals.get(q.get("currency"))
        if q.get("value") and total:
            q["weight_pct"] = round(q["value"] / total * 100, 1)
    return quotes


def get_quotes(holdings):
    return add_weights([get_quote(h) for h in holdings])
