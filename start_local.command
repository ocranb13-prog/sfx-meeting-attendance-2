#!/bin/bash
# Starts the attendance app on this Mac for scanning with a phone.
# Works on Wi-Fi, on your phone's Personal Hotspot, or with USB tethering.
# The phone that scans must be on the same network (or be the phone sharing the hotspot).
cd "$(dirname "$0")" || exit 1

if [ ! -d .venv ]; then
  echo "The .venv folder is missing. Create it first (see the README)."; exit 1
fi
source .venv/bin/activate

# Look through every network connection and take the first private address (192.168.x.x, 10.x.x.x, 172.16-31.x.x)
IP=""; IFACE=""
for i in en0 en1 en2 en3 en4 en5 en6 en7 en8 en9 bridge100; do
  candidate=$(ipconfig getifaddr "$i" 2>/dev/null)
  case "$candidate" in
    192.168.*|10.*|172.1[6-9].*|172.2[0-9].*|172.3[0-1].*) IP="$candidate"; IFACE="$i"; break ;;
  esac
done

if [ -z "$IP" ]; then
  echo ""
  echo "No network address found. Turn on Personal Hotspot on your phone and connect this Mac to it"
  echo "(or connect to Wi-Fi), then run this again."
  echo "The app will still start so you can use the admin page on this Mac only."
  IP="localhost"
fi

[ -f .env ] || cp .env.example .env
if grep -q '^PUBLIC_BASE_URL=' .env; then
  sed -i '' "s|^PUBLIC_BASE_URL=.*|PUBLIC_BASE_URL=http://$IP:5000|" .env
else
  echo "PUBLIC_BASE_URL=http://$IP:5000" >> .env
fi

echo ""
echo "=============================================================="
echo "  Network used      : ${IFACE:-none}"
echo "  Laptop admin page : http://$IP:5000/login.html"
echo "  QR codes point to : http://$IP:5000"
echo "  Phone: scan the QR from  Meetings > open a meeting > Preview QR code"
echo "  Keep this window open. Press Ctrl+C to stop."
echo "=============================================================="
echo ""

( sleep 3; open "http://$IP:5000/login.html" ) &
python app.py
