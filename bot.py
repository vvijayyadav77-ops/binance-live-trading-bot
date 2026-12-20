#!/usr/bin/env python3
"""Binance Spot TESTNET-only LONG momentum bot.

SAFETY: This build has no production Binance endpoint. It can place simulated
orders only on Spot Testnet. Do not add production API credentials here.
"""
import os, time, json, hmac, hashlib, urllib.parse, urllib.request, urllib.error
from pathlib import Path
from datetime import datetime, timezone, timedelta

BASE_URL = "https://testnet.binance.vision"
API_KEY = os.getenv("BINANCE_TESTNET_API_KEY", "")
API_SECRET = os.getenv("BINANCE_TESTNET_API_SECRET", "")
DATA_FILE = Path("data/state.json")
INTERVAL = "5m"
MAX_COINS = 100
MAX_OPEN_POSITIONS = 1
POSITION_FRACTION = 0.90
FEE_RATE_ESTIMATE = 0.001
STOP_LOSS_1 = 0.005
STOP_LOSS_2 = 0.0075
STOP_LOSS_FINAL = 0.01
TRAIL_ACTIVATION = 0.005
TRAIL_DISTANCE = 0.005
TAKE_PROFIT = 0.03
COOLDOWN_HOURS = 3
SESSION_HOURS = float(os.getenv("SESSION_HOURS", "5.7"))
CHECK_SECONDS = 15
MIN_QUOTE_VOLUME = 1_000_000
EXCLUDED = {"USDC","FDUSD","TUSD","USDP","DAI","BUSD","EUR","USDT","UST"}
STOP_FILE = Path("STOP")

class RestrictedLocationError(RuntimeError):
    """Binance rejected this runner because of regional eligibility."""

def now():
    return datetime.now(timezone.utc)

def iso(dt=None):
    return (dt or now()).isoformat()

def load_state():
    if DATA_FILE.exists():
        state = json.loads(DATA_FILE.read_text())
        if not isinstance(state, dict):
            raise RuntimeError("Invalid state file; refusing to trade.")
    else:
        state = {"positions": [], "cooldowns": {}, "trades": [], "starting_mode": "TESTNET"}
    state.setdefault("positions", [])
    state.setdefault("cooldowns", {})
    state.setdefault("trades", [])
    return state

def save_state(s):
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2))
    tmp.replace(DATA_FILE)

def http_json(path, params=None, signed=False, method="GET"):
    params = dict(params or {})
    headers = {"User-Agent": "MomentumTestnetBot/1.0"}
    if signed:
        if not API_KEY or not API_SECRET:
            raise RuntimeError("Missing Binance Spot TESTNET API secrets.")
        params["timestamp"] = int(time.time() * 1000)
        params["recvWindow"] = 5000
        query = urllib.parse.urlencode(params)
        signature = hmac.new(API_SECRET.encode(), query.encode(), hashlib.sha256).hexdigest()
        query += "&signature=" + signature
        headers["X-MBX-APIKEY"] = API_KEY
    else:
        query = urllib.parse.urlencode(params)
    url = BASE_URL + path + (("?" + query) if query else "")
    req = urllib.request.Request(url, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            return json.loads(res.read().decode())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        if e.code == 451:
            raise RestrictedLocationError(
                "Binance HTTP 451: this runner IP/location is not eligible for this Binance endpoint. "
                "Stopping immediately; no VPN/proxy bypass will be attempted. Response: " + detail
            ) from e
        raise RuntimeError(f"Binance HTTP {e.code}: {detail}") from e

def public(path, params=None):
    return http_json(path, params)

def signed(path, params=None, method="GET"):
    return http_json(path, params, signed=True, method=method)

def connectivity_check():
    """Check public Spot Testnet reachability before starting the strategy."""
    print("CONNECTIVITY CHECK: testing Binance Spot Testnet public API...")
    ping = public("/api/v3/ping")
    if ping != {}:
        raise RuntimeError(f"Unexpected Testnet ping response: {ping!r}")
    server = public("/api/v3/time")
    if not isinstance(server, dict) or not server.get("serverTime"):
        raise RuntimeError(f"Unexpected Testnet server-time response: {server!r}")
    print("CONNECTIVITY OK: Binance Spot Testnet public API reachable; serverTime=", server["serverTime"])
    print("AUTH CHECK: validating Testnet API credentials...")
    acct = signed("/api/v3/account", {"omitZeroBalances": "true"})
    if not isinstance(acct, dict) or "balances" not in acct:
        raise RuntimeError("Unexpected Testnet account response; credentials were not confirmed.")
    print("AUTH OK: Testnet API key accepted; account endpoint responded.")

def ema(values, period):
    if len(values) < period: return []
    k = 2 / (period + 1)
    out = [sum(values[:period]) / period]
    for x in values[period:]:
        out.append(x*k + out[-1]*(1-k))
    return out

def rsi(values, period=14):
    if len(values) < period + 1: return None
    changes = [values[i]-values[i-1] for i in range(1, len(values))]
    gains = [max(x,0) for x in changes[:period]]
    losses = [max(-x,0) for x in changes[:period]]
    ag, al = sum(gains)/period, sum(losses)/period
    for x in changes[period:]:
        ag = (ag*(period-1)+max(x,0))/period
        al = (al*(period-1)+max(-x,0))/period
    return 100.0 if al == 0 else 100 - 100/(1+ag/al)

def macd_hist(values):
    e12, e26 = ema(values,12), ema(values,26)
    if not e12 or not e26: return None
    line = [a-b for a,b in zip(e12[14:],e26)]
    sig = ema(line,9)
    return None if not sig else line[-1]-sig[-1]

def get_closed_klines(symbol, limit=100):
    rows = public("/api/v3/klines", {"symbol":symbol,"interval":INTERVAL,"limit":limit})
    ms = int(time.time()*1000)
    return [r for r in rows if int(r[6]) < ms]

def analyse(symbol):
    rows = get_closed_klines(symbol)
    if len(rows) < 35: return None
    closes = [float(r[4]) for r in rows]
    vols = [float(r[5]) for r in rows]
    e9, e21 = ema(closes,9), ema(closes,21)
    rv, mh = rsi(closes), macd_hist(closes)
    avgvol = sum(vols[-21:-1])/20
    bullish = (e9[-1] > e21[-1] and e21[-1] > e21[-2] and rv is not None
               and 52 <= rv <= 70 and mh is not None and mh > 0 and vols[-1] > avgvol)
    bearish = (e9[-1] < e21[-1] and e21[-1] < e21[-2] and rv is not None
               and rv < 48 and mh is not None and mh < 0)
    spread = (e9[-1]/e21[-1]-1)*100 if e21[-1] else 0
    volume_score = min(vols[-1]/avgvol if avgvol else 0,5)*2
    score = abs(spread)*10 + volume_score + max(0,1-abs((rv or 50)-50)/20)
    return {"symbol":symbol,"eligible":bullish,"bullish":bullish,"bearish":bearish,
            "score":score,"price":closes[-1],"rsi":round(rv,2) if rv is not None else None,
            "change_pct":round(spread,3)}

def btc_bearish():
    rows = get_closed_klines("BTCUSDT")
    c = [float(r[4]) for r in rows]
    a,b = ema(c,9),ema(c,21)
    h = macd_hist(c)
    return bool(a and b and h is not None and a[-1] < b[-1] and b[-1] <= b[-2] and h < 0)

def tradable_symbols():
    tickers = public("/api/v3/ticker/24hr")
    info = public("/api/v3/exchangeInfo")
    allowed = {x["symbol"] for x in info["symbols"]
               if x.get("status")=="TRADING" and x.get("isSpotTradingAllowed")
               and x.get("quoteAsset")=="USDT" and x.get("baseAsset") not in EXCLUDED
               and not x.get("baseAsset","").endswith(("UP","DOWN","BULL","BEAR"))}
    ranked = [t for t in tickers if t["symbol"] in allowed and float(t["quoteVolume"]) >= MIN_QUOTE_VOLUME]
    ranked.sort(key=lambda x: float(x["quoteVolume"]), reverse=True)
    return [x["symbol"] for x in ranked[:MAX_COINS]]

def account():
    return signed("/api/v3/account", {"omitZeroBalances":"true"})

def free_balance(asset):
    for b in account().get("balances",[]):
        if b["asset"] == asset: return float(b["free"])
    return 0.0

def symbol_filters(symbol):
    info = public("/api/v3/exchangeInfo", {"symbol":symbol})["symbols"][0]
    filters = {f["filterType"]:f for f in info["filters"]}
    lot = filters.get("LOT_SIZE",{})
    return float(lot.get("stepSize","0.00000001")), float(lot.get("minQty","0")), float(filters.get("MIN_NOTIONAL",{}).get("minNotional",0))

def floor_step(qty, step):
    if step <= 0: return qty
    return int(qty/step)*step

def market_buy(symbol):
    usdt = free_balance("USDT")
    spend = usdt * POSITION_FRACTION
    if spend <= 0: raise RuntimeError("No free USDT in Spot Testnet account.")
    # quoteOrderQty lets Binance calculate the base quantity for a market buy.
    return signed("/api/v3/order", {"symbol":symbol,"side":"BUY","type":"MARKET",
                                    "quoteOrderQty":f"{spend:.8f}","newOrderRespType":"FULL"}, "POST")

def market_sell(symbol, qty):
    step, minqty, minnotional = symbol_filters(symbol)
    qty = floor_step(qty,step)
    if qty < minqty or qty <= 0: raise RuntimeError(f"Sell quantity below lot minimum for {symbol}.")
    return signed("/api/v3/order", {"symbol":symbol,"side":"SELL","type":"MARKET",
                                    "quantity":f"{qty:.8f}","newOrderRespType":"FULL"}, "POST")

def fill_details(order):
    fills = order.get("fills",[])
    qty = sum(float(f["qty"]) for f in fills)
    quote = sum(float(f["qty"])*float(f["price"]) for f in fills)
    commission = sum(float(f.get("commission",0)) for f in fills)
    commission_asset = fills[0].get("commissionAsset") if fills else None
    return qty, (quote/qty if qty else 0), commission, commission_asset

def close_position(state, pos, qty, reason):
    order = market_sell(pos["symbol"],qty)
    filled, price, fee, fee_asset = fill_details(order)
    entry_price = pos["entry_price"]
    entry_fee_quote = pos.get("entry_fee_quote",0) * (filled/max(pos["quantity"],filled))
    gross = (price-entry_price)*filled
    # Commission may be charged in BNB; preserve raw fee details for exact account reconciliation.
    realised = gross - entry_fee_quote - (fee if fee_asset=="USDT" else 0)
    pos["quantity"] = max(0,pos["quantity"]-filled)
    pos["realised_quote"] = pos.get("realised_quote",0)+realised
    state["trades"].append({"symbol":pos["symbol"],"side":"SELL","reason":reason,
                            "qty":filled,"price":price,"realised_quote":realised,"commission":fee,
                            "commission_asset":fee_asset,"time":iso(),"order_id":order.get("orderId")})
    if pos["quantity"] <= max(1e-12, filled*1e-8):
        state["cooldowns"][pos["symbol"]] = iso(now()+timedelta(hours=COOLDOWN_HOURS)) if reason.startswith("STOP") else None
        state["positions"].remove(pos)
    save_state(state)
    print(f"SELL {pos['symbol']} {reason}: qty={filled} avg={price} realised~={realised} {fee} {fee_asset}")

def manage_position(state):
    if not state["positions"]: return
    pos=state["positions"][0]
    price=float(public("/api/v3/ticker/price",{"symbol":pos["symbol"]})["price"])
    entry=pos["entry_price"]
    pnl=price/entry-1
    pos["highest_price"]=max(pos.get("highest_price",entry),price)
    if pnl <= -STOP_LOSS_FINAL:
        close_position(state,pos,pos["quantity"],"STOP_LOSS_FINAL")
        return
    if pnl <= -STOP_LOSS_2 and not pos.get("sl2_done"):
        pos["sl2_done"]=True
        close_position(state,pos,pos["quantity"]*0.5,"STOP_LOSS_STAGE_2")
        return
    if pnl <= -STOP_LOSS_1 and not pos.get("sl1_done"):
        pos["sl1_done"]=True
        close_position(state,pos,pos["quantity"]*0.5,"STOP_LOSS_STAGE_1")
        return
    if pnl >= TAKE_PROFIT:
        close_position(state,pos,pos["quantity"],"TAKE_PROFIT_3_PERCENT")
        return
    if pos["highest_price"] >= entry*(1+TRAIL_ACTIVATION):
        pos["trailing_stop"]=max(pos.get("trailing_stop",0),pos["highest_price"]*(1-TRAIL_DISTANCE))
        if price <= pos["trailing_stop"]:
            close_position(state,pos,pos["quantity"],"STOP_TRAILING")
            return
    save_state(state)

def main():
    if os.getenv("TRADING_MODE","TESTNET") != "TESTNET":
        raise SystemExit("SAFETY HALT: This repository supports TESTNET mode only.")
    if os.getenv("LIVE_TRADING_ENABLED","false").lower()=="true":
        raise SystemExit("SAFETY HALT: Live trading is not implemented or enabled.")
    if not API_KEY or not API_SECRET:
        raise SystemExit("Add BINANCE_TESTNET_API_KEY and BINANCE_TESTNET_API_SECRET as GitHub Actions secrets.")
    print("BINANCE SPOT MOMENTUM BOT — TESTNET ONLY — REAL ORDERS DISABLED")
    try:
        connectivity_check()
    except RestrictedLocationError as exc:
        print("FATAL LOCATION RESTRICTION:", str(exc))
        raise SystemExit(2)
    except Exception as exc:
        print("FATAL CONNECTIVITY/AUTH CHECK:", type(exc).__name__, str(exc)[:500])
        raise SystemExit(2)
    state=load_state()
    start=now()
    end=start+timedelta(hours=SESSION_HOURS)
    state["mode"]="BINANCE_SPOT_TESTNET_ONLY"
    state["session_started"]=iso(start)
    save_state(state)
    while now()<end:
        if STOP_FILE.exists() or os.getenv("EMERGENCY_STOP","false").lower()=="true":
            print("EMERGENCY STOP requested; stopping new entries.")
            break
        try:
            manage_position(state)
            bearish=btc_bearish()
            if not state["positions"] and not bearish:
                candidates=[]
                bullish_watch=[]
                bearish_watch=[]
                for sym in tradable_symbols():
                    expiry=state["cooldowns"].get(sym)
                    if expiry:
                        try:
                            if now()<datetime.fromisoformat(expiry): continue
                            state["cooldowns"].pop(sym,None)
                        except ValueError:
                            state["cooldowns"].pop(sym,None)
                    try:
                        a=analyse(sym)
                        if a:
                            if a["bullish"]: bullish_watch.append(a)
                            if a["bearish"]: bearish_watch.append(a)
                            if a["eligible"]: candidates.append(a)
                    except Exception as exc:
                        print("SCAN",sym,str(exc)[:160])
                bullish_watch.sort(key=lambda x:x["score"],reverse=True)
                bearish_watch.sort(key=lambda x:x["score"],reverse=True)
                state["watchlist"]={"bullish":bullish_watch[:5],"bearish":bearish_watch[:5],
                                    "updated_at":iso(),"timeframe":INTERVAL}
                save_state(state)
                if candidates:
                    candidates.sort(key=lambda x:x["score"],reverse=True)
                    chosen=candidates[0]
                    order=market_buy(chosen["symbol"])
                    qty,avg,fee,fee_asset=fill_details(order)
                    if qty<=0 or avg<=0: raise RuntimeError("BUY returned no confirmed fills.")
                    state["positions"]=[{"symbol":chosen["symbol"],"quantity":qty,
                        "entry_price":avg,"highest_price":avg,"trailing_stop":0,
                        "entry_fee_quote":fee if fee_asset=="USDT" else 0,
                        "entry_fee_asset":fee_asset,"sl1_done":False,"sl2_done":False,
                        "opened_at":iso(),"buy_order_id":order.get("orderId")}]
                    state["trades"].append({"symbol":chosen["symbol"],"side":"BUY","qty":qty,
                        "price":avg,"commission":fee,"commission_asset":fee_asset,
                        "time":iso(),"order_id":order.get("orderId")})
                    save_state(state)
                    print("BUY",chosen["symbol"],"qty",qty,"avg",avg,"fee",fee,fee_asset)
            print(iso(),"positions",len(state["positions"]),"BTC_BEARISH",bearish)
        except RestrictedLocationError as exc:
            print("FATAL LOCATION RESTRICTION:", str(exc))
            print("STOPPING BOT: Binance rejected this runner location; no further requests will be sent.")
            break
        except Exception as exc:
            print("LOOP ERROR:",type(exc).__name__,str(exc)[:400])
        time.sleep(CHECK_SECONDS)
    # Best-effort session square-off on Testnet.
    if state["positions"]:
        try:
            p=state["positions"][0]
            close_position(state,p,p["quantity"],"SESSION_END")
        except Exception as exc:
            print("SESSION SQUARE-OFF FAILED:",repr(exc))
    state["session_ended"]=iso()
    save_state(state)
    print("TESTNET SESSION FINISHED")

if __name__=="__main__":
    main()
