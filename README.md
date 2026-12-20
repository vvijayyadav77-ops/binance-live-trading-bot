# Binance Spot Market Data Monitor

## Current mode: MARKET DATA ONLY

The GitHub Actions workflow runs `market_test.py`, which uses public Binance Spot market endpoints only.

- Real trading is OFF.
- No API key or API secret is read or passed to this workflow.
- No account/balance endpoint is called.
- No BUY or SELL order can be submitted by this market-data runner.
- Dashboard snapshots are pushed approximately every five minutes.
- The monitor ranks up to 100 liquid USDT spot pairs and shows the top five bullish and bearish momentum classifications.
- The dashboard uses public USD/INR mid-market conversion for indicative INR values.

## Start the market test

GitHub → Actions → **Binance Market Data Test (NO TRADING)** → Run workflow.

If Binance returns HTTP 451 for the GitHub runner's location, the monitor stops; it does not use a VPN or proxy.

## Separate trading code

`bot.py` is retained as a separate production-capable code path but is not invoked by the market-data workflow. Do not enable real trading until it has been separately reviewed and explicitly approved. Never share API secrets in chat. Keep withdrawals disabled on any Binance API key.
