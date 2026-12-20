#!/usr/bin/env python3
"""PUBLIC MARKET-DATA TEST ONLY. No API keys, account endpoints, or orders."""
import json, time, subprocess, urllib.parse, urllib.request, urllib.error
from pathlib import Path
from datetime import datetime, timezone

BASE = "https://data-api.binance.vision"
STATE = Path("data/state.json")
INTERVAL = "5m"
MAX_COINS = 100
MIN_QUOTE_VOLUME = 1_000_000
SCAN_SECONDS = 60
SESSION_HOURS = 5.7
EXCLUDED = {"USDC","FDUSD","TUSD","USDP","DAI","BUSD","EUR","UST","USDT"}

def stamp():
    return datetime.now(timezone.utc).isoformat()

def api(path, params=None):
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent":"BinanceMarketDataMonitor/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")[:300]
        if exc.code == 451:
            raise RuntimeError("Binance HTTP 451: runner location is not eligible; stopped without VPN/proxy.")
        raise RuntimeError(f"Binance HTTP {exc.code}: {body}")

def ema(values, period):
    if len(values) < period:
        return []
    k = 2 / (period + 1)
    out = [sum(values[:period]) / period]
    for value in values[period:]:
        out.append(value * k + out[-1] * (1-k))
    return out

def rsi(values, period=14):
    if len(values) < period + 1:
        return None
    diffs = [values[i] - values[i-1] for i in range(1, len(values))]
    gain = sum(max(x, 0) for x in diffs[:period]) / period
    loss = sum(max(-x, 0) for x in diffs[:period]) / period
    for x in diffs[period:]:
        gain = (gain * (period-1) + max(x, 0)) / period
        loss = (loss * (period-1) + max(-x, 0)) / period
    return 100.0 if loss == 0 else 100 - 100 / (1 + gain/loss)

def macd_hist(values):
    fast, slow = ema(values, 12), ema(values, 26)
    if not fast or not slow:
        return None
    line = [a-b for a,b in zip(fast[14:], slow)]
    signal = ema(line, 9)
    return None if not signal else line[-1] - signal[-1]

def symbols():
    info = api("/api/v3/exchangeInfo")
    tickers = api("/api/v3/ticker/24hr")
    allowed = {x["symbol"] for x in info["symbols"]
        if x.get("status") == "TRADING" and x.get("isSpotTradingAllowed")
        and x.get("quoteAsset") == "USDT" and x.get("baseAsset") not in EXCLUDED
        and not x.get("baseAsset", "").endswith(("UP","DOWN","BULL","BEAR"))}
    ranked = [x for x in tickers if x["symbol"] in allowed
        and float(x.get("quoteVolume", 0)) >= MIN_QUOTE_VOLUME]
    ranked.sort(key=lambda x: float(x["quoteVolume"]), reverse=True)
    return ranked[:MAX_COINS]

def analyse(ticker):
    symbol = ticker["symbol"]
    rows = api("/api/v3/klines", {"symbol":symbol, "interval":INTERVAL, "limit":100})
    now_ms = int(time.time()*1000)
    rows = [r for r in rows if int(r[6]) < now_ms]
    closes = [float(r[4]) for r in rows]
    volumes = [float(r[5]) for r in rows]
    if len(closes) < 40:
        return None
    e9, e21 = ema(closes,9), ema(closes,21)
    rv, mh = rsi(closes), macd_hist(closes)
    avg_volume = sum(volumes[-21:-1]) / 20
    volume_ratio = volumes[-1] / avg_volume if avg_volume else 0
    bullish = bool(e9[-1] > e21[-1] and e21[-1] > e21[-2]
        and rv is not None and 52 <= rv <= 70 and mh is not None and mh > 0
        and volumes[-1] > avg_volume)
    bearish = bool(e9[-1] < e21[-1] and e21[-1] < e21[-2]
        and rv is not None and rv < 48 and mh is not None and mh < 0)
    spread = (e9[-1] / e21[-1] - 1) * 100 if e21[-1] else 0
    score = abs(spread)*10 + min(volume_ratio,5)*2 + max(0,1-abs((rv or 50)-50)/20)
    return {"symbol":symbol,"price":closes[-1],"rsi":round(rv,2) if rv is not None else None,
        "ema9":round(e9[-1],8),"ema21":round(e21[-1],8),
        "macd":"BULLISH" if mh and mh>0 else "BEARISH" if mh and mh<0 else "NEUTRAL",
        "macd_histogram":round(mh,10) if mh is not None else None,
        "volume_ratio":round(volume_ratio,3),"change_pct":float(ticker.get("priceChangePercent",0)),
        "score":round(score,3),"bullish":bullish,"bearish":bearish,
        "signal":"BULLISH PASS" if bullish else "BEARISH WATCH" if bearish else "WATCH / NO SIGNAL"}

def save(data):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(STATE)

def publish_snapshot():
    # Publish dashboard data periodically; never includes secrets or account data.
    subprocess.run(["git", "add", "data/state.json"], check=False)
    changed = subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode != 0
    if changed:
        subprocess.run(["git", "commit", "-m", "Update market data dashboard"], check=False)
        subprocess.run(["git", "push"], check=False)

def main():
    start = time.time()
    end = start + SESSION_HOURS*3600
    state = {"mode":"MARKET_DATA_ONLY","bot_status":"MARKET DATA TEST RUNNING",
        "execution_enabled":False,"orders_submitted":0,"positions":[],"trades":[],
        "cooldowns":{},"watchlist":{"bullish":[],"bearish":[]},
        "session_started":stamp(),"session_ended":None,"last_update":stamp()}
    save(state)
    last_publish = 0
    print("MARKET DATA ONLY — REAL TRADING DISABLED — NO API KEY USED")
    while time.time() < end:
        try:
            tickers = symbols()
            results = []
            for ticker in tickers:
                try:
                    item = analyse(ticker)
                    if item:
                        results.append(item)
                except Exception as exc:
                    print("SYMBOL DATA ERROR", ticker.get("symbol"), str(exc)[:120])
            bulls = sorted((x for x in results if x["bullish"]), key=lambda x:x["score"], reverse=True)
            bears = sorted((x for x in results if x["bearish"]), key=lambda x:x["score"], reverse=True)
            btc = next((x for x in results if x["symbol"]=="BTCUSDT"), None)
            state.update({"bot_status":"MARKET DATA CONNECTED","mode":"MARKET_DATA_ONLY",
                "execution_enabled":False,"orders_submitted":0,"scan_count":len(results),
                "btc_market":"BULLISH" if btc and btc["ema9"]>btc["ema21"] else "BEARISH" if btc else "DATA UNAVAILABLE",
                "watchlist":{"bullish":bulls[:5],"bearish":bears[:5],"all":results,"updated_at":stamp()},
                "market":{"scan_count":len(results),"bullish_count":len(bulls),"bearish_count":len(bears),
                    "btc_market":"BULLISH" if btc and btc["ema9"]>btc["ema21"] else "BEARISH" if btc else "DATA UNAVAILABLE",
                    "updated_at":stamp()},"last_update":stamp(),"last_error":None})
            save(state)
            if time.time() - last_publish >= 300:
                publish_snapshot()
                last_publish = time.time()
            print(stamp(),"scanned",len(results),"bullish",len(bulls),"bearish",len(bears),"ORDERS=0")
        except Exception as exc:
            state.update({"bot_status":"MARKET DATA ERROR","last_error":str(exc)[:300],"last_update":stamp()})
            save(state)
            print("MARKET DATA ERROR:",str(exc)[:300])
            if "451" in str(exc):
                raise
        time.sleep(SCAN_SECONDS)
    state.update({"bot_status":"MARKET DATA SESSION FINISHED","session_ended":stamp(),"last_update":stamp()})
    save(state)
    publish_snapshot()
    print("Market-data session ended. Orders submitted: 0")

if __name__ == "__main__":
    main()
