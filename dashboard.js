const DATA_URL="./data/state.json", BINANCE_API="https://data-api.binance.vision";
const $=id=>document.getElementById(id);let state={},usdInr=0,prices={};
const num=v=>Number.isFinite(Number(v))?Number(v):0;
const fmt=(v,d=6)=>num(v).toLocaleString("en-IN",{maximumFractionDigits:d});
const inr=v=>usdInr>0&&num(v)>0?"₹"+fmt(num(v)*usdInr,2):"—";
const dt=v=>{if(!v)return"—";const d=new Date(v);return isNaN(d)?"—":d.toLocaleString("en-IN",{timeZone:"Asia/Kolkata",dateStyle:"medium",timeStyle:"medium"})};
function set(id,v){const e=$(id);if(e)e.textContent=v}
function esc(v){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
function refreshFX(){
 const fx=state.market?.usdt_inr||{};
 if(fx.available&&num(fx.mid)>0){
  usdInr=num(fx.mid);set("rate","₹"+fmt(usdInr,4));set("rate2","₹"+fmt(usdInr,4));
  set("rateBuy",fx.buy!=null?"₹"+fmt(fx.buy,4):"—");
  set("rateSell",fx.sell!=null?"₹"+fmt(fx.sell,4):"—");
  set("rateSource",(fx.source||"Binance P2P")+" · "+(fx.buy_quality||"")+" / "+(fx.sell_quality||""));
  set("rateTime",dt(fx.fetched_at_ist||fx.fetched_at));
 }else{
  usdInr=0;set("rate","Unavailable");set("rate2","Unavailable");
  set("rateBuy","—");set("rateSell","—");set("rateSource",fx.error||"Binance P2P reference unavailable");
  set("rateTime","—");
 }
}
async function refreshPrices(){
 const symbols=new Set(["BTCUSDT"]);(state.watchlist?.all||[]).forEach(x=>symbols.add(x.symbol));
 try{const q=encodeURIComponent(JSON.stringify([...symbols]));const r=await fetch(BINANCE_API+"/api/v3/ticker/price?symbols="+q,{cache:"no-store"});if(!r.ok)throw Error("Binance HTTP "+r.status);const a=await r.json();a.forEach(x=>prices[x.symbol]=num(x.price));set("priceStatus","CONNECTED · "+a.length+" symbols")}
 catch(e){set("priceStatus",e.message)}
}
function renderWatchlist(items){
 const a=items||[],body=$("watchRows");if(!body)return;
 body.innerHTML=a.length?a.map(x=>{
  const p=num(prices[x.symbol])||num(x.price),pass=Boolean(x.buy_pass);
  const change=num(x.change_pct),rsiValue=x.rsi==null?"—":fmt(x.rsi,2);
  const ema9=x.ema9==null?"—":fmt(x.ema9,8),ema21=x.ema21==null?"—":fmt(x.ema21,8);
  const macd=String(x.macd||"—").toUpperCase(),volume=x.volume_ratio==null?"—":fmt(x.volume_ratio,2)+"x avg";
  const signal=x.signal|| (pass?"BUY PASS":"WATCH / NO BUY");
  return "<tr><td><b>"+esc(x.symbol)+"</b></td><td>"+fmt(p,8)+" USDT</td><td>"+inr(p)+"</td><td class='"+(change>=0?"positive":"negative")+"'>"+(change>0?"+":"")+fmt(change,2)+"%</td><td>"+rsiValue+"</td><td>"+ema9+" / "+ema21+"</td><td class='"+(macd==="BULLISH"?"positive":macd==="BEARISH"?"negative":"")+"'>"+esc(macd)+"</td><td>"+volume+"</td><td class='"+(pass?"positive":"negative")+"'>"+esc(signal)+"</td></tr>";
 }).join(""):'<tr><td colspan="9">Waiting for live market data…</td></tr>';
}
function renderWallet(){
 const b=state.account_balance||{},rate=num(b.usdt_inr),ok=b.available===true;
 const pair=v=>ok&&v!=null?fmt(v,8)+" USDT / "+(rate>0?"₹"+fmt(num(v)*rate,2):"INR rate unavailable"):"UNAVAILABLE";
 set("walletApiStatus",ok?(b.status||"CONNECTED"):(b.status||"UNAVAILABLE — API did not confirm balance"));
 set("walletTotal",pair(b.total_usdt));set("walletFree",pair(b.free_usdt));set("walletLocked",pair(b.locked_usdt));
 set("walletUpdated",ok?dt(b.updated_at):"—");
 const assets=Array.isArray(b.assets)?b.assets:[];
 set("walletAssets",ok?(assets.length?assets.map(x=>esc(x.asset)+" Free: "+fmt(x.free,8)+" Locked: "+fmt(x.locked,8)).join(" · "):"No non-zero Spot assets — account API confirmed empty."):"Unavailable — Spot account API did not return verified asset data.");
 set("walletNotice",ok?"Binance Spot account connected (read-only). A confirmed empty balance is shown as zero. INR uses the indicative P2P reference.":"Spot balance is NOT confirmed; this does not mean the balance is zero. "+(b.error||"Waiting for successful account API response."));
}
function render(){
 const w=state.watchlist||{},all=w.all||[];
 set("mode","TERMUX · MARKET DATA ONLY");set("botStatus",state.bot_status||"WAITING");
 set("scanCount",state.scan_count??all.length??"—");set("btc",state.btc_market||"—");
 set("lastUpdate",dt(state.last_update));set("lastUpdate2",dt(state.last_update));
 set("sessionStart",dt(state.session_started));set("sessionEnd",dt(state.session_ended));
 set("sessionStatus",state.session_ended?"FINISHED":state.session_started?"RUNNING":"WAITING");
 set("executionStatus","FORCED OFF · "+num(state.orders_submitted)+" ORDERS");
 set("lastError",state.last_error||"None");renderWallet();
 set("position","Market-data-only mode — no live positions are opened.");
 renderWatchlist(all);
 $("tradeRows").innerHTML='<tr><td colspan="9">No live trades — execution disabled.</td></tr>';
}
async function refresh(){
 try{
  const r=await fetch(DATA_URL+"?t="+Date.now(),{cache:"no-store"});
  if(!r.ok)throw Error("State HTTP "+r.status);
  state=await r.json();refreshFX();await refreshPrices();render();
 }catch(e){set("botStatus","LOCAL DATA WAITING");set("lastError",e.message)}
}
refresh();setInterval(refresh,5000);