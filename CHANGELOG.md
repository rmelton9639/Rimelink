# Changelog

## 0.1.0 - initial repository

Tester (`software/tester/`)
- Link, ping-soak, error-counter, iperf3, LLDP/CDP and PHY cable-test checks with a PASS / WARN / FAIL verdict
- Per-pair health summary (1-2, 3-6, 4-5, 7-8)
- Web dashboard with live parameter tiles, HDMI kiosk view, GPIO start/stop button, status LEDs
- SSD1306 OLED pages (`--oled`), also from the command line
- iperf3 retry for the brief "server busy" window between back-to-back runs
- Prefers a USB gigabit adapter over the built-in NIC as the test port

Far end (`software/farend/`)
- iperf3 server (`--forceflush`) and lldpd announcer, direct and switch modes
- Status LED and OLED: live and past iperf3 tests parsed from the server output, LLDP neighbor and counters, link detail, system page

Hardware (`hardware/case/`)
- One parametric case body for both Pis, tester and far-end lids, 2 x 18650 + charge board lane, charge jack with CHARGING / FULL LEDs and battery switch
- Sliding dovetail dock joiner and belt hook
- Case v2 is CAD-checked only; not yet printed or fit-tested
