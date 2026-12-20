# Binance Spot Momentum Bot — TESTNET ONLY

This repository is deliberately locked to **Binance Spot Testnet**. It has no production Binance URL and refuses to run if live trading is requested. Testnet orders are simulated and do not use real funds.

## Strategy
- Spot LONG only; Momentum only; 5-minute fully closed candles.
- EMA 9 > EMA 21 and EMA 21 rising.
- RSI(14) 52–70; positive MACD histogram; last closed candle volume above previous 20-candle average.
- BTC bearish filter: EMA9 < EMA21, EMA21 flat/falling, and MACD histogram negative.
- One open position maximum; allocate 90% of available USDT quote balance.
- 24h quote volume filter: at least 1,000,000 USDT; scan up to 100 symbols.
- Stop-loss stages: -0.50% sell half, -0.75% sell half of remaining, -1.00% close all.
- Trailing activates at +0.50%, trails 0.50% below highest observed price; +3% full take-profit.
- After a final stop-loss exit, same symbol is blocked for 3 hours.
- Session default: 5.7 hours; best-effort square-off at session end.

## Capital note
₹1,000 is your intended real-account budget, **not an executable INR balance on Spot Testnet**. This testnet build sizes orders from the available USDT balance shown by the Testnet account.

## Setup
1. Create separate API credentials at Binance Spot Test Network.
2. In GitHub repository Settings → Secrets and variables → Actions, add `BINANCE_TESTNET_API_KEY` and `BINANCE_TESTNET_API_SECRET`.
3. Run the workflow manually from Actions.
4. Use only testnet credentials. Never paste API keys into chat or commit them to files.

## Emergency stop
Set the Actions variable `EMERGENCY_STOP=true` to stop new entries. A local `STOP` file is also checked by the bot.

## Limitations
This is an initial testnet implementation, not a guarantee of profitability or production readiness. Realised P&L is approximate; commissions charged in BNB or another asset must be reconciled against Binance fills/account history. GitHub Actions is not a continuously guaranteed trading server. Do not connect production credentials or enable live trading.
