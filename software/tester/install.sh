#!/usr/bin/env bash
# Installs deps, a systemd service for the cable tester, an HDMI kiosk autostart,
# and (optionally) a Wi-Fi hotspot so a phone/tablet can reach the dashboard.
#
#   sudo bash install.sh                 # service + HDMI kiosk
#   sudo bash install.sh --no-kiosk      # service only (headless)
#   HOTSPOT_PASS=your-password sudo -E bash install.sh --hotspot
#
# --hotspot turns wlan0 into an access point (SSID "CableTester", http://10.42.0.1:8080).
# That drops any Wi-Fi/SSH session currently using wlan0 - run it from a keyboard or Ethernet.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo"; exit 1; }

HOTSPOT=0; KIOSK=1
for a in "$@"; do
  case "$a" in
    --hotspot) HOTSPOT=1 ;;
    --no-kiosk) KIOSK=0 ;;
    *) echo "unknown option: $a"; exit 1 ;;
  esac
done

DIR="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="${SUDO_USER:-$(logname 2>/dev/null || echo pi)}"
USER_HOME="$(getent passwd "$USER_NAME" | cut -d: -f6)"
PORT=8080
export DEBIAN_FRONTEND=noninteractive

[ -f "$DIR/pi_cabletest.py" ] && [ -f "$DIR/cabletester_server.py" ] || { echo "Keep install.sh next to pi_cabletest.py and cabletester_server.py"; exit 1; }

apt-get update
apt-get install -y ethtool iperf3 tcpdump python3-gpiozero python3-lgpio python3-pil i2c-tools
# OLED driver (same library as pi_sensors.py): distro package if there is one, else pip
apt-get install -y python3-luma.oled || pip3 install --break-system-packages luma.oled
raspi-config nonint do_i2c 0 || echo "(enable I2C yourself: sudo raspi-config -> Interface Options -> I2C)"
if [ "$KIOSK" -eq 1 ]; then
  apt-get install -y chromium || apt-get install -y chromium-browser
fi

cat > /etc/systemd/system/cabletester.service <<EOF
[Unit]
Description=Pi cable tester (web dashboard + GPIO button/LEDs)
After=network.target

[Service]
ExecStart=/usr/bin/python3 $DIR/cabletester_server.py --port $PORT
WorkingDirectory=$DIR
Restart=always
RestartSec=3
User=root

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now cabletester
systemctl restart cabletester

if [ "$KIOSK" -eq 1 ]; then
  BROWSER="$(command -v chromium || command -v chromium-browser)"
  AUTO="$USER_HOME/.config/labwc/autostart"      # Raspberry Pi OS Trixie (labwc)
  mkdir -p "$(dirname "$AUTO")"
  # labwc uses the user's autostart INSTEAD of the system one, so seed it first
  if [ ! -f "$AUTO" ] && [ -f /etc/xdg/labwc/autostart ]; then cp /etc/xdg/labwc/autostart "$AUTO"; fi
  if ! grep -qF "localhost:$PORT" "$AUTO" 2>/dev/null; then
    echo "(sleep 8; $BROWSER --kiosk --noerrdialogs --disable-infobars --no-first-run 'http://localhost:$PORT/?display=1') &" >> "$AUTO"
  fi
  chown -R "$USER_NAME":"$USER_NAME" "$USER_HOME/.config/labwc"
  echo "HDMI kiosk autostart written to $AUTO"
  echo "(older X11/LXDE images: put the same chromium command in ~/.config/lxsession/LXDE-pi/autostart)"
fi

if [ "$HOTSPOT" -eq 1 ]; then
  : "${HOTSPOT_PASS:?set HOTSPOT_PASS (8+ chars): HOTSPOT_PASS=your-password sudo -E bash install.sh --hotspot}"
  nmcli connection delete CableTester 2>/dev/null || true
  nmcli connection add type wifi ifname wlan0 con-name CableTester autoconnect yes ssid CableTester \
    802-11-wireless.mode ap 802-11-wireless.band bg ipv4.method shared \
    wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$HOTSPOT_PASS"
  nmcli connection up CableTester || true
  echo "Hotspot up: join Wi-Fi 'CableTester', browse to http://10.42.0.1:$PORT"
fi

echo
echo "Service:   systemctl status cabletester     (logs: journalctl -u cabletester -f)"
echo "Dashboard: http://<pi-wifi-ip>:$PORT        (HDMI shows it after next desktop login/reboot)"
echo "OLED check: sudo i2cdetect -y 1   (should show 3c; reboot once if I2C was just enabled)"
echo "Pin check: sudo python3 $DIR/cabletester_server.py --led-test   (stop the service first)"
