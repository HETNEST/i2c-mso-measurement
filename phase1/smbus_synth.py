#!/usr/bin/env python3
"""SMBus synthetic waveform generator (v37, offline self-check).

Builds piecewise-linear SCL/SDA captures with known timing so
the SMBus pack can be verified without hardware: nominal
clocking at a chosen low/high, a single stretched low (or
high), uniform slow clocking, idle gaps between messages,
legacy/current VIH plateau levels and finite edge ramps.

Phases are (duration_us, scl_level, sda_level); a transition
ramps linearly over edge_us starting at the phase boundary,
so anchor crossings sit edge_us * (level fraction) into the
phase. Timing assertions in tests allow for that offset;
Pass/Fail assertions use margins far from the limits.
"""
import numpy as np

DEFAULTS = {
    "t_low_us": 1.7,
    "t_high_us": 1.1,
    "t_hd_dat_us": 0.2,
    "t_hd_sta_us": 0.8,
    "t_su_sta_us": 0.8,
    "t_su_sto_us": 0.8,
    "idle_us": 20.0,        # STOP -> next START (tBUF + margin)
    "edge_us": 0.05,
    "v_low": 0.2,
    "v_high": 3.3,
    # extra low added to chosen bit clocks: one dict or a
    # list of dicts (v37.15 multi-stretch synth for the
    # cumulative TEXT/CEXT grading tests):
    # {"message":0, "byte":0, "bit":8, "extra_us":...} bit 8=ACK
    "stretch": None,
    # extra high added to chosen bit clocks (same shape)
    "stretch_high": None,
    # messages: list of messages; a message is a list of
    # byte-groups (Sr between groups); a group is a list of
    # (byte, ack) tuples
    "messages": [[[(0xA0, True), (0x17, True)]]],
    "dt_us": 0.01,
    "lead_us": 5.0,
    "tail_us": 5.0,
}


def _phases(p):
    ph = [(p["lead_us"], 1, 1)]
    prev_bit = 1
    for mi, groups in enumerate(p["messages"]):
        for gi, group in enumerate(groups):
            if gi == 0:
                ph.append((p["t_hd_sta_us"], 1, 0))   # START
                prev_bit = 0
            else:
                # Sr: SDA high while SCL low, SCL high (setup),
                # SDA falls while SCL high, hold.
                hold = min(p["t_hd_dat_us"], p["t_low_us"] * 0.5)
                ph.append((hold, 0, prev_bit))
                ph.append((p["t_low_us"] - hold, 0, 1))
                ph.append((p["t_su_sta_us"], 1, 1))
                ph.append((p["t_hd_sta_us"], 1, 0))
                prev_bit = 0
            byte_idx = sum(len(g) for g in groups[:gi])
            for byte, ack in group:
                bits = [(byte >> (7 - k)) & 1 for k in range(8)]
                bits.append(0 if ack else 1)
                for bit_i, bit in enumerate(bits):
                    low = p["t_low_us"]
                    high = p["t_high_us"]
                    for key, acc in (("stretch", "low"),
                                     ("stretch_high", "high")):
                        raw = p.get(key)
                        entries = (raw if isinstance(raw, list)
                                   else [raw] if raw else [])
                        for s in entries:
                            if (s.get("message", 0) == mi
                                    and s.get("byte", 0) == byte_idx
                                    and s.get("bit", 8) == bit_i):
                                if acc == "low":
                                    low += s["extra_us"]
                                else:
                                    high += s["extra_us"]
                    # SDA changes only after SCL is low
                    # (data hold), never with the SCL fall.
                    hold = min(p["t_hd_dat_us"], low * 0.5)
                    ph.append((hold, 0, prev_bit))
                    ph.append((low - hold, 0, bit))
                    ph.append((high, 1, bit))
                    prev_bit = bit
                byte_idx += 1
        # STOP: SDA low while SCL low, SCL high (setup), rise.
        hold = min(p["t_hd_dat_us"], p["t_low_us"] * 0.5)
        ph.append((hold, 0, prev_bit))
        ph.append((p["t_low_us"] - hold, 0, 0))
        ph.append((p["t_su_sto_us"], 1, 0))
        prev_bit = 1
        ph.append((p["idle_us"], 1, 1))
    ph.append((p["tail_us"], 1, 1))
    return ph


def synth_waveform(params=None):
    """(t_seconds, scl_volts, sda_volts) for the given params
    (merged over DEFAULTS)."""
    p = dict(DEFAULTS)
    p.update(params or {})
    ph = _phases(p)
    total_us = sum(d for d, _a, _b in ph)
    dt = p["dt_us"]
    n = int(total_us / dt) + 2
    t_us = np.arange(n) * dt
    scl = np.empty(n)
    sda = np.empty(n)
    starts = np.cumsum([0.0] + [d for d, _a, _b in ph[:-1]])
    edge = max(p["edge_us"], 1e-6)
    for arr, col in ((scl, 1), (sda, 2)):
        levels = np.array([row[col] for row in ph], dtype=float)
        idx = np.searchsorted(starts, t_us, side="right") - 1
        idx = np.clip(idx, 0, len(ph) - 1)
        cur = levels[idx]
        prev = levels[np.clip(idx - 1, 0, len(ph) - 1)]
        frac = np.clip((t_us - starts[idx]) / edge, 0.0, 1.0)
        frac = np.where(idx == 0, 1.0, frac)
        logic = prev + (cur - prev) * frac
        arr[:] = p["v_low"] + logic * (p["v_high"] - p["v_low"])
    return t_us * 1e-6, scl, sda
