// rimelink_case.scad - RimeLink cable tester + far-end Pi: 3D-printable enclosures (revision 2)
//
// Parts (export each with:  openscad -o NAME.stl -D 'part="NAME"' rimelink_case.scad)
//   body         ONE body for both Pis: Pi 3B, USB-NIC bay, 2 x 18650 + charge PCB lane
//   tester_lid   2.0" TFT, START/STOP button, POWER button, brand
//   farend_lid   0.91" OLED, red + green LED, IPERF3 ON/OFF button, brand
//   dock_joiner  sliding dovetail that locks two bodies back-to-back, with a tab for the belt hook
//   belt_hook    J hook (bolts to the joiner tab) for a tool belt or ordinary belt
//   assembly     everything together, docked (preview only)
//
// MILLIMETRES. Values marked (MEASURE) are typical-part guesses: check them against YOUR parts
// before printing. Print: PLA/ABS, 0.2-0.3 mm layers, 3+ perimeters, 20-30% infill, no supports.
// Bed use: the largest part is the body (171 x 114 x 36 mm); belt_hook is printed on its side.
// Hardware: M2.5 x 6 self-tapping (Pi), M3 x 10 self-tapping (lid, 7x), M3 x 10 + nut (belt hook, 4x).

part  = "assembly";
brand = "RIMELINK";
$fn   = 48;

// ------------------------------------------------------------------ print / fit
wall = 2.4;  floor_t = 5.5;  lid_t = 2.8;  lip_h = 2.5;  lip_w = 1.2;  fit = 0.25;
H_in = 30;                       // inside height, floor to lid
body_h = floor_t + H_in;         // rim height; the lid sits on top of it

// ------------------------------------------------------------------ Raspberry Pi 3B (official drawing)
pi_l = 85;  pi_w = 56;  pcb_t = 1.4;
pi_holes   = [[3.5, 3.5], [61.5, 3.5], [3.5, 52.5], [61.5, 52.5]];
standoff_h = 5;  post_d = 6;  post_pilot = 2.2;
eth_y = 10.25;                   // built-in Ethernet (right edge)
sd_y  = 28;                      // SD card (left edge)
// HDMI, audio, micro-USB power and the other USB ports are intentionally NOT accessible.

// ------------------------------------------------------------------ USB gigabit NIC bay
nic_bay     = true;
nic_len     = 70;    // (MEASURE) dongle length, USB plug shoulder to the end of its RJ45 jack
nic_w       = 26;    // (MEASURE)
nic_h       = 17;    // (MEASURE)
usb_port_y  = 47;    // upper USB stack; keeps clear of the built-in Ethernet plug
usb_up_z    = 11.5;  // upper USB port centre above the PCB top
nic_jack_dz = 0;     // RJ45 jack centre vs dongle centre

// ------------------------------------------------------------------ batteries + charging
bat_l = 77;  bat_w = 40;  bat_h = 21;   // (MEASURE) dual 18650 holder (or two cells in a cradle)
chg_x = 26;  chg_y = 40;                // (MEASURE) charge/boost PCB footprint (x along the lane, y across)
dc_d  = 11.2;                           // (MEASURE) panel DC barrel jack hole (5.5 x 2.1 mm jack)
sw_w  = 10.6;  sw_h = 5.6;              // (MEASURE) slide-switch opening (battery on/off); power_switch=false removes it
power_switch = true;
led_s = 3.2;                            // 3 mm charge-status LEDs (red = charging, green = full)

// ------------------------------------------------------------------ layout (Pi frame: x along the 85 mm side)
mx0 = -9.5;  mx1 = 92;  my0 = -1.6;  part_t = 3.4;
tail_y0 = usb_port_y - nic_w / 2 - 1.2;
tail_y1 = usb_port_y + nic_w / 2 + 1.2;
my1     = nic_bay ? tail_y1 : 58;
tail_x1 = pi_l + nic_len + 1.5;

lane_y1 = my0 - part_t;                 // lane sits below the Pi (where HDMI/audio used to be)
lane_w  = bat_w + 1.6;
lane_y0 = lane_y1 - lane_w;
hold_x0 = mx0 + 0.8;   hold_x1 = hold_x0 + bat_l;
chg_x0  = hold_x1 + 1.2;  chg_x1 = chg_x0 + chg_x + 0.8;
lane_x1 = chg_x1 + 16;                  // 16 mm behind the end wall for the jack body
lane_yc = (lane_y0 + lane_y1) / 2;
yc      = ((lane_y0 - wall) + (my1 + wall)) / 2;     // centre line of the footprint (dock groove)

pcb_z = floor_t + standoff_h;  pcb_top = pcb_z + pcb_t;
bosses = [[-5, 4, 6.5], [-5, 53, 6.5], [89, 24, 6.5], [40, my1 - 1.6, 6.5], [64, -3.3, 5.4],
          [lane_x1 - 3.2, lane_y0 + 3.4, 6.5], [lane_x1 - 3.2, lane_y1 - 3.4, 6.5]];   // [x, y, diameter]

// end wall of the lane (faces +x): charge port, LEDs, switch
ew_x    = lane_x1;
red_y   = lane_yc - 8.5;  grn_y = lane_yc + 8.5;
row_led = 28;  row_con = 14;  row_lab_led = 23.4;  row_lab_con = 3.0;

// ------------------------------------------------------------------ dock groove (back of every body)
g_open = 14.0;  g_depth = 3.3;  g_ang = 15;  g_stop = 90;
g_in   = g_open + 2 * g_depth * tan(g_ang);
// joiner: a bare double dovetail (hourglass section) - the two backs touch each other, nothing sits between them
web = 0.0;  tc = 0.25;                           // tc = clearance per side: raise if too tight
j_depth = g_depth - 0.2;
j_root  = g_open - 2 * tc;
j_tip   = j_root + 2 * j_depth * tan(g_ang);
tab_l   = 45;  tab_w = 40;  tab_t = 2 * (web / 2 + j_depth);   // tab as thick as the whole joiner
bar_x0  = mx0 - wall;                            // stack end face
bar_x1  = g_stop - 1.0;
tab_x0  = bar_x0 - tab_l;

// belt hook
hook_t = 5;  hook_w = 40;  belt_gap = 14;         // belt_gap: thickest belt it takes
zface  = web / 2 + body_h + lid_t;                // outer face of the stack, from the joiner midplane
hook_hole_x = [tab_x0 + 10, tab_x0 + 30];  hook_hole_y = [-12, 12];

// ------------------------------------------------------------------ lid parts
btn_d   = 12.2;                                   // (MEASURE) panel-mount push button hole
tft_pcb = [52, 35];  tft_win = [41.5, 31.2];  tft_pos = [28, 30];  tft_pocket_d = 1.6;   // (MEASURE)
tester_btn_start = [61.5, 40];  tester_btn_power = [61.5, 18];
oled_pcb = [30.4, 11.9];  oled_win = [23.4, 6.4];  oled_pos = [24, 40];  oled_pocket_d = 1.6;  // (MEASURE)
led_d     = 5.2;                                  // 5 mm LEDs, press fit
led_red   = [14, 18];  led_green = [34, 18];
farend_btn = [58, 32];

// ================================================================== body
module inner2d() {
    offset(r = 2) offset(delta = -2) union() {
        translate([mx0, my0]) square([mx1 - mx0, my1 - my0]);
        translate([mx0, lane_y0]) square([lane_x1 - mx0, lane_w]);
        if (nic_bay) translate([pi_l, tail_y0]) square([tail_x1 - pi_l, tail_y1 - tail_y0]);
    }
}
module outer2d() { offset(r = wall) inner2d(); }

module end_label(y, z, s, size = 2.6) {          // engraved on the outside of the lane end wall
    translate([ew_x + wall, y, z]) rotate([90, 0, 90]) translate([0, 0, -0.5]) linear_extrude(0.7)
        text(s, size = size, halign = "center", valign = "center", font = "Liberation Sans:style=Bold");
}

module body() {
    difference() {
        union() {
            difference() {
                linear_extrude(body_h) outer2d();
                translate([0, 0, floor_t]) linear_extrude(body_h) inner2d();
            }
            // Pi standoffs
            for (p = pi_holes) translate([p[0], p[1], floor_t - 0.01]) cylinder(h = standoff_h + 0.01, d = post_d);
            // lid screw bosses
            for (p = bosses) translate([p[0], p[1], floor_t - 0.01]) cylinder(h = body_h - floor_t + 0.01, d = p[2]);
            // NIC dongle rest
            if (nic_bay)
                translate([tail_x1 - 24, usb_port_y - 6, floor_t - 0.01])
                    cube([22, 12, pcb_top + usb_up_z - nic_h / 2 - 0.4 - floor_t + 0.01]);
            // battery holder cradle: eight small keeper blocks round its footprint
            for (xx = [hold_x0 - 0.4 - 1.6, hold_x1 + 0.4], yy = [lane_y0 + 0.8 - 0.4 - 1.6, lane_y1 - 0.8 + 0.4])
                translate([xx, yy, floor_t - 0.01]) cube([1.6, 1.6, 8]);
            for (xx = [hold_x0 + 6, hold_x1 - 10], yy = [lane_y0 + 0.8 - 0.4 - 1.6, lane_y1 - 0.8 + 0.4])
                translate([xx, yy, floor_t - 0.01]) cube([4, 1.6, 8]);
            // charge PCB keeper blocks
            for (xx = [chg_x0 - 1.6, chg_x1 - 0.2], yy = [lane_yc - chg_y / 2 - 1.6, lane_yc + chg_y / 2])
                translate([xx, yy, floor_t - 0.01]) cube([1.8, 1.6, 6]);
        }
        // pilot holes
        for (p = pi_holes) translate([p[0], p[1], floor_t + standoff_h - 6]) cylinder(h = 6.1, d = post_pilot);
        for (p = bosses)   translate([p[0], p[1], body_h - 10]) cylinder(h = 10.1, d = 2.6);

        // ---- the only openings in the Pi section
        translate([mx0 - wall - 0.5, sd_y - 7.5, pcb_z - 4.5]) cube([wall + 1, 15, 5]);               // SD card
        translate([mx1 - 0.5, eth_y - 9, pcb_top - 0.5]) cube([wall + 1, 18, 15.5]);                   // built-in Ethernet
        if (nic_bay)
            translate([tail_x1 - 0.5, usb_port_y - 9, pcb_top + usb_up_z + nic_jack_dz - 8]) cube([wall + 1, 18, 16]);   // dongle RJ45
        // ---- wire pass-through in the partition (battery lane <-> Pi), near the Pi's power connector
        translate([4, lane_y1 - 0.5, floor_t + 1]) cube([14, part_t + 1, 12]);
        // ---- lane end wall: charge jack, status LEDs, battery switch
        translate([ew_x - 0.5, red_y, row_con]) rotate([0, 90, 0]) cylinder(h = wall + 1, d = dc_d);   // 5 V barrel jack (round)
        translate([ew_x - 0.5, red_y, row_led]) rotate([0, 90, 0]) cylinder(h = wall + 1, d = led_s);  // RED   = charging
        translate([ew_x - 0.5, grn_y, row_led]) rotate([0, 90, 0]) cylinder(h = wall + 1, d = led_s);  // GREEN = fully charged
        if (power_switch)
            translate([ew_x - 0.5, grn_y - sw_w / 2, row_con - sw_h / 2]) cube([wall + 1, sw_w, sw_h]);
        end_label(red_y, row_lab_led, "CHARGING");
        end_label(grn_y, row_lab_led, "FULL");
        end_label(red_y, row_lab_con, "5V DC IN");
        if (power_switch) end_label(grn_y, row_lab_con, "PWR");
        // ---- floor vents under the SoC (clear of the dock groove)
        for (i = [0 : 5]) translate([20 + i * 6, 20, -0.1]) cube([2.4, 22, floor_t + 0.2]);
        // ---- dovetail dock groove in the back, open at the left end
        translate([mx0 - wall - 1, yc, -0.01]) rotate([90, 0, 90]) linear_extrude(g_stop - (mx0 - wall - 1))
            polygon([[-g_open / 2, 0], [g_open / 2, 0], [g_in / 2, g_depth], [-g_in / 2, g_depth]]);
    }
}

// ================================================================== lids
module lid_blank() {
    difference() {
        union() {
            linear_extrude(lid_t) outer2d();
            translate([0, 0, -lip_h]) linear_extrude(lip_h)
                difference() { offset(delta = -fit) inner2d(); offset(delta = -fit - lip_w) inner2d(); }
        }
        for (p = bosses) {
            translate([p[0], p[1], -lip_h - 0.1]) cylinder(h = lip_h + 0.1, d = p[2] + 1.0);
            translate([p[0], p[1], -0.1]) cylinder(h = lid_t + 0.2, d = 3.4);
            translate([p[0], p[1], lid_t - 1.7]) cylinder(h = 1.71, d1 = 3.4, d2 = 6.8);
        }
    }
}
module label(pos, s, size = 2.6) {
    translate([pos[0], pos[1], lid_t - 0.5]) linear_extrude(0.6)
        text(s, size = size, halign = "center", valign = "center", font = "Liberation Sans:style=Bold");
}
module brand_block(sub) {
    label([45, lane_yc + 3], brand, 11);
    label([45, lane_yc - 9], sub, 3.4);
    label([45, lane_yc - 16], "ICE AGE TECHNOLOGIES", 2.4);
}
module tester_lid() {
    difference() {
        lid_blank();
        translate([tft_pos[0] - tft_win[0] / 2, tft_pos[1] - tft_win[1] / 2, -0.1]) cube([tft_win[0], tft_win[1], lid_t + 0.2]);
        translate([tft_pos[0] - (tft_pcb[0] + 0.4) / 2, tft_pos[1] - (tft_pcb[1] + 0.4) / 2, -0.1])
            cube([tft_pcb[0] + 0.4, tft_pcb[1] + 0.4, tft_pocket_d + 0.1]);
        for (b = [tester_btn_start, tester_btn_power]) translate([b[0], b[1], -0.1]) cylinder(h = lid_t + 0.2, d = btn_d);
        label([tester_btn_start[0], tester_btn_start[1] + 10.5], "START/STOP");
        label([tester_btn_power[0], tester_btn_power[1] - 10.5], "POWER");
        brand_block("CABLE & LINK TESTER");
    }
}
module farend_lid() {
    difference() {
        lid_blank();
        translate([oled_pos[0] - oled_win[0] / 2, oled_pos[1] - oled_win[1] / 2, -0.1]) cube([oled_win[0], oled_win[1], lid_t + 0.2]);
        translate([oled_pos[0] - (oled_pcb[0] + 0.4) / 2, oled_pos[1] - (oled_pcb[1] + 0.4) / 2, -0.1])
            cube([oled_pcb[0] + 0.4, oled_pcb[1] + 0.4, oled_pocket_d + 0.1]);
        for (l = [led_red, led_green]) translate([l[0], l[1], -0.1]) cylinder(h = lid_t + 0.2, d = led_d);
        translate([farend_btn[0], farend_btn[1], -0.1]) cylinder(h = lid_t + 0.2, d = btn_d);
        label([led_red[0], led_red[1] - 6.5], "OFF");
        label([led_green[0], led_green[1] - 6.5], "READY");
        label([farend_btn[0], farend_btn[1] - 10.5], "IPERF3 ON/OFF");
        brand_block("FAR-END  IPERF3 + LLDP");
    }
}

// ================================================================== dock + belt hook
module tongue(len) {      // dovetail tongue along +x, wide tip at +z
    rotate([90, 0, 90]) linear_extrude(len)
        polygon([[-j_root / 2, -0.01], [j_root / 2, -0.01], [j_tip / 2, j_depth], [-j_tip / 2, j_depth]]);
}
module dock_joiner() {
    difference() {
        union() {
            translate([bar_x0, yc, web / 2]) tongue(bar_x1 - bar_x0);
            translate([bar_x0, yc, -web / 2]) mirror([0, 0, 1]) tongue(bar_x1 - bar_x0);
            translate([tab_x0, yc - tab_w / 2, -tab_t / 2]) cube([tab_l + 0.01, tab_w, tab_t]);
        }
        for (x = hook_hole_x, y = hook_hole_y) translate([x, yc + y, -tab_t]) cylinder(h = 2 * tab_t, d = 3.4);
    }
}
module hook_profile() {   // x-z profile, z measured from the joiner midplane
    z_plate_top = -tab_t / 2;
    z_arm_top   = -(zface + belt_gap);
    union() {
        translate([tab_x0 - hook_t, z_plate_top - hook_t]) square([tl(), hook_t]);                 // plate
        translate([tab_x0 - hook_t, z_arm_top - hook_t]) square([hook_t, z_plate_top - z_arm_top + hook_t]);  // bar over the belt
        translate([tab_x0 - hook_t, z_arm_top - hook_t]) square([tl() * 0.62, hook_t]);            // return arm behind the belt
    }
}
function tl() = tab_l + hook_t - 0.5;
module belt_hook_3d() {   // docked frame, centred on y = yc
    translate([0, yc, 0]) difference() {
        rotate([90, 0, 0]) linear_extrude(height = hook_w, center = true) hook_profile();
        for (x = hook_hole_x, y = hook_hole_y) translate([x, y, -tab_t / 2 - hook_t - 1]) cylinder(h = hook_t + 2, d = 3.4);
    }
}

// ================================================================== output
module mirror_dock() { translate([0, yc, 0]) rotate([180, 0, 0]) translate([0, -yc, 0]) children(); }

if (part == "body") body();
else if (part == "tester_lid") translate([0, 0, lid_t]) rotate([180, 0, 0]) tester_lid();
else if (part == "farend_lid") translate([0, 0, lid_t]) rotate([180, 0, 0]) farend_lid();
else if (part == "dock_joiner") translate([0, 0, tab_t / 2]) dock_joiner();
else if (part == "belt_hook") translate([0, 0, hook_w / 2]) rotate([90, 0, 0]) translate([0, -yc, 0]) belt_hook_3d();
else {   // docked assembly: tester on top, far-end rotated 180 deg about the dock centre line
    translate([0, 0, web / 2]) { body(); translate([0, 0, body_h]) tester_lid(); }
    mirror_dock() translate([0, 0, web / 2]) { body(); translate([0, 0, body_h]) farend_lid(); }
    dock_joiner();
    belt_hook_3d();
}
