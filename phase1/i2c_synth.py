#!/usr/bin/env python3
"""I2C protocol pack: synthetic waveform generator (stage 1.7).

Moved verbatim from i2c_phase1.py (where it lived since Phase 1);
i2c_phase1 re-exports synth_waveform for existing consumers
(golden harness, phase2 tests, package-layout probe). The
generator is protocol content -- a known-parameter I2C
transaction (START, two bytes, Sr, two bytes, STOP, bus-free,
second START + byte + STOP) used ONLY as an engine self-test:
known parameters must be recovered by measure(). It is not a
deliverable waveform and never a substitute for a real capture.
Synthetic pass/fail snapshots are locked by the golden harness
(synth_pass 13/0/0, synth_fail 10/3/0 since v37.9 boundary
tolerance; was 9/4/0 with tHD;STA float-roundoff Fail); any
change here that moves those values is a behaviour change.
"""
import numpy as np


def synth_waveform(params, vdd=5.0, dt=2e-9):
    """Generate a synthetic SDA/SCL transaction with KNOWN parameters.

    params: tLOW, tHIGH, tr, tf (threshold-crossing ns), tHD_STA, tSU_STA,
    tHD_DAT, tSU_STO, tBUF (ns), Vlow, Vhigh, bytes (list, Sr after 2nd).
    params may also carry "acks": list of 0/1 per transmitted byte
    (default all 0 = ACK); 1 = NACK slot (SDA stays HIGH). Test-only
    knob for the tVD;ACK NACK-exclusion rule (Maintainer 2026-12-11 11:23):
    all-NACK synthesises a capture with no ACK instance (tVD;ACK n/a).
    Returns (t, scl, sda, nominal) with t in seconds.
    Edge centres are mid-level (0.5*VDD) crossing times; ramp duration is
    scaled so the 0.3->0.7 threshold interval equals tr/tf:
    ramp_full = tr * (Vhigh-Vlow) / (0.4*VDD).
    """
    Vlow, Vhigh = params["Vlow"], params["Vhigh"]
    tr, tf = params["tr"], params["tf"]
    ramp_r = tr * (Vhigh - Vlow) / (0.4 * vdd) * 1e-9
    ramp_f = tf * (Vhigh - Vlow) / (0.4 * vdd) * 1e-9
    ns = 1e-9
    # edge lists: (centre_time_s, new_level) per channel
    scl_e, sda_e = [], []

    def add(lst, t_center, level):
        lst.append((t_center, level))

    t = 2000 * ns  # idle before START
    # START: SDA falls, then SCL falls tHD_STA later
    add(sda_e, t, Vlow)
    scl_fall = t + params["tHD_STA"] * ns
    cur_sda = Vlow
    # helper to run one byte (8 bits + ACK) starting with SCL low at fall_t.
    # Adds the SCL fall for each bit, the SDA set tHD_DAT after each fall,
    # and the SCL rise tLOW after each fall. Returns the time of the NEXT
    # SCL fall (after the ACK high period); SCL is HIGH at that point and
    # that fall has NOT been added yet. ack=1 synthesises a NACK slot.
    acks = params.get("acks") or [0] * 5  # one per transmitted byte

    def run_byte(fall_t, byte, ack=0):
        nonlocal cur_sda
        bits = [(byte >> (7 - i)) & 1 for i in range(8)] + [ack]
        for bit in bits:
            add(scl_e, fall_t, Vlow)
            lvl = Vhigh if bit else Vlow
            if lvl != cur_sda:
                add(sda_e, fall_t + params["tHD_DAT"] * ns, lvl)
                cur_sda = lvl
            rise_t = fall_t + params["tLOW"] * ns
            add(scl_e, rise_t, Vhigh)
            fall_t = rise_t + params["tHIGH"] * ns
        return fall_t

    # byte 0 (0x50) and byte 1 (0x17)
    fall_t = run_byte(scl_fall, params["bytes"][0], acks[0])
    fall_t = run_byte(fall_t, params["bytes"][1], acks[1])
    # repeated START: SCL falls (end of ACK high), target releases SDA
    # during the low period, SCL rises, SDA falls for Sr tSU_STA after
    # that rise, SCL falls tHD_STA after the SDA fall.
    add(scl_e, fall_t, Vlow)
    if cur_sda != Vhigh:
        add(sda_e, fall_t + params["tHD_DAT"] * ns, Vhigh)
        cur_sda = Vhigh
    rise_t = fall_t + params["tLOW"] * ns
    add(scl_e, rise_t, Vhigh)
    sr_fall = rise_t + params["tSU_STA"] * ns
    add(sda_e, sr_fall, Vlow)
    cur_sda = Vlow
    fall_t = sr_fall + params["tHD_STA"] * ns
    fall_t = run_byte(fall_t, params["bytes"][2], acks[2])
    fall_t = run_byte(fall_t, params["bytes"][3], acks[3])
    # STOP: SCL falls (end of ACK high), SDA stays low, SCL rises,
    # SDA rises tSU_STO after that rise (STOP condition, SCL high).
    add(scl_e, fall_t, Vlow)
    rise_t = fall_t + params["tLOW"] * ns
    add(scl_e, rise_t, Vhigh)
    stop_t = rise_t + params["tSU_STO"] * ns
    add(sda_e, stop_t, Vhigh)
    cur_sda = Vhigh
    # bus free, then a second START + one byte + STOP (gives a tBUF instance)
    start2 = stop_t + params["tBUF"] * ns
    add(sda_e, start2, Vlow)
    cur_sda = Vlow
    fall_t = start2 + params["tHD_STA"] * ns
    fall_t = run_byte(fall_t, params["bytes"][0], acks[4])
    add(scl_e, fall_t, Vlow)
    rise_t = fall_t + params["tLOW"] * ns
    add(scl_e, rise_t, Vhigh)
    stop2 = rise_t + params["tSU_STO"] * ns
    add(sda_e, stop2, Vhigh)
    end_t = stop2 + 3000 * ns

    # NOTE: ramp duration depends on the direction of THIS edge
    # (rise -> ramp_r, fall -> ramp_f), so edges are built with build2.
    def build2(edge_list, start_level):
        pts = [(0.0, start_level)]
        cur = start_level
        for tc, lvl in sorted(edge_list):
            ramp = ramp_r if lvl > cur else ramp_f
            pts.append((tc - ramp / 2, cur))
            pts.append((tc + ramp / 2, lvl))
            cur = lvl
        pts.append((end_t, cur))
        xs = np.array([p[0] for p in pts])
        ys = np.array([p[1] for p in pts])
        tt = np.arange(0, end_t, dt)
        return tt, np.interp(tt, xs, ys)

    tt_scl, scl = build2(scl_e, Vhigh)
    _, sda = build2(sda_e, Vhigh)
    nominal = {
        "fSCL_kHz": 1.0 / ((params["tLOW"] + params["tHIGH"]) * 1e-9) / 1e3,
        "tLOW_us": params["tLOW"] / 1e3,
        "tHIGH_us": params["tHIGH"] / 1e3,
        "tr_ns": params["tr"], "tf_ns": params["tf"],
        "tHD;STA_us": params["tHD_STA"] / 1e3,
        "tSU;STA_us": params["tSU_STA"] / 1e3,
        "tHD;DAT_us": params["tHD_DAT"] / 1e3,
        "tSU;STO_us": params["tSU_STO"] / 1e3,
        "tBUF_us": params["tBUF"] / 1e3,
    }
    return tt_scl, scl, sda, nominal
