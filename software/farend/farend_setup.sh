#!/usr/bin/env bash
# Far-end Pi for the cable tester. Two network modes - pick the one that matches how it is plugged in.
#
#   sudo bash farend_setup.sh [iface]                  # DIRECT mode (default): cable under test
#                                                      #   runs straight from the tester to this Pi
#   sudo bash farend_setup.sh --lan [iface]            # SWITCH mode: this Pi sits on an existing
#                                                      #   network/switch, address from its DHCP
#   sudo bash farend_setup.sh --lan --ip 192.168.1.50/24 --gw 192.168.1.1 [iface]
#                                                      # SWITCH mode with a fixed address
#   add --no-led and/or --no-oled to leave out the status LED / the OLED display
#   (farend_status.py must sit next to this script unless you use both)
#
# DIRECT mode: port gets 192.168.77.1/24 and RUNS A DHCP SERVER for the tester's NIC.
#   *** Never plug a far-end Pi in DIRECT mode into a live network: it would answer DHCP
#   *** requests for every device on that network and fight the real router.
# SWITCH mode: this Pi is an ordinary DHCP (or static) client. Use it when the cable under
#   test goes to a switch/wall jack and this Pi is on that same network.
#
# Both modes run an iperf3 server (TCP 5201, --forceflush so its output reaches the journal live)
# and lldpd (announce every 5 s), plus the farend-status service: status LEDs (red pin 16, green pin 18)
# and SSD1306 OLED (pins 1/3/5/9). The OLED shows the iperf3 server's own test output and lldpd's
# neighbor and frame counters.
# On the tester: DIRECT -> iperf3 server = auto.   SWITCH -> iperf3 server = this Pi's IP.
#
# WARNING: this reconfigures the chosen port. Run it from a keyboard, Wi-Fi, or another
# interface - not over the Ethernet port you are changing. Re-run to switch modes.
# DIRECT subnet is 192.168.77.0/24 on purpose: NetworkManager's default (10.42.0.0/24)
# would collide with the tester's Wi-Fi hotspot.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo"; exit 1; }

MODE=direct; IFACE=eth0; IP=""; GW=""; LED=1; OLED=1
DIR="$(cd "$(dirname "$0")" && pwd)"
while [ $# -gt 0 ]; do
  case "$1" in
    --lan) MODE=lan ;;
    --direct) MODE=direct ;;
    --no-led) LED=0 ;;
    --no-oled) OLED=0 ;;
    --ip) IP="${2:?--ip needs ADDRESS/PREFIX}"; shift ;;
    --gw) GW="${2:?--gw needs an address}"; shift ;;
    -*) echo "unknown option: $1"; exit 1 ;;
    *) IFACE="$1" ;;
  esac
  shift
done
[ -z "$GW" ] || [ -n "$IP" ] || { echo "--gw only makes sense with --ip"; exit 1; }
[ -z "$IP" ] || [ "$MODE" = lan ] || { echo "--ip is for --lan mode"; exit 1; }
STATUS=1; { [ "$LED" -eq 1 ] || [ "$OLED" -eq 1 ]; } || STATUS=0
[ "$STATUS" -eq 0 ] || [ -f "$DIR/farend_status.py" ] || { echo "farend_status.py not found next to this script (or use --no-led --no-oled)"; exit 1; }
export DEBIAN_FRONTEND=noninteractive

apt-get update
apt-get install -y iperf3 lldpd iproute2
[ "$LED" -eq 0 ] || apt-get install -y python3-gpiozero python3-lgpio
if [ "$OLED" -eq 1 ]; then
  apt-get install -y python3-pil i2c-tools
  # OLED driver (same library as pi_sensors.py): distro package if there is one, else pip
  apt-get install -y python3-luma.oled || pip3 install --break-system-packages luma.oled
  raspi-config nonint do_i2c 0 || echo "(enable I2C yourself: sudo raspi-config -> Interface Options -> I2C)"
fi

# only one profile may exist at a time (also removes the older single-mode 'farend' profile)
for c in farend farend-direct farend-lan; do nmcli connection delete "$c" 2>/dev/null || true; done

if [ "$MODE" = direct ]; then
  nmcli connection add type ethernet ifname "$IFACE" con-name farend-direct autoconnect yes \
    ipv4.method shared ipv4.addresses 192.168.77.1/24 ipv6.method ignore
  PROFILE=farend-direct
else
  if [ -n "$IP" ]; then
    ARGS=(ipv4.method manual ipv4.addresses "$IP")
    [ -z "$GW" ] || ARGS+=(ipv4.gateway "$GW")
  else
    ARGS=(ipv4.method auto)
  fi
  nmcli connection add type ethernet ifname "$IFACE" con-name farend-lan autoconnect yes "${ARGS[@]}"
  PROFILE=farend-lan
fi
nmcli connection up "$PROFILE" || echo "(will come up when a cable is plugged in)"

cat > /etc/systemd/system/iperf3-server.service <<UNIT
[Unit]
Description=iperf3 server for the cable tester
After=network.target

[Service]
ExecStart=/usr/bin/iperf3 -s --forceflush
Restart=always
DynamicUser=yes

[Install]
WantedBy=multi-user.target
UNIT

if [ "$STATUS" -eq 1 ]; then
  FLAGS=""
  [ "$LED" -eq 1 ] || FLAGS="$FLAGS --no-led"
  [ "$OLED" -eq 1 ] || FLAGS="$FLAGS --no-oled"
  cat > /etc/systemd/system/farend-status.service <<UNIT
[Unit]
Description=Far-end status LED + OLED (iperf3 serving / link / test running)
After=iperf3-server.service lldpd.service

[Service]
ExecStart=/usr/bin/python3 $DIR/farend_status.py --iface $IFACE$FLAGS
Restart=always
User=root

[Install]
WantedBy=multi-user.target
UNIT
fi

mkdir -p /etc/lldpd.d
echo "configure lldp tx-interval 5" > /etc/lldpd.d/farend.conf

systemctl daemon-reload
systemctl enable --now iperf3-server
systemctl restart iperf3-server        # pick up --forceflush (the OLED reads the server's output)
systemctl enable lldpd
systemctl restart lldpd
if [ "$STATUS" -eq 1 ]; then
  systemctl enable farend-status
  systemctl restart farend-status
fi

echo
[ "$LED" -eq 0 ] || echo "Status LED: green solid = ready, green slow blink = no cable, fast blink = test running, red = not serving"
[ "$OLED" -eq 0 ] || echo "OLED: check it is seen with  sudo i2cdetect -y 1  (look for 3c; reboot once if I2C was just enabled)"
if [ "$MODE" = direct ]; then
  echo "Far-end ready (DIRECT mode) on $IFACE: 192.168.77.1  (DHCP server, iperf3 :5201, LLDP)"
  echo "Power this Pi first, then plug the cable under test into $IFACE."
  echo "Tester: iperf3 server = auto, LLDP seconds = 10"
else
  sleep 3
  echo "Far-end ready (SWITCH mode) on $IFACE:"
  ip -4 -br addr show "$IFACE" || true
  echo "Tester: iperf3 server = the address above (not 'auto'), LLDP seconds = 35"
fi
