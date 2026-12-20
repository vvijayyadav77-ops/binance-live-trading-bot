#!/usr/bin/env python3
"""Binance Spot LONG-only Momentum bot. Production trading is LOCKED by default."""
import os, sys, time, json, hmac, hashlib, urllib.parse, urllib.request, urllib.error
from pathlib import Path
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_DOWN

BASE_URL = "https://api.binance.com"
KEY = os.getenv("BINANCE_API_KEY", "")
SECRET = os.getenv("BINANCE_API_SECRET", "")
LIVE = os.getenv("LIVE_TRADING_ENABLED", "false").lower() == "true"
ACK = os.getenv("LIVE_TRADING_ACK", "")
STATE_FILE = Path("data/state.json")
INTERVAL = "5m"
MAX_COINS = 100
MAX_POSITIONS = 1
POSITION_FRACTION = Decimal("0.90")
MIN_QUOTE_VOLUME = 1_000_000
STOP_LOSS = Decimal("0.015")
TRAIL_ACTIVATION = Decimal("0.01")
TRAIL_DISTANCE = Decimal("0.0075")
TAKE_PROFIT = Decimal("0.03")
COOLDOWN_HOURS = 3
SESSION_HOURS = float(os.getenv("SESSION_HOURS", "5.7"))
SCAN_SECONDS = 30
STOP_FILE = Path("STOP")
EXCLUDED = {"USDC","FDUSD","TUSD","USDP","DAI","BUSD","EUR","UST","USDT"}

def now(): return datetime.now(timezone.utc)
def stamp(dt=None): return (dt or now()).isoformat()
def dec(v): return Decimal(str(v))

class BinanceError(RuntimeError): pass
class RestrictedLocationError(BinanceError): pass

def request(path, params=None, signed=False, method="GET"):
    p = dict(params or {})
    headers = {"User-Agent":"SpotMomentumBot/2.0"}
    if signed:
        if not KEY or not SECRET: raise BinanceError("Missing BINANCE_API_KEY / BINANCE_API_SECRET.")
        p["timestamp"] = int(time.time()*1000)
        p["recvWindow"] = 5000
        q = urllib.parse.urlencode(p)
        sig = hmac.new(SECRET.encode(), q.encode(), hashlib.sha256).hexdigest()
        q += "&signature=" + sig
        headers["X-MBX-APIKEY"] = KEY
    else: q = urllib.parse.urlencode(p)
    req = urllib.request.Request(BASE_URL+path+("?" + q if q else ""), headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r: return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body=e.read().decode(errors="replace")[:500]
        if e.code==451: raise RestrictedLocationError("Binance HTTP 451: this runner location is not eligible. Stop; no VPN/proxy bypass.") from e
        raise BinanceError(f"Binance HTTP {e.code}: {body}") from e

def public(path, params=None): return request(path,params)
def private(path, params=None, method="GET"): return request(path,params,True,method)

def load_state():
    if STATE_FILE.exists():
        x=json.loads(STATE_FILE.read_text())
        if not isinstance(x,dict): raise BinanceError("Invalid state; refusing to trade.")
    else: x={"positions":[],"cooldowns":{},"trades":[]}
    x.setdefault("positions",[]); x.setdefault("cooldowns",{}); x.setdefault("trades",[])
    return x

def save_state(s):
    STATE_FILE.parent.mkdir(parents=True,exist_ok=True)
    tmp=STATE_FILE.with_suffix(".tmp"); tmp.write_text(json.dumps(s,indent=2)); tmp.replace(STATE_FILE)

def ema(xs,n):
    if len(xs)<n:return []
    k=2/(n+1); out=[sum(xs[:n])/n]
    for v in xs[n:]: out.append(v*k+out[-1]*(1-k))
    return out

def rsi(xs,n=14):
    if len(xs)<n+1:return None
    ds=[xs[i]-xs[i-1] for i in range(1,len(xs))]
    ag=sum(max(v,0) for v in ds[:n])/n; al=sum(max(-v,0) for v in ds[:n])/n
    for v in ds[n:]:
        ag=(ag*(n-1)+max(v,0))/n; al=(al*(n-1)+max(-v,0))/n
    return 100.0 if al==0 else 100-100/(1+ag/al)

def macd_hist(xs):
    a,b=ema(xs,12),ema(xs,26)
    if not a or not b:return None
    line=[x-y for x,y in zip(a[14:],b)]
    sig=ema(line,9)
    return None if not sig else line[-1]-sig[-1]

def candles(symbol,limit=100):
    rows=public("/api/v3/klines",{"symbol":symbol,"interval":INTERVAL,"limit":limit})
    ms=int(time.time()*1000)
    rows=[r for r in rows if int(r[6])<ms]
    return [float(r[4]) for r in rows],[float(r[5]) for r in rows]

def analyse(symbol):
    c,v=candles(symbol)
    if len(c)<40:return None
    a,b=ema(c,9),ema(c,21); rv=rsi(c); mh=macd_hist(c)
    avg=sum(v[-21:-1])/20
    bull=a[-1]>b[-1] and b[-1]>b[-2] and rv is not None and 52<=rv<=70 and mh is not None and mh>0 and v[-1]>avg
    bear=a[-1]<b[-1] and b[-1]<b[-2] and rv is not None and rv<48 and mh is not None and mh<0
    spread=(a[-1]/b[-1]-1)*100
    score=abs(spread)*10+min(v[-1]/avg if avg else 0,5)*2+max(0,1-abs((rv or 50)-50)/20)
    return {"symbol":symbol,"price":c[-1],"rsi":round(rv,2) if rv is not None else None,
            "change_pct":round(spread,3),"score":round(score,3),"bullish":bull,"bearish":bear}

def btc_bearish():
    c,_=candles("BTCUSDT")
    a,b=ema(c,9),ema(c,21); h=macd_hist(c)
    return bool(a and b and h is not None and a[-1]<b[-1] and b[-1]<=b[-2] and h<0)

def symbols():
    info=public("/api/v3/exchangeInfo")
    tick=public("/api/v3/ticker/24hr")
    allowed={x["symbol"] for x in info["symbols"] if x.get("status")=="TRADING"
        and x.get("isSpotTradingAllowed") and x.get("quoteAsset")=="USDT"
        and x.get("baseAsset") not in EXCLUDED
        and not x.get("baseAsset","").endswith(("UP","DOWN","BULL","BEAR"))}
    ranked=[x for x in tick if x["symbol"] in allowed and float(x["quoteVolume"])>=MIN_QUOTE_VOLUME]
    ranked.sort(key=lambda x:float(x["quoteVolume"]),reverse=True)
    return [x["symbol"] for x in ranked[:MAX_COINS]]

def balances():
    return {x["asset"]:dec(x["free"]) for x in private("/api/v3/account",{"omitZeroBalances":"true"})["balances"]}

def filters(symbol):
    x=public("/api/v3/exchangeInfo",{"symbol":symbol})["symbols"][0]
    f={z["filterType"]:z for z in x["filters"]}
    lot=f["LOT_SIZE"]
    step=dec(lot["stepSize"]); minq=dec(lot["minQty"])
    notional=dec(f.get("NOTIONAL",f.get("MIN_NOTIONAL",{})).get("minNotional","0"))
    return step,minq,notional

def quantize_down(value,step):
    return (value/step).to_integral_value(rounding=ROUND_DOWN)*step

def order_market(symbol,side,params):
    return private("/api/v3/order",{"symbol":symbol,"side":side,"type":"MARKET",
        "newOrderRespType":"FULL",**params},"POST")

def fill(order):
    fs=order.get("fills",[])
    qty=sum((dec(x["qty"]) for x in fs),Decimal("0"))
    quote=sum((dec(x["qty"])*dec(x["price"]) for x in fs),Decimal("0"))
    fees={}
    for x in fs: fees[x["commissionAsset"]]=fees.get(x["commissionAsset"],Decimal("0"))+dec(x["commission"])
    return qty,(quote/qty if qty else Decimal("0")),{k:str(v) for k,v in fees.items()}

def buy(state,symbol):
    usdt=balances().get("USDT",Decimal("0"))
    spend=usdt*POSITION_FRACTION
    step,minq,minnot=filters(symbol)
    price=dec(public("/api/v3/ticker/price",{"symbol":symbol})["price"])
    if spend<=0 or spend<minnot: raise BinanceError("Available USDT is zero or below Binance minimum notional.")
    if spend>usdt: raise BinanceError("Order exceeds free USDT.")
    order=order_market(symbol,"BUY",{"quoteOrderQty":format(spend,"f")})
    qty,avg,fees=fill(order)
    if qty<=0 or avg<=0: raise BinanceError("BUY order returned no confirmed executed quantity.")
    pos={"symbol":symbol,"quantity":str(qty),"entry_price":str(avg),"highest_price":str(avg),
         "trailing_stop":"0","opened_at":stamp(),"buy_order_id":order.get("orderId"),
         "entry_fees":fees}
    state["positions"]=[pos]
    state["trades"].append({"side":"BUY","symbol":symbol,"qty":str(qty),"price":str(avg),
        "fees":fees,"time":stamp(),"order_id":order.get("orderId")})
    save_state(state)
    print("BUY FILLED",symbol,"qty",qty,"avg",avg,"fees",fees)

def sell_all(state,pos,reason):
    symbol=pos["symbol"]; step,minq,minnot=filters(symbol)
    qty=quantize_down(dec(pos["quantity"]),step)
    base=symbol[:-4] if symbol.endswith("USDT") else None
    available=balances().get(base,Decimal("0")) if base else qty
    qty=min(qty,quantize_down(available,step))
    if qty<minq: raise BinanceError("Free base quantity is below Binance lot minimum; manual reconciliation required.")
    order=order_market(symbol,"SELL",{"quantity":format(qty,"f")})
    filled,avg,fees=fill(order)
    if filled<=0: raise BinanceError("SELL order returned no confirmed fills.")
    gross=(avg-dec(pos["entry_price"]))*filled
    state["trades"].append({"side":"SELL","symbol":symbol,"qty":str(filled),"price":str(avg),
        "gross_pnl_quote":str(gross),"fees":fees,"reason":reason,"time":stamp(),"order_id":order.get("orderId")})
    state["positions"]=[]
    if reason.startswith("STOP"):
        state["cooldowns"][symbol]=stamp(now()+timedelta(hours=COOLDOWN_HOURS))
    save_state(state)
    print("SELL FILLED",symbol,reason,"qty",filled,"avg",avg,"gross PnL before fees",gross,"fees",fees)

def manage(state):
    if not state["positions"]:return
    p=state["positions"][0]; sym=p["symbol"]
    price=dec(public("/api/v3/ticker/price",{"symbol":sym})["price"])
    entry=dec(p["entry_price"]); high=max(dec(p.get("highest_price",entry)),price)
    p["highest_price"]=str(high); change=price/entry-1
    if change<=-STOP_LOSS:
        sell_all(state,p,"STOP_LOSS_1_5_PERCENT");return
    if change>=TAKE_PROFIT:
        sell_all(state,p,"TAKE_PROFIT_3_PERCENT");return
    trail=Decimal("0")
    if high>=entry*(1+TRAIL_ACTIVATION):
        trail=max(trail,high*(1-TRAIL_DISTANCE))
        # Profit-lock floor ratchets up with achieved profit.
        peak=high/entry-1
        for trigger,lock in [(Decimal(".01"),Decimal(".0025")),(Decimal(".015"),Decimal(".006")),
                             (Decimal(".02"),Decimal(".01")),(Decimal(".025"),Decimal(".015"))]:
            if peak>=trigger: trail=max(trail,entry*(1+lock))
        trail=max(trail,dec(p.get("trailing_stop","0")))
        p["trailing_stop"]=str(trail)
        if price<=trail:
            sell_all(state,p,"STOP_TRAILING");return
    save_state(state)

def run():
    if not LIVE or ACK!="I_UNDERSTAND_REAL_MONEY":
        print("SAFETY LOCK ACTIVE: real orders are DISABLED.")
        print("To request activation later, set LIVE_TRADING_ENABLED=true and LIVE_TRADING_ACK=I_UNDERSTAND_REAL_MONEY after reviewing all risks.")
        return
    if not KEY or not SECRET: raise SystemExit("Missing production Binance API secrets.")
    if os.getenv("EMERGENCY_STOP","false").lower()=="true" or STOP_FILE.exists():
        raise SystemExit("Emergency stop active; no orders will be submitted.")
    print("BINANCE SPOT LIVE MODE REQUESTED — validating production API access.")
    if public("/api/v3/ping")!={}: raise BinanceError("Unexpected Binance ping response.")
    server=public("/api/v3/time")
    if not server.get("serverTime"): raise BinanceError("Binance server-time validation failed.")
    acct=private("/api/v3/account",{"omitZeroBalances":"true"})
    if "balances" not in acct: raise BinanceError("Production account validation failed.")
    print("PRODUCTION ACCOUNT AUTHENTICATED. Check API key is Spot-trading-only and withdrawal disabled.")
    state=load_state()
    if len(state["positions"])>MAX_POSITIONS: raise BinanceError("State has more than one open position; manual reconciliation required.")
    # Never silently forget a previously recorded position.
    start=now(); finish=start+timedelta(hours=SESSION_HOURS)
    state.update({"mode":"BINANCE_SPOT_LIVE","session_started":stamp(start),"session_ended":None})
    save_state(state)
    while now()<finish:
        if os.getenv("EMERGENCY_STOP","false").lower()=="true" or STOP_FILE.exists():
            print("Emergency stop: stopping new entries; managing any tracked position.")
            break
        try:
            manage(state)
            bearish=btc_bearish()
            if not state["positions"] and not bearish:
                bulls=[]; bears=[]; entries=[]
                cooldowns=state["cooldowns"]
                for sym in symbols():
                    expiry=cooldowns.get(sym)
                    if expiry:
                        try:
                            if now()<datetime.fromisoformat(expiry): continue
                            cooldowns.pop(sym,None)
                        except ValueError: cooldowns.pop(sym,None)
                    try:
                        a=analyse(sym)
                        if a:
                            if a["bullish"]: bulls.append(a); entries.append(a)
                            if a["bearish"]: bears.append(a)
                    except Exception as e: print("SCAN ERROR",sym,str(e)[:120])
                bulls.sort(key=lambda x:x["score"],reverse=True); bears.sort(key=lambda x:x["score"],reverse=True)
                state["watchlist"]={"bullish":bulls[:5],"bearish":bears[:5],"updated_at":stamp()}
                state["scan_count"]=len(entries); state["btc_market"]="BEARISH" if bearish else "NOT BEARISH"
                state["last_update"]=stamp(); save_state(state)
                if entries:
                    entries.sort(key=lambda x:x["score"],reverse=True)
                    buy(state,entries[0]["symbol"])
            print(stamp(),"open_positions",len(state["positions"]),"BTC_BEARISH",bearish)
        except RestrictedLocationError:
            print("FATAL: Binance region restriction. Stopping without proxy/VPN bypass.")
            raise
        except Exception as e: print("LOOP ERROR",type(e).__name__,str(e)[:300])
        time.sleep(SCAN_SECONDS)
    # Do not blindly liquidate on session end or emergency: leave a tracked position
    # protected by the bot's next run; unattended market exits can be unsafe.
    state["session_ended"]=stamp(); save_state(state)
    print("Session ended. Any open position remains recorded for explicit follow-up.")

if __name__=="__main__":
    try: run()
    except RestrictedLocationError as e:
        print("FATAL LOCATION RESTRICTION:",e); sys.exit(2)
