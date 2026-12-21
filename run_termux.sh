#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
mkdir -p logs data

if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

# Load the local Ed25519 key without putting it in Git or the browser.
if [[ -f "$ROOT/binance_private.pem" ]]; then
  export BINANCE_PRIVATE_KEY="$(cat "$ROOT/binance_private.pem")"
fi

# Hard safety lock for this Termux launcher. No real orders.
export MARKET_DATA_ONLY=true
export LIVE_TRADING_ENABLED=false
unset LIVE_TRADING_ACK

echo "============================================================"
echo "BINANCE TERMUX MOBILE RUNTIME"
echo "MODE: MARKET DATA + READ-ONLY WALLET"
echo "REAL ORDERS: FORCED OFF"
echo "DASHBOARD: http://127.0.0.1:8000"
echo "============================================================"

BOT_PID=""
WEB_PID=""
cleanup() {
  echo "Stopping Termux bot and dashboard server..."
  [[ -n "$BOT_PID" ]] && kill "$BOT_PID" 2>/dev/null || true
  [[ -n "$WEB_PID" ]] && kill "$WEB_PID" 2>/dev/null || true
  [[ -n "$BOT_PID" ]] && wait "$BOT_PID" 2>/dev/null || true
  [[ -n "$WEB_PID" ]] && wait "$WEB_PID" 2>/dev/null || true
}
trap cleanup INT TERM EXIT

python -u bot.py >> logs/bot.log 2>&1 &
BOT_PID=$!
python -u termux_server.py >> logs/server.log 2>&1 &
WEB_PID=$!

echo "Bot PID: $BOT_PID | Dashboard PID: $WEB_PID"
echo "Logs: logs/bot.log and logs/server.log"
wait "$BOT_PID"
