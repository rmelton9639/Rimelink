# Bill of materials

Generic parts; no part numbers are endorsed. Measure the real parts and update the `(MEASURE)` values in `hardware/case/rimelink_case.scad`.

## Each unit (tester and far end)

| Part | Qty | Notes |
|---|---|---|
| Raspberry Pi 3B | 1 | The case is drawn for the 85 x 56 mm board and its port positions |
| microSD card | 1 | |
| Dual 18650 battery holder | 1 | About 77 x 40 x 21 mm; `bat_l`, `bat_w`, `bat_h` |
| Protected 18650 cells | 2 | Same make and charge level |
| Charge / boost PCB, 5 V output | 1 | With cell protection; about 26 x 40 mm; `chg_x`, `chg_y` |
| 5.5 x 2.1 mm panel-mount DC barrel jack (round) | 1 | `dc_d` |
| Small slide switch | 1 | Battery on/off; `sw_w`, `sw_h` |
| 3 mm LEDs, red and green | 1 each | Charge status; resistors to suit |
| USB gigabit Ethernet adapter | 1 | Test port; `nic_len`, `nic_w`, `nic_h` |
| Short micro-USB power cable | 1 | From the charge board to the Pi, inside the case |
| 5 V DC supply with a 5.5 x 2.1 mm plug | 1 | For charging; check polarity against the charge board |
| M2.5 x 6 mm self-tapping screws | 4 | Pi |
| M3 x 10 mm self-tapping screws | 7 | Lid |
| Dupont wires, solder, heat-shrink | | |

## Tester only

| Part | Qty | Notes |
|---|---|---|
| 2.0" ST7789 SPI TFT module (GMT020-02-6P, 3.3 V) | 1 | `tft_pcb`, `tft_win` |
| 12 mm panel-mount push buttons | 2 | START/STOP and POWER; `btn_d` |

## Far end only

| Part | Qty | Notes |
|---|---|---|
| 0.91" SSD1306 128x32 I2C OLED | 1 | `oled_pcb`, `oled_win` |
| 5 mm LEDs, red and green, with resistors (about 330 ohm) | 1 each | OFF and READY |
| 12 mm panel-mount push button | 1 | IPERF3 ON/OFF |

## Per pair

| Part | Qty | Notes |
|---|---|---|
| M3 x 10 mm screws and nuts | 4 | Belt hook to the joiner tab |
| Belt | | Up to 12 mm thick (`belt_gap`) |
