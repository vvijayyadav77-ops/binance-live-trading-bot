#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail
pkg update -y
pkg install -y python git clang rust openssl libffi pkg-config
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
mkdir -p data logs
echo
echo "Setup complete. Configure .env if read-only wallet access is needed."
echo "Then run: bash run_termux.sh"
