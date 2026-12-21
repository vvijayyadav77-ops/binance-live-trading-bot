# Trading Constitution — Termux Read-Only Runtime

## Runtime safety boundary

- This Termux setup runs public market scanning and, when configured, read-only Spot wallet balance retrieval.
- The launcher forcibly sets `MARKET_DATA_ONLY=true` and `LIVE_TRADING_ENABLED=false`.
- No live BUY or SELL orders are permitted by this launcher.
- API credentials, if used, stay on the phone and must never be committed to Git.
- GitHub stores code only. Runtime state and logs remain local.

## Strategy reference

**Direction:** LONG only. **Strategy:** Momentum only.  
**Maximum tracked positions:** 1. **Allocation reference:** 90% of free USDT.  
**Timeframe:** 5-minute closed candles. **Universe:** up to 100 USDT Spot pairs with 24h quote volume >= 1,000,000 USDT.

Entry filters in the current bot code: EMA9 > EMA21; EMA21 rising; RSI(14) 52–70 inclusive; MACD histogram > 0; latest closed candle volume > average of previous 20 closed candles; BTC protection not bearish; no existing position; symbol not in cooldown.

BTC protection fails closed when BTC indicator data is unavailable.

## Existing exit logic reference

The existing code contains stop, trailing-stop, +3% target, cooldown, and session square-off routines. These routines are not permission to activate real orders. In the Termux launcher, execution remains disabled.

## Operational limitations

- The phone must remain powered, connected, and running Termux for continuous monitoring.
- Android may suspend or terminate background processes.
- On unexpected shutdown, crash, network loss, or Binance outage, immediate square-off cannot be guaranteed.
- On restart, the bot loads the local persisted state; reconcile any real exchange position manually before considering any future live-execution design.
- Binance HTTP 451 restrictions are respected; no VPN/proxy bypass is used.
