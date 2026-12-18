#!/usr/bin/env python3
"""Generate synth_i2c.csv — the synthetic I2C fixture waveform.

The public repo ships no real example captures (they are not
redistributed), so the offline / FakeSession tests fall back to this
small synthetic capture when the real example waveforms are absent.
It is a fully synthetic, de-identified transaction — no instrument,
serial number, or customer data is involved.

Transaction (VDD 5 V, CH1 = SCL, CH2 = SDA, dt 3.2 ns):

    START, 0xA0 ACK, 0x17 ACK, Repeated START, 0xA1 ACK,
    0x3E NACK, STOP        (no second transaction -> tBUF is n/a)

Nominal timing is chosen so the UM10204 Table 11 Fm verdict is
10 Pass / 2 Fail / 1 n/a, like a typical marginal DUT capture:

  * SCL period 4.8 us (tLOW = tHIGH = 2.4 us edge-centre spacing)
    -> fSCL ~208 kHz.
  * tr = 200 ns (Pass), tf = 8 ns (Fail, below the Fm formula
    minimum 20*(VDD/5.5) ns).
  * One data-bit SDA transition is late (1.6 us after the SCL fall)
    -> tVD;DAT Fail; ACK transitions are fast (0.12 us) so
    tVD;ACK passes.  All other items pass.

Edge centres are the 0.5*VDD crossing times; each ramp is scaled so
the 0.3*VDD -> 0.7*VDD interval equals the nominal tr/tf (the same
convention as phase1 synth_waveform).

Regenerate with:  python3 make_synth_i2c.py
"""
import os

VDD = 5.0
VLOW, VHIGH = 0.2, 4.9
DT = 3.2e-9
TR_NS, TF_NS = 200.0, 8.0
T_LOW = T_HIGH = 2.4e-6          # SCL edge-centre spacing
T_HD_STA = 1.0e-6                # START/Sr SDA fall -> SCL fall
T_SU_STA = 1.0e-6                # SCL rise -> Sr SDA fall
T_SU_STO = 1.0e-6                # SCL rise -> STOP SDA rise
DATA_DELAY = 0.5e-6              # SCL fall -> SDA data transition
LATE_DELAY = 1.6e-6              # the one late data transition
ACK_DELAY = 0.12e-6              # SCL fall -> SDA ACK transition
START_T = -90e-6                 # START edge centre
AXIS_START = -95e-6
AXIS_END_PAD = 5e-6              # idle after STOP

# (byte, ack) per segment; a Repeated START separates the segments.
SEGMENTS = [
    [(0xA0, True), (0x17, True)],
    [(0xA1, True), (0x3E, False)],
]
# (segment, byte, bit) of the deliberately late data transition:
# 0x17 bit 3 is a 0 -> 1 transition.
LATE_BIT = (0, 1, 3)


def build_edges():
    """Return (scl_edges, sda_edges, stop_t); edges are
    (centre_time_s, new_level_v)."""
    scl, sda = [], []
    cur_sda = VHIGH

    def set_sda(t, level):
        nonlocal cur_sda
        if level != cur_sda:
            sda.append((t, level))
            cur_sda = level

    # START: SDA falls while SCL is high, then SCL falls.
    set_sda(START_T, VLOW)
    fall_t = START_T + T_HD_STA

    stop_t = None
    for seg_i, segment in enumerate(SEGMENTS):
        if seg_i > 0:
            # Repeated START: SCL falls (end of the ACK high
            # period), SDA is released during the low period, SCL
            # rises, SDA falls (Sr), SCL falls.
            scl.append((fall_t, VLOW))
            set_sda(fall_t + DATA_DELAY, VHIGH)
            rise_t = fall_t + T_LOW
            scl.append((rise_t, VHIGH))
            sr_t = rise_t + T_SU_STA
            set_sda(sr_t, VLOW)
            fall_t = sr_t + T_HD_STA
        for byte_i, (byte, ack) in enumerate(segment):
            bits = [(byte >> (7 - i)) & 1 for i in range(8)]
            bits.append(0 if ack else 1)      # ACK/NACK slot
            for bit_i, bit in enumerate(bits):
                scl.append((fall_t, VLOW))
                if bit_i < 8:
                    delay = (LATE_DELAY
                             if (seg_i, byte_i, bit_i) == LATE_BIT
                             else DATA_DELAY)
                else:
                    delay = ACK_DELAY if ack else DATA_DELAY
                set_sda(fall_t + delay, VHIGH if bit else VLOW)
                rise_t = fall_t + T_LOW
                scl.append((rise_t, VHIGH))
                fall_t = rise_t + T_HIGH
    # STOP: pull SDA low during the low period (it is high after the
    # NACK slot), SCL rises, SDA rises while SCL is high.
    scl.append((fall_t, VLOW))
    set_sda(fall_t + DATA_DELAY, VLOW)
    rise_t = fall_t + T_LOW
    scl.append((rise_t, VHIGH))
    stop_t = rise_t + T_SU_STO
    set_sda(stop_t, VHIGH)
    return scl, sda, stop_t


def render(edges, times):
    """Linear-ramp waveform for one channel at the sample times."""
    ramp_r = TR_NS * (VHIGH - VLOW) / (0.4 * VDD) * 1e-9
    ramp_f = TF_NS * (VHIGH - VLOW) / (0.4 * VDD) * 1e-9
    pts = [(times[0], VHIGH)]
    cur = VHIGH
    for tc, level in sorted(edges):
        ramp = ramp_r if level > cur else ramp_f
        pts.append((tc - ramp / 2, cur))
        pts.append((tc + ramp / 2, level))
        cur = level
    pts.append((times[-1], cur))
    out = []
    j = 0
    for t in times:
        while j + 1 < len(pts) and pts[j + 1][0] <= t:
            j += 1
        if j + 1 >= len(pts):
            out.append(pts[-1][1])
            continue
        (t0, v0), (t1, v1) = pts[j], pts[j + 1]
        if t1 <= t0:
            out.append(v1)
        else:
            out.append(v0 + (v1 - v0) * (t - t0) / (t1 - t0))
    return out


def main():
    scl_e, sda_e, stop_t = build_edges()
    end_t = stop_t + AXIS_END_PAD
    n = int(round((end_t - AXIS_START) / DT)) + 1
    times = [AXIS_START + i * DT for i in range(n)]
    scl = render(scl_e, times)
    sda = render(sda_e, times)
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "synth_i2c.csv")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("Synthetic I2C fixture waveform (not a real capture); "
                "see make_synth_i2c.py\n")
        f.write("TIME,CH1,CH2\n")
        for t, a, b in zip(times, scl, sda):
            f.write("%.12f,%.3f,%.3f\n" % (t, a, b))
    print("wrote %s: %d points, dt %.1f ns, %.1f..%.1f us"
          % (path, n, DT * 1e9, times[0] * 1e6, times[-1] * 1e6))


if __name__ == "__main__":
    main()
