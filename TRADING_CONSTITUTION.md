# Trading Constitution — Testnet Build

**Execution:** Binance Spot Testnet only. Production trading is not implemented.
**Direction:** LONG only. **Strategy:** Momentum only.
**Maximum positions:** 1. **Allocation:** 90% of free USDT balance.
**Timeframe:** 5-minute closed candles. **Universe:** up to 100 USDT spot pairs with 24h quote volume >= 1,000,000 USDT.

## Entry
Every condition must pass: EMA9 > EMA21; EMA21 rising; RSI(14) 52–70 inclusive; MACD histogram > 0; latest closed candle volume > average of previous 20 closed candles; BTC protection not bearish; no open position; symbol not in cooldown. Rank qualifying coins by momentum score.

BTC is bearish when EMA9 < EMA21, EMA21 is flat/falling, and MACD histogram < 0.

## Position protection
- -0.50%: sell 50% of then-remaining quantity once.
- -0.75%: sell 50% of then-remaining quantity once.
- -1.00%: close all remaining quantity.
- Trailing activates when price reaches +0.50% from entry, initially 0.50% below the highest observed price; it only moves upward.
- +3.00%: close all remaining quantity.
- No partial profit-taking.
- After a final stop-loss exit (including trailing stop), block the same symbol for 3 hours.

## Operational safety
- API base URL is fixed to Binance Spot Testnet.
- Live trading is not implemented; `LIVE_TRADING_ENABLED=true` causes a hard stop.
- Use Testnet API credentials only; never store credentials in Git.
- Session defaults to 5.7 hours and attempts a best-effort square-off.
- Testnet account balances are crypto assets (e.g. USDT), not INR. ₹1,000 is not converted into a guaranteed order amount.
