#!/usr/bin/env python3
"""Binance Spot LONG-only bot. Paper Constitution V1.1 rules, live execution gated OFF by default."""
import base64
import os, sys, time, json, base64, math, urllib.parse, urllib.request, urllib.error, traceback
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from pathlib import Path
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from decimal import Decimal, ROUND_DOWN

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "data" / "state.json"
STOP_FILE = ROOT / "STOP"
PUBLIC_BASE_URL = "https://data-api.binance.vision"
PRIVATE_BASE_URL = "https://api-gcp.binance.com"
P2P_URL = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"

KEY = os.getenv("BINANCE_API_KEY", "")
PRIVATE_KEY_PEM = os.getenv("BINANCE_PRIVATE_KEY", "").replace("\\n", "\n")
PRIVATE_KEY = None
if PRIVATE_KEY_PEM.strip():
    try:
        PRIVATE_KEY = load_pem_private_key(PRIVATE_KEY_PEM.encode("utf-8"), password=None)
    except Exception as exc:
        raise RuntimeError("BINANCE_PRIVATE_KEY is not a valid unencrypted PEM private key.") from exc
    if PRIVATE_KEY.__class__.__name__ != "Ed25519PrivateKey":
        raise RuntimeError("BINANCE_PRIVATE_KEY must be an Ed25519 private key.")
LIVE_ENABLED = os.getenv("LIVE_TRADING_ENABLED", "false").lower() == "true"
LIVE_ACK = os.getenv("LIVE_TRADING_ACK", "")
MARKET_DATA_ONLY = os.getenv("MARKET_DATA_ONLY", "true").lower() == "true"

INTERVAL = "5m"
MAX_COINS = int(os.getenv("MAX_COINS", "100"))
MAX_POSITIONS = 1
POSITION_FRACTION = Decimal("0.90")
MIN_QUOTE_VOLUME = 1_000_000.0
FEE_RATE = 0.001
SCAN_SECONDS = int(os.getenv("CHECK_INTERVAL", "15"))
SESSION_HOURS = float(os.getenv("SESSION_HOURS", "5.7"))
COOLDOWN_HOURS = 3
TOP_WATCHLIST = 30
P2P_CACHE_SECONDS = 45
TZ = ZoneInfo("Asia/Kolkata")
EXCLUDED_BASES = {
    "USDC","FDUSD","TUSD","USDP","DAI","EUR","BUSD","UST","USDE","USDS",
    "USDD","AEUR","EURI","USDT","USD1","RLUSD","BFUSD","XUSD"
}
EXCLUDED_WORDS = ("UP", "DOWN", "BULL", "BEAR")
_currency_cache = {"data": None, "fetched_at": 0}
_filter_cache = {}

def now_utc():
    return datetime.now(timezone.utc)

def iso(dt=None):
    return (dt or now_utc()).isoformat()

def safe_float(value, default=0.0):
    try:
        x = float(value)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError, OverflowError):
        return default

def dec(value):
    return Decimal(str(value))

class BinanceError(RuntimeError):
    pass

class RestrictedLocationError(BinanceError):
    pass

def http_json(url, timeout=20, payload=None, headers=None):
    data = None
    request_headers = {
        "User-Agent": "Mozilla/5.0 BinanceConstitutionLiveBot/1.1",
        "Accept": "application/json"
    }
    if headers:
        request_headers.update(headers)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers.update({
            "Content-Type": "application/json",
            "Origin": "https://p2p.binance.com",
            "Referer": "https://p2p.binance.com/"
        })
    req = urllib.request.Request(
        url, data=data, headers=request_headers,
        method="POST" if data is not None else "GET"
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")[:500]
        if exc.code == 451:
            raise RestrictedLocationError(
                f"HTTP 451 from {urllib.parse.urlsplit(url).netloc}{urllib.parse.urlsplit(url).path}: Binance rejected this runner location. Stopping without VPN/proxy bypass."
            ) from exc
        raise BinanceError(f"HTTP {exc.code}: {body}") from exc

# Binance signed-request clock correction. Use server time rather than
# trusting the GitHub runner/device clock, which may drift.
_SERVER_TIME_OFFSET_MS = 0
_SERVER_TIME_SYNCED_AT = 0.0
_SERVER_TIME_REFRESH_SECONDS = 30
_RECV_WINDOW_MS = 10000

def sync_binance_time(force=False):
    """Refresh the local clock offset using Binance server time and RTT midpoint."""
    global _SERVER_TIME_OFFSET_MS, _SERVER_TIME_SYNCED_AT
    monotonic_now = time.monotonic()
    if (not force and _SERVER_TIME_SYNCED_AT
            and monotonic_now - _SERVER_TIME_SYNCED_AT < _SERVER_TIME_REFRESH_SECONDS):
        return _SERVER_TIME_OFFSET_MS

    url = PRIVATE_BASE_URL + "/api/v3/time"
    headers = {"User-Agent": "BinanceConstitutionLiveBot/1.1", "Accept": "application/json"}
    started_ms = int(time.time() * 1000)
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        finished_ms = int(time.time() * 1000)
        server_ms = int(payload["serverTime"])
        midpoint_ms = (started_ms + finished_ms) // 2
        _SERVER_TIME_OFFSET_MS = server_ms - midpoint_ms
        _SERVER_TIME_SYNCED_AT = time.monotonic()
        print("BINANCE TIME SYNC: offset_ms=", _SERVER_TIME_OFFSET_MS,
              "rtt_ms=", finished_ms - started_ms)
        return _SERVER_TIME_OFFSET_MS
    except urllib.error.HTTPError as exc:
        _SERVER_TIME_SYNCED_AT = 0.0
        if exc.code == 451:
            raise RestrictedLocationError(
                "Binance HTTP 451 from the official account API endpoint. This runner location is not eligible; no VPN/proxy bypass attempted."
            ) from exc
        body = exc.read().decode(errors="replace")[:300]
        raise BinanceError("Could not synchronize Binance server time: HTTP " + str(exc.code) + ": " + body) from exc
    except Exception as exc:
        _SERVER_TIME_SYNCED_AT = 0.0
        raise BinanceError("Could not synchronize Binance server time: " + str(exc)[:200]) from exc

def request(path, params=None, signed=False, method="GET"):
    base_url = PRIVATE_BASE_URL if signed else PUBLIC_BASE_URL
    headers = {"User-Agent": "BinanceConstitutionLiveBot/1.1"}
    if signed:
        if not KEY or PRIVATE_KEY is None:
            raise BinanceError("Missing BINANCE_API_KEY / BINANCE_PRIVATE_KEY (Ed25519).")
        headers["X-MBX-APIKEY"] = KEY
        # Retry exactly once only when Binance explicitly rejects the timestamp.
        for attempt in range(2):
            sync_binance_time(force=(attempt > 0))
            p = dict(params or {})
            p["timestamp"] = int(time.time() * 1000) + _SERVER_TIME_OFFSET_MS
            p["recvWindow"] = _RECV_WINDOW_MS
            query = urllib.parse.urlencode(p)
            try:
                signature = base64.b64encode(PRIVATE_KEY.sign(query.encode("ascii"))).decode("ascii")
            except Exception as exc:
                raise BinanceError("Ed25519 request signing failed.") from exc
            signed_query = query + "&signature=" + urllib.parse.quote(signature, safe="")
            url = base_url + path + (("?" + signed_query) if signed_query else "")
            data = b"" if method in ("POST", "PUT", "DELETE") else None
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=20) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                body = exc.read().decode(errors="replace")[:500]
                if exc.code == 451:
                    raise RestrictedLocationError(
                        "Binance HTTP 451: this runner location is not eligible. "
                        "Stopping without VPN/proxy bypass."
                    ) from exc
                try:
                    error_payload = json.loads(body)
                except Exception:
                    error_payload = {}
                if error_payload.get("code") == -1021 and attempt == 0:
                    print("BINANCE TIMESTAMP REJECTED; RESYNCING CLOCK AND RETRYING ONCE.")
                    continue
                raise BinanceError(f"Binance HTTP {exc.code}: {body}") from exc
        raise BinanceError("Binance timestamp synchronization retry failed.")
    else:
        query = urllib.parse.urlencode(dict(params or {}))
        url = base_url + path + (("?" + query) if query else "")
        req = urllib.request.Request(url, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")[:500]
            if exc.code == 451:
                raise RestrictedLocationError(
                    "Binance HTTP 451: this runner location is not eligible. "
                    "Stopping without VPN/proxy bypass."
                ) from exc
            raise BinanceError(f"Binance HTTP {exc.code}: {body}") from exc

def public(path, params=None):
    return request(path, params, signed=False)

def private(path, params=None, method="GET"):
    return request(path, params, signed=True, method=method)

# Keep the paper bot's Binance P2P USD/INR reference converter unchanged.
def fetch_p2p_prices(trade_type, trans_amount="1000"):
    payload = {
        "page": 1, "rows": 20, "payTypes": [],
        "asset": "USDT", "fiat": "INR", "tradeType": trade_type,
        "transAmount": trans_amount, "publisherType": None
    }
    response = http_json(P2P_URL, timeout=20, payload=payload)
    if not isinstance(response, dict) or not response.get("success"):
        raise ValueError("BINANCE_P2P_UNSUCCESSFUL_RESPONSE")
    ads = response.get("data")
    if not isinstance(ads, list):
        raise ValueError("BINANCE_P2P_ADS_MISSING")
    prices = []
    for row in ads:
        adv = row.get("adv") or {}
        price = safe_float(adv.get("price"), 0)
        minimum = safe_float(adv.get("minSingleTransAmount"), 0)
        maximum = safe_float(adv.get("maxSingleTransAmount"), float("inf"))
        if price <= 0:
            continue
        if minimum and minimum > safe_float(trans_amount):
            continue
        if maximum and maximum < safe_float(trans_amount):
            continue
        prices.append(price)
    if not prices:
        raise ValueError("NO_ELIGIBLE_BINANCE_P2P_ADS_" + trade_type)
    prices.sort(reverse=(trade_type == "BUY"))
    selected = sorted(prices[:5])
    middle = len(selected) // 2
    reference = selected[middle] if len(selected) % 2 else (selected[middle-1] + selected[middle]) / 2
    return reference, len(prices)

def get_fiat_usdt_inr():
    current_time = time.time()
    cached = _currency_cache.get("data")
    cache_age = current_time - _currency_cache.get("fetched_at", 0)
    if cached and cache_age < P2P_CACHE_SECONDS:
        result = dict(cached)
        result["cache_used"] = True
        result["cache_age_seconds"] = int(cache_age)
        return result
    try:
        buy_rate, buy_count = fetch_p2p_prices("SELL")
        sell_rate, sell_count = fetch_p2p_prices("BUY")
        if buy_rate <= 0 or sell_rate <= 0:
            raise ValueError("INVALID_BINANCE_P2P_RATE")
        mid_rate = (buy_rate + sell_rate) / 2
        result = {
            "buy": buy_rate, "sell": sell_rate, "mid": mid_rate,
            "usdt_inr": mid_rate, "source": "BINANCE P2P PUBLIC ADS",
            "source_url": P2P_URL, "available": True,
            "status": "LIVE_P2P_INDICATIVE",
            "rate_type": "LIVE_P2P_AD_REFERENCE_NOT_SPOT_ORDER_BOOK",
            "reference_order_inr": 1000,
            "buy_ads_count": buy_count, "sell_ads_count": sell_count,
            "buy_quality": "MEDIAN_OF_BEST_5_ELIGIBLE_ADS",
            "sell_quality": "MEDIAN_OF_BEST_5_ELIGIBLE_ADS",
            "fetched_at": iso(),
            "fetched_at_ist": now_utc().astimezone(TZ).isoformat(),
            "cache_used": False, "cache_age_seconds": 0, "error": None
        }
        _currency_cache.update({"data": result, "fetched_at": current_time})
        return dict(result)
    except Exception as exc:
        error = type(exc).__name__ + ": " + str(exc)[:200]
        print("BINANCE P2P ERROR:", error)
        return {
            "buy": None, "sell": None, "mid": None, "usdt_inr": None,
            "source": "BINANCE P2P PUBLIC ADS", "source_url": P2P_URL,
            "available": False, "status": "UNAVAILABLE",
            "rate_type": "LIVE_P2P_AD_REFERENCE",
            "cache_used": False, "error": error, "updated_at": iso()
        }

def load_state():
    if STATE_FILE.exists():
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise BinanceError("Invalid state JSON; refusing to continue.")
    else:
        state = {}
    defaults = {
        "mode": "MARKET_DATA_ONLY", "bot_status": "STARTING",
        "positions": [], "cooldowns": {}, "trades": [],
        "watchlist": {"all": []}, "scan_count": 0,
        "orders_submitted": 0, "execution_enabled": False,
        "last_update": None, "last_error": None
    }
    for key, value in defaults.items():
        state.setdefault(key, value)
    if not isinstance(state["positions"], list) or not isinstance(state["cooldowns"], dict):
        raise BinanceError("Invalid position/cooldown state; refusing to continue.")
    if not isinstance(state["trades"], list):
        state["trades"] = []
    if not isinstance(state["watchlist"], dict):
        state["watchlist"] = {"all": []}
    state["watchlist"].setdefault("all", [])
    for pos in state["positions"]:
        pos.setdefault("original_quantity", pos.get("quantity", "0"))
        pos.setdefault("highest_price_usdt", pos.get("entry_price_usdt", "0"))
        pos.setdefault("trailing_active", False)
        pos.setdefault("trailing_stop_usdt", None)
        pos.setdefault("stop_50_done", False)
        pos.setdefault("stop_75_done", False)
    return state

def save_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    tmp.replace(STATE_FILE)

def ema(values, period):
    if len(values) < period:
        return []
    k = 2.0 / (period + 1.0)
    out = [sum(values[:period]) / period]
    for value in values[period:]:
        out.append(value * k + out[-1] * (1.0 - k))
    return out

def rsi(values, period=14):
    if len(values) < period + 1:
        return None
    gains, losses = [], []
    for i in range(1, period + 1):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))
    avg_gain, avg_loss = sum(gains) / period, sum(losses) / period
    for i in range(period + 1, len(values)):
        change = values[i] - values[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(change, 0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-change, 0)) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))

def macd_histogram(values):
    e12, e26 = ema(values, 12), ema(values, 26)
    if not e12 or not e26:
        return None
    aligned12 = e12[14:]
    if len(aligned12) < 9:
        return None
    line = [a - b for a, b in zip(aligned12, e26)]
    signal = ema(line, 9)
    return None if not signal else line[-1] - signal[-1]

def get_klines(symbol, limit=100):
    rows = public("/api/v3/klines", {"symbol": symbol, "interval": INTERVAL, "limit": limit})
    now_ms = int(time.time() * 1000)
    return [row for row in rows if int(row[6]) < now_ms]

def analyse_symbol(symbol, current_price, ticker_change, quote_volume):
    rows = get_klines(symbol, 100)
    if len(rows) < 35:
        return None
    closes = [float(row[4]) for row in rows]
    volumes = [float(row[5]) for row in rows]
    e9, e21 = ema(closes, 9), ema(closes, 21)
    if len(e9) < 2 or len(e21) < 2:
        return None
    current_rsi = rsi(closes, 14)
    hist = macd_histogram(closes)
    avg_vol = sum(volumes[-21:-1]) / 20
    checks = {
        "ema9_above_ema21": e9[-1] > e21[-1],
        "ema21_rising": e21[-1] > e21[-2],
        "rsi_52_to_70": current_rsi is not None and 52 <= current_rsi <= 70,
        "macd_histogram_positive": hist is not None and hist > 0,
        "volume_confirmation": volumes[-1] > avg_vol
    }
    eligible = all(checks.values())
    ema_spread_pct = ((e9[-1] / e21[-1] - 1) * 100) if e21[-1] > 0 else 0
    volume_ratio = volumes[-1] / avg_vol if avg_vol > 0 else 0
    rsi_strength = max(0, 1 - abs(current_rsi - 60) / 20) if current_rsi is not None else 0
    score = max(0, ema_spread_pct) * 10 + min(volume_ratio, 5) * 2 + rsi_strength + (1 if hist is not None and hist > 0 else 0)
    return {
        "symbol": symbol, "price": current_price, "rsi": current_rsi,
        "ema9": e9[-1], "ema21": e21[-1],
        "macd": "BULLISH" if hist is not None and hist > 0 else "BEARISH" if hist is not None and hist < 0 else "NEUTRAL",
        "macd_histogram": hist, "volume_ratio": volume_ratio,
        "change_pct": ticker_change, "quote_volume_usdt": quote_volume,
        "score": score, "buy_pass": eligible,
        "signal": "BUY PASS" if eligible else "ENTRY_RULES_NOT_MET",
        "checks": checks, "reason": "ALL_ENTRY_RULES_PASSED" if eligible else "ENTRY_RULES_NOT_MET"
    }

def get_market_snapshot():
    info = public("/api/v3/exchangeInfo")
    tickers = public("/api/v3/ticker/24hr")
    allowed = {
        x["symbol"] for x in info.get("symbols", [])
        if x.get("status") == "TRADING" and x.get("isSpotTradingAllowed")
        and x.get("quoteAsset") == "USDT"
        and x.get("baseAsset") not in EXCLUDED_BASES
        and not any(word in x.get("baseAsset", "") for word in EXCLUDED_WORDS)
    }
    candidates = [
        x for x in tickers if x.get("symbol") in allowed
        and safe_float(x.get("quoteVolume")) >= MIN_QUOTE_VOLUME
    ]
    candidates.sort(key=lambda x: safe_float(x.get("quoteVolume")), reverse=True)
    return candidates[:MAX_COINS]

def btc_is_bearish():
    rows = get_klines("BTCUSDT", 100)
    closes = [float(row[4]) for row in rows]
    e9, e21 = ema(closes, 9), ema(closes, 21)
    hist = macd_histogram(closes)
    valid = len(rows) >= 35 and len(e9) >= 2 and len(e21) >= 2 and hist is not None
    bearish = True  # fail-closed: unavailable BTC data blocks new entries
    if valid:
        bearish = bool(e9[-1] < e21[-1] and e21[-1] <= e21[-2] and hist < 0)
    return bearish, {
        "status": "VALID" if valid else "UNAVAILABLE_BLOCKED",
        "ema9": e9[-1] if e9 else None, "ema21": e21[-1] if e21 else None,
        "macd_histogram": hist,
        "ema21_rising": bool(e21 and len(e21) >= 2 and e21[-1] > e21[-2])
    }

def in_cooldown(state, symbol):
    expiry_text = state["cooldowns"].get(symbol)
    if not expiry_text:
        return False
    try:
        expiry = datetime.fromisoformat(str(expiry_text).replace("Z", "+00:00"))
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        return now_utc() < expiry.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return False

def account_balances():
    data = private("/api/v3/account", {"omitZeroBalances": "true"})
    return {x["asset"]: dec(x["free"]) for x in data.get("balances", [])}

def read_only_wallet_snapshot(fiat):
    """Read Binance Spot wallet balances only; never places or modifies orders."""
    if not KEY or PRIVATE_KEY is None:
        return {
            "available": False, "status": "API_KEYS_NOT_CONFIGURED",
            "total_usdt": None, "free_usdt": None, "locked_usdt": None, "assets": [],
            "usdt_inr": safe_float(fiat.get("mid")) if fiat.get("available") else None,
            "total_inr": None, "free_inr": None, "locked_inr": None,
            "updated_at": iso(), "error": "Add BINANCE_API_KEY and BINANCE_PRIVATE_KEY GitHub Actions secrets."
        }
    try:
        data = private("/api/v3/account", {"omitZeroBalances": "true"})
        balances = data.get("balances", [])
        usdt = next((x for x in balances if x.get("asset") == "USDT"), {})
        free = dec(usdt.get("free", "0"))
        locked = dec(usdt.get("locked", "0"))
        total = free + locked
        rate = safe_float(fiat.get("mid")) if fiat.get("available") else 0.0
        return {
            "available": True, "status": "READ_ONLY_CONNECTED",
            "total_usdt": str(total), "free_usdt": str(free),
            "locked_usdt": str(locked),
            "assets": [{ "asset": x.get("asset"), "free": x.get("free", "0"), "locked": x.get("locked", "0") } for x in balances if dec(x.get("free", "0")) + dec(x.get("locked", "0")) > 0],
            "usdt_inr": rate or None,
            "total_inr": round(float(total) * rate, 2) if rate > 0 else None,
            "free_inr": round(float(free) * rate, 2) if rate > 0 else None,
            "locked_inr": round(float(locked) * rate, 2) if rate > 0 else None,
            "updated_at": iso(), "error": None
        }
    except Exception as exc:
        return {
            "available": False, "status": "ACCOUNT_READ_ERROR",
            "total_usdt": None, "free_usdt": None, "locked_usdt": None,
            "usdt_inr": safe_float(fiat.get("mid")) if fiat.get("available") else None,
            "total_inr": None, "free_inr": None, "locked_inr": None,
            "updated_at": iso(), "error": type(exc).__name__ + ": " + str(exc)[:200]
        }

def symbol_filters(symbol):
    if symbol in _filter_cache:
        return _filter_cache[symbol]
    info = public("/api/v3/exchangeInfo", {"symbol": symbol})
    spec = info["symbols"][0]
    filters = {x["filterType"]: x for x in spec["filters"]}
    lot = filters["LOT_SIZE"]
    step = dec(lot["stepSize"])
    min_qty = dec(lot["minQty"])
    notional_filter = filters.get("NOTIONAL") or filters.get("MIN_NOTIONAL") or {}
    min_notional = dec(notional_filter.get("minNotional", "0"))
    result = (step, min_qty, min_notional)
    _filter_cache[symbol] = result
    return result

def round_down(value, step):
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step

def parse_fills(order):
    fills = order.get("fills", [])
    quantity = sum((dec(x["qty"]) for x in fills), Decimal("0"))
    quote = sum((dec(x["qty"]) * dec(x["price"]) for x in fills), Decimal("0"))
    commissions = {}
    for item in fills:
        asset = item.get("commissionAsset", "UNKNOWN")
        commissions[asset] = commissions.get(asset, Decimal("0")) + dec(item.get("commission", "0"))
    average = quote / quantity if quantity > 0 else Decimal("0")
    return quantity, average, {k: str(v) for k, v in commissions.items()}

def market_order(symbol, side, params):
    response = private("/api/v3/order", {
        "symbol": symbol, "side": side, "type": "MARKET",
        "newOrderRespType": "FULL", **params
    }, method="POST")
    return response

def save_trade(state, side, symbol, qty, price, fees, reason, order_id, pnl_quote=None):
    state["trades"].append({
        "time": iso(), "side": side, "symbol": symbol,
        "quantity": str(qty), "price_quote": str(price),
        "quote_asset": "USDT", "fees": fees, "reason": reason,
        "order_id": order_id, "realised_pnl_usdt": str(pnl_quote) if pnl_quote is not None else None,
        "mode": "BINANCE_SPOT_LIVE"
    })
    state["trades"] = state["trades"][-500:]

def execute_buy(state, symbol, fiat):
    if not fiat.get("available") or safe_float(fiat.get("buy")) <= 0:
        print("BUY BLOCKED: INR reference unavailable")
        return False
    if state["positions"]:
        return False
    balances = account_balances()
    free_usdt = balances.get("USDT", Decimal("0"))
    spend = free_usdt * POSITION_FRACTION
    step, min_qty, min_notional = symbol_filters(symbol)
    price = dec(public("/api/v3/ticker/price", {"symbol": symbol})["price"])
    if spend <= 0 or spend < min_notional:
        print("BUY BLOCKED: available USDT is zero or below Binance minimum notional")
        return False
    if price <= 0:
        raise BinanceError("Invalid live buy price.")
    order = market_order(symbol, "BUY", {"quoteOrderQty": format(spend, "f")})
    filled, average, fees = parse_fills(order)
    if filled <= 0 or average <= 0:
        raise BinanceError("BUY order returned no confirmed fills.")
    position = {
        "symbol": symbol, "quantity": str(filled), "original_quantity": str(filled),
        "entry_price_usdt": str(average), "entry_time": iso(),
        "highest_price_usdt": str(average), "trailing_active": False,
        "trailing_stop_usdt": None, "stop_50_done": False, "stop_75_done": False,
        "entry_fees": fees, "buy_order_id": order.get("orderId"),
        "entry_usdt_inr_reference": safe_float(fiat.get("buy"))
    }
    state["positions"] = [position]
    save_trade(state, "BUY", symbol, filled, average, fees, "MOMENTUM_ENTRY", order.get("orderId"))
    state["orders_submitted"] = int(state.get("orders_submitted", 0)) + 1
    save_state(state)
    print("LIVE BUY FILLED", symbol, "quantity", filled, "average", average, "fees", fees)
    return True

def execute_sell(state, position, quantity, reason):
    symbol = position["symbol"]
    step, min_qty, min_notional = symbol_filters(symbol)
    requested = round_down(min(dec(quantity), dec(position["quantity"])), step)
    base_asset = symbol[:-4] if symbol.endswith("USDT") else None
    available = account_balances().get(base_asset, Decimal("0")) if base_asset else requested
    quantity_to_sell = min(requested, round_down(available, step))
    if quantity_to_sell < min_qty:
        print("SELL BLOCKED: free base balance below Binance LOT_SIZE minimum", symbol)
        return False
    order = market_order(symbol, "SELL", {"quantity": format(quantity_to_sell, "f")})
    filled, average, fees = parse_fills(order)
    if filled <= 0 or average <= 0:
        raise BinanceError("SELL order returned no confirmed fills.")
    entry = dec(position["entry_price_usdt"])
    gross_pnl = (average - entry) * filled
    save_trade(state, "SELL", symbol, filled, average, fees, reason, order.get("orderId"), gross_pnl)
    remaining = max(Decimal("0"), dec(position["quantity"]) - filled)
    position["quantity"] = str(remaining)
    state["orders_submitted"] = int(state.get("orders_submitted", 0)) + 1
    if remaining <= 0:
        state["positions"] = []
    save_state(state)
    print("LIVE SELL FILLED", symbol, reason, "quantity", filled, "average", average, "gross PnL before fees", gross_pnl, "fees", fees)
    return True

def manage_position(state):
    if not state["positions"]:
        return
    position = state["positions"][0]
    symbol = position["symbol"]
    price = dec(public("/api/v3/ticker/price", {"symbol": symbol})["price"])
    entry = dec(position["entry_price_usdt"])
    if price <= 0 or entry <= 0:
        return
    highest = max(dec(position.get("highest_price_usdt", entry)), price)
    position["highest_price_usdt"] = str(highest)
    change_pct = (price / entry - 1) * 100

    if change_pct <= Decimal("-0.50") and not position.get("stop_50_done"):
        if execute_sell(state, position, dec(position["quantity"]) * Decimal("0.50"), "STOP_LOSS_MINUS_0.50"):
            if state["positions"]:
                position["stop_50_done"] = True
                save_state(state)
    if not state["positions"]:
        return

    if change_pct <= Decimal("-0.75") and not position.get("stop_75_done"):
        if execute_sell(state, position, dec(position["quantity"]) * Decimal("0.50"), "STOP_LOSS_MINUS_0.75"):
            if state["positions"]:
                position["stop_75_done"] = True
                save_state(state)
    if not state["positions"]:
        return

    if change_pct <= Decimal("-1.00"):
        if execute_sell(state, position, dec(position["quantity"]), "STOP_LOSS_MINUS_1.00"):
            # Start cooldown only after Binance confirms the entire remaining
            # position is closed; never discard a partially filled remainder.
            if not state["positions"]:
                state["cooldowns"][symbol] = iso(now_utc() + timedelta(hours=COOLDOWN_HOURS))
                save_state(state)
                print("STOP-LOSS COOLDOWN", symbol, "until", state["cooldowns"][symbol])
        return

    if highest > dec(position.get("highest_price_usdt", entry)):
        position["highest_price_usdt"] = str(highest)
    best_gain = (highest / entry - 1) * 100
    if best_gain >= Decimal("0.50"):
        position["trailing_active"] = True
        trail = highest * Decimal("0.995")
        previous = dec(position.get("trailing_stop_usdt") or "0")
        position["trailing_stop_usdt"] = str(max(previous, trail))

    if change_pct >= Decimal("3.00"):
        if execute_sell(state, position, dec(position["quantity"]), "TAKE_PROFIT_PLUS_3.00"):
            state["positions"] = []
            save_state(state)
        return

    trail = dec(position.get("trailing_stop_usdt") or "0")
    if position.get("trailing_active") and trail > 0 and price <= trail:
        if execute_sell(state, position, dec(position["quantity"]), "TRAILING_STOP_FULL_EXIT"):
            state["positions"] = []
            save_state(state)
        return
    save_state(state)

def session_square_off(state):
    if not state["positions"]:
        return True
    position = state["positions"][0]
    return execute_sell(state, position, dec(position["quantity"]), "SESSION_END_SQUARE_OFF")

def run_session():
    if LIVE_ENABLED and MARKET_DATA_ONLY:
        raise BinanceError("Unsafe config: set MARKET_DATA_ONLY=false before any live execution.")
    if LIVE_ENABLED and LIVE_ACK != "I_UNDERSTAND_REAL_MONEY":
        raise BinanceError("Live execution requested without explicit LIVE_TRADING_ACK.")
    if not LIVE_ENABLED and not MARKET_DATA_ONLY:
        raise BinanceError("Execution remains locked. Set MARKET_DATA_ONLY=true for safe public-data testing.")
    if LIVE_ENABLED:
        if not KEY or PRIVATE_KEY is None:
            raise BinanceError("Missing production Binance Ed25519 API secrets.")
        if os.getenv("EMERGENCY_STOP", "false").lower() == "true" or STOP_FILE.exists():
            raise BinanceError("Emergency stop active; refusing to start.")
        # Validate production API access only after the explicit live-mode gate.
        if public("/api/v3/ping") != {}:
            raise BinanceError("Unexpected Binance ping response.")
        server = public("/api/v3/time")
        if not server.get("serverTime"):
            raise BinanceError("Binance server-time validation failed.")
        account = private("/api/v3/account", {"omitZeroBalances": "true"})
        if "balances" not in account:
            raise BinanceError("Production account validation failed.")
        print("PRODUCTION ACCOUNT AUTHENTICATED. Confirm Spot-only permission and withdrawals disabled.")
    state = load_state()
    if LIVE_ENABLED and len(state["positions"]) > MAX_POSITIONS:
        raise BinanceError("More than one tracked position; manual reconciliation required.")
    start = now_utc()
    finish = start + timedelta(hours=SESSION_HOURS)
    state.update({
        "mode": "BINANCE_SPOT_LIVE" if LIVE_ENABLED else "MARKET_DATA_ONLY",
        "bot_status": "RUNNING",
        "execution_enabled": bool(LIVE_ENABLED),
        "orders_submitted": int(state.get("orders_submitted", 0)) if LIVE_ENABLED else 0,
        "session_started": iso(start), "session_ended": None,
        "last_error": None
    })
    save_state(state)
    print("=" * 60)
    print("BINANCE SPOT LONG-ONLY MOMENTUM BOT")
    print("STRATEGY: PAPER BOT CONSTITUTION V1.1")
    print("MODE:", "LIVE EXECUTION" if LIVE_ENABLED else "MARKET DATA ONLY — NO ORDERS")
    print("TIMEFRAME:", INTERVAL, "| SCAN:", MAX_COINS, "| MAX POSITIONS:", MAX_POSITIONS)
    print("ALLOCATION:", str(POSITION_FRACTION * 100), "% | SESSION:", SESSION_HOURS, "hours")
    print("ENTRY: EMA9>EMA21, EMA21 RISING, RSI 52-70, MACD HIST>0, VOLUME>20-CANDLE AVG")
    print("EXITS: -0.50% 50%, -0.75% 50% REMAINING, -1.00% FULL; TRAIL +0.50% / 0.50%; TP +3%; COOLDOWN 3H")
    print("INR CONVERSION: BINANCE P2P PUBLIC ADS (PAPER BOT METHOD)")
    print("REAL ORDERS:", "ENABLED" if LIVE_ENABLED else "DISABLED")
    print("=" * 60)

    while now_utc() < finish:
        try:
            if LIVE_ENABLED and (os.getenv("EMERGENCY_STOP", "false").lower() == "true" or STOP_FILE.exists()):
                raise BinanceError("Emergency stop detected; leaving loop and attempting safe session square-off.")
            fiat = get_fiat_usdt_inr()
            # Signed account endpoint is used strictly for balance display in market-test mode.
            # No order endpoint is called unless the separate live-execution gate is enabled.
            state["account_balance"] = read_only_wallet_snapshot(fiat)
            tickers = get_market_snapshot()
            results = []
            price_map = {}
            for ticker in tickers:
                symbol = ticker["symbol"]
                price = safe_float(ticker.get("lastPrice"))
                if price <= 0:
                    continue
                price_map[symbol] = price
                try:
                    item = analyse_symbol(symbol, price, safe_float(ticker.get("priceChangePercent")), safe_float(ticker.get("quoteVolume")))
                    if item:
                        item["price_inr_reference"] = price * safe_float(fiat.get("mid")) if fiat.get("available") else None
                        results.append(item)
                except Exception as exc:
                    print("SCAN ERROR", symbol, str(exc)[:150])
            bearish, btc_info = btc_is_bearish()
            for item in results:
                item["btc_market_bearish"] = bearish
                item["buy_pass"] = bool(item["buy_pass"] and not bearish and not in_cooldown(state, item["symbol"]))
                if bearish:
                    item["signal"] = "BTC_FILTER_BLOCKED"
                elif in_cooldown(state, item["symbol"]):
                    item["signal"] = "COOLDOWN"
                else:
                    item["signal"] = "BUY PASS" if item["buy_pass"] else "ENTRY_RULES_NOT_MET"
            results.sort(key=lambda x: (bool(x["buy_pass"]), safe_float(x.get("score")), safe_float(x.get("quote_volume_usdt"))), reverse=True)
            state["watchlist"] = {"all": results[:TOP_WATCHLIST], "updated_at": iso()}
            state["scan_count"] = len(tickers)
            state["btc_market"] = "BEARISH" if bearish else "NOT_BEARISH"
            state["market"] = {
                "source": "Binance Spot Public Market Data",
                "base_url": PUBLIC_BASE_URL, "account_api_base_url": PRIVATE_BASE_URL, "btc_market": state["btc_market"],
                "btc_indicators": btc_info, "usdt_inr": fiat,
                "inr_conversion_status": fiat.get("status"),
                "inr_conversion_source": fiat.get("source"),
                "inr_conversion_error": fiat.get("error"),
                "inr_conversion_rate_type": fiat.get("rate_type"),
                "inr_conversion_buy_ads": fiat.get("buy_ads_count"),
                "inr_conversion_sell_ads": fiat.get("sell_ads_count"),
                "last_market_refresh": iso(), "scan_count": len(tickers),
                "buy_signal_count": sum(1 for x in results if x["buy_pass"]),
                "trading_mode": "BINANCE_SPOT_LIVE" if LIVE_ENABLED else "MARKET_DATA_ONLY"
            }
            state["last_update"] = iso()
            state["last_error"] = None
            state["bot_status"] = "MARKET DATA CONNECTED" if not LIVE_ENABLED else "LIVE BOT RUNNING"
            if LIVE_ENABLED:
                manage_position(state)
                if not state["positions"] and not bearish and fiat.get("available") and fiat.get("buy"):
                    entries = [x for x in results if x["buy_pass"]]
                    if entries:
                        execute_buy(state, entries[0]["symbol"], fiat)
            state["execution_enabled"] = bool(LIVE_ENABLED)
            state["orders_submitted"] = int(state.get("orders_submitted", 0)) if LIVE_ENABLED else 0
            save_state(state)
            print(iso(), "scanned", len(tickers), "BUY_PASS", sum(1 for x in results if x["buy_pass"]),
                  "positions", len(state["positions"]), "BTC", state["btc_market"],
                  "INR", fiat.get("status"), "RATE", fiat.get("mid"),
                  "ORDERS", state["orders_submitted"])
        except RestrictedLocationError:
            state["bot_status"] = "LOCATION_RESTRICTED"
            state["last_error"] = "Binance runner location is not eligible; no proxy/VPN bypass attempted."
            save_state(state)
            raise
        except Exception as exc:
            state["bot_status"] = "DATA_ERROR"
            state["last_error"] = type(exc).__name__ + ": " + str(exc)[:300]
            state["last_update"] = iso()
            save_state(state)
            print("LOOP ERROR:", state["last_error"])
            traceback.print_exc()
            if LIVE_ENABLED and STOP_FILE.exists():
                break
        time.sleep(min(SCAN_SECONDS, max(1, (finish - now_utc()).total_seconds())))

    if LIVE_ENABLED and state["positions"]:
        state["bot_status"] = "SESSION_END_SQUARE_OFF"
        state["last_error"] = None
        save_state(state)
        deadline = time.time() + 300
        while state["positions"] and time.time() < deadline:
            try:
                session_square_off(state)
            except Exception as exc:
                state["last_error"] = "SQUARE_OFF_ERROR: " + str(exc)[:250]
                save_state(state)
                print(state["last_error"])
            if state["positions"]:
                time.sleep(10)
    state["session_ended"] = iso()
    state["bot_status"] = "SESSION_COMPLETED" if not state["positions"] else "SESSION_END_SQUARE_OFF_FAILED"
    state["last_update"] = iso()
    save_state(state)
    print("SESSION ENDED:", state["bot_status"], "OPEN POSITIONS:", len(state["positions"]))

if __name__ == "__main__":
    try:
        run_session()
    except RestrictedLocationError as exc:
        print("FATAL LOCATION RESTRICTION:", exc)
        sys.exit(2)
    except Exception as exc:
        print("FATAL BOT ERROR:", repr(exc))
        traceback.print_exc()
        sys.exit(1)
