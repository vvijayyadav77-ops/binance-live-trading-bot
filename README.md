# Binance Spot Momentum Bot — LIVE ARCHITECTURE / EXECUTION LOCKED

**Real-money execution is OFF by default.** The repository contains a production Binance Spot adapter, but this workflow forces `LIVE_TRADING_ENABLED=false`; it cannot submit live orders in its current committed configuration.

## Strategy configuration
- Binance Spot, LONG only, Momentum only; 5-minute closed candles.
- Entry: EMA 9 > EMA 21, EMA 21 rising, RSI(14) 52–70, positive MACD histogram, volume above prior 20-candle average.
- BTC bearish filter blocks new entries.
- Up to 100 USDT-quoted symbols, 24h quote volume >= 1,000,000 USDT.
- One position maximum; target allocation 90% of available USDT.
- Initial stop-loss: -1.5%; trailing activation +1.0%, trailing distance 0.75%.
- Profit-lock floors: +1.0% peak locks +0.25%; +1.5% locks +0.6%; +2.0% locks +1.0%; +2.5% locks +1.5%.
- Full take-profit at +3%; after stop exit, same symbol cooldown 3 hours.
- No leverage, no futures, no withdrawals.

## Before any real-money activation
1. Verify Binance account eligibility and that the production API is accessible from the selected runner. HTTP 451 stops the bot; no proxy/VPN bypass.
2. Create a dedicated API key with Spot trading permission only; disable withdrawals and enable IP restrictions where possible.
3. Add GitHub Actions secrets `BINANCE_API_KEY` and `BINANCE_API_SECRET`. Never paste keys in chat or commit them.
4. Review order sizing, exchange minimums, fees, state persistence and emergency procedures. Use tiny capital only after separate explicit approval.
5. The workflow deliberately hardcodes live execution OFF. Do not change this casually.

## Emergency and operational limitations
- Workflow is manual-dispatch only and serialized to prevent overlapping sessions.
- This runner does not guarantee continuous uptime or server-side stop orders. If a runner stops unexpectedly, the bot cannot monitor the position. Do not rely on software trailing logic as guaranteed downside protection.
- A recorded position is not automatically reconstructed from the wallet. Reconcile account balances and order history manually before restarting after interrupted execution.
- The dashboard's P&L fields are indicative; exact net P&L requires commission conversion for each commission asset and account trade-history reconciliation.
