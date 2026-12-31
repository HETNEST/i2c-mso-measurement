#!/usr/bin/env python3
"""Bus-trigger probe (standalone, Windows PC + MSO46B).

Replaces the earlier EDGE-trigger probe draft (same filename; that
version was never sent to Maintainer — the S1 direction changed first).

Background. S1 with v9 passed steps 0-7 (the step-3 termination
fix works live) but failed at step 8:
    FlowError: step 8: not triggered within 10 s
The scope screenshot at the time shows Stopped / Single 1/1 with
2 I2C packets decoded (152:Write, 79:Read 77 A7, both NACK) and
trigger edge / CH1 / rising / 2.32 V — but that capture may be OLD:
step 13 writes ACQuire:STATE STOP, so a Stopped scope proves
nothing about THIS run.

Maintainer' new S1 direction (2026-12-11 14:14) replaces the EDGE
fallback with his own setup sequence:
    1. default setup
    2. CH1 & CH2 enable
    3. add new bus1
    4. bus type I2C
    5. Trigger type Bus
    6. address & Data
    7. address 0x50
    8. data 0x17
    9. Autoset execute
This script reproduces that sequence exactly (same command
builders as the flow, imported from instrument.py so it cannot
drift), reads the Bus trigger setup back, runs Autoset, checks
whether Autoset preserved the Bus trigger (the open question —
Autoset may silently replace BUS with EDGE), then mirrors the
flow's step 7b/7c exactly: re-write the Bus trigger only if
Autoset changed the type, re-apply the horizontal setup only if
the Autoset result fails a measurement need (window < 400 us or
dt too coarse, same _autoset_needs_reapply as the flow), and
never re-apply channels — Maintainer' recorded manual operation
(scope_operation.txt 2026-12-11 14:55-14:56) keeps Autoset's
scale/offset and restores only the trigger + timebase by hand.
Then it arms the scope and watches TRIGger:STATE? for up to
60 s, re-arming after each trigger, up to 3 triggers. It reports
whether the scope triggers on 0x50/0x17 at all, WHEN it
triggers, and the observed intervals between 0x50/0x17
transactions — the numbers that decide whether the v9 timeout was
sparse bursts or a wrong trigger condition.

v10 probe findings (2026-12-11 14:44, run-report §22), all fixed
in this version:
    * The flow wrote the trigger values as HEX ("50"/"17") but the
      scope wants BINARY strings with X for don't-care (manual
      pp.1638/1640; Maintainer' LRN_CMP table: Trigger A "1010000" /
      "00010111"). The v10 readbacks came back "XXXXXX0"/"XXXXXX1X".
      This version writes binary (cmd_setup_i2c_trigger) and
      expects "1010000"/"00010111" back.
    * Autoset changed TRIGger:A:TYPe BUS -> EDGE (confirmed live).
      Phase 3 now re-writes the Bus trigger and verifies TYPe?
      is BUS before arming; if it is not, the probe stops instead
      of arming on the wrong trigger.
    * Phase 4 saw ARMED->SAVE cycles at ~12.7/29.8/9.7 s (DUT
      burst intervals). SAVE means "in save mode and is not
      acquiring data" (manual p.1732) — in single-sequence mode
      that is the resting state after a completed acquisition, so
      this version counts SAVE ("acquired") as a trigger event,
      like the flow's step 8. Each transition also logs
      ACQuire:STATE? / STOPAfter? to tell the cycling apart from
      a stuck trigger.
    * Direction is NOCARE (Maintainer' manual setup; flow default),
      not WRITE.

Usage (PowerShell, inside the phase2 folder):
    python -X utf8 test_trigger_probe.py
    python -X utf8 test_trigger_probe.py "USB::0x0699::0x0527::C000000::INSTR"
    python -X utf8 test_trigger_probe.py TCPIP::192.0.2.10::INSTR 120 5

What to paste back: the whole output (especially the trigger times,
the intervals, the Autoset verdict, and the SUMMARY at the end).
"""

# v37.7 slimming: probes moved to phase2/tools/; keep imports working
import os as _os, sys as _sys
_TOOLS_DIR = _os.path.dirname(_os.path.abspath(__file__))
_PHASE2_DIR = _os.path.dirname(_TOOLS_DIR)
for _p in (_PHASE2_DIR, _os.path.join(_os.path.dirname(_PHASE2_DIR), "phase1")):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
import sys
import time

RESOURCE = "TCPIP::192.0.2.10::INSTR"
BUDGET_S = 60.0
MAX_TRIGGERS = 3
POLL_S = 0.25
SETTLE_S = 0.3

# Bus-trigger readbacks (full SCPI forms; the flow writes the same
# commands in step 6 (decode) and step 7 (bus trigger)).
TRIGGER_QUERIES = (
    ("TRIGger:A:TYPe?", "trigger type (expect BUS)"),
    ("TRIGger:A:BUS:SOUrce?", "bus trigger source (expect B1)"),
    ("TRIGger:A:BUS:B1:I2C:CONDition?",
     "trigger condition (expect ADDRANDDATA)"),
    ("TRIGger:A:BUS:B1:I2C:ADDRess:VALue?",
     "trigger address (expect 1010000 = 0x50 binary)"),
    ("TRIGger:A:BUS:B1:I2C:DATa:VALue?",
     "trigger data (expect 00010111 = 0x17 binary)"),
    ("TRIGger:A:LEVel:CH1?", "trigger level CH1"),
    ("BUS:B1:I2C:CLOCk:THReshold?", "bus clock threshold"),
    ("BUS:B1:I2C:DATa:THReshold?", "bus data threshold"),
)


def drain(s):
    """Read EVMsg? until the queue is empty; return [messages]."""
    msgs = []
    for _ in range(100):
        m = s.query("EVMsg?").strip()
        if not m or "No events to report" in m:
            break
        msgs.append(m)
    return msgs


def check(s):
    """(msgs, esr_raw, esr_err) right now, plus a second drain
    after a settle delay when the queue was empty but ESR shows an
    error (async error text, run-report §18)."""
    msgs = drain(s)
    esr_raw = int(s.query("*ESR?").strip())
    esr_err = esr_raw & 0x3C
    if not msgs and esr_err:
        time.sleep(SETTLE_S)
        msgs = drain(s)
    return msgs, esr_raw, esr_err


def try_write(s, cmd, tolerate_241=False):
    """Write one command, check errors, print the outcome.
    Returns (msgs, esr_err). With tolerate_241, an error that is
    ONLY event 241 with ESR EXE (0x10) is reported as TOLERATED
    (the step-3 termination case, run-report §20), not FAIL."""
    s.write(cmd)
    print("wrote: %s" % cmd)
    msgs, esr_raw, esr_err = check(s)
    if not msgs and not esr_err:
        print("  ok: EVMsg empty ESR=%d" % esr_raw)
    elif (tolerate_241 and esr_err == 0x10 and msgs
          and all(m.split(",", 1)[0].strip() == "241" for m in msgs)):
        print("  TOLERATED 241: EVMsg?=%r (hardware-fixed "
              "termination, run-report §20)" % (msgs,))
    else:
        print("  FAIL: EVMsg?=%r ESR=%d (error bits %d)"
              % (msgs, esr_raw, esr_err))
    return msgs, esr_err


def readbacks(s, queries, tag):
    """Read a list of (query, note) and print each reply. Returns
    {query: reply-or-None} (a failed query prints QUERY FAILED and
    records None — the probe must not die on one readback)."""
    out = {}
    print("--- %s ---" % tag)
    for q, note in queries:
        try:
            r = s.query(q).strip()
            print("%s %s  (%s)" % (q, r, note))
            out[q] = r
        except Exception as e:  # noqa: BLE001 - probe must not die
            print("%s QUERY FAILED: %s  (%s)" % (q, e, note))
            out[q] = None
    return out


def main():
    import pyvisa

    from acquisition import _autoset_needs_reapply, parse_trigger_state
    from capability import CapabilityProfile
    from instrument import (
        cmd_default_setup, cmd_setup_channel,
        cmd_setup_horizontal,
        cmd_setup_i2c_decode, cmd_setup_i2c_trigger,
        cmd_channel_enable, cmd_autoset_execute)

    resource = sys.argv[1] if len(sys.argv) > 1 else RESOURCE
    budget_s = float(sys.argv[2]) if len(sys.argv) > 2 else BUDGET_S
    max_trig = int(sys.argv[3]) if len(sys.argv) > 3 else MAX_TRIGGERS
    rm = pyvisa.ResourceManager()
    s = rm.open_resource(resource)
    s.timeout = 10000
    print("IDN:", s.query("*IDN?").strip())

    # Phase 0: default setup (Maintainer' sequence step 1). *RST resets
    # the programmable settings to factory defaults (manual
    # p.1166); HEADer 0 is re-written after it because *RST also
    # resets the HEADer state and the probe (like the flow) needs
    # bare replies.
    print("--- phase 0: default setup ---")
    s.write("HEADer 0")
    s.write(cmd_default_setup())
    s.query("*OPC?")
    s.write("HEADer 0")
    print("wrote: *RST (+ *OPC?, HEADer 0 re-written)")
    print("after *RST: EVMsg?=%r ESR=%s"
          % (s.query("EVMsg?").strip(), s.query("*ESR?").strip()))

    # Phase 1: reproduce S1 steps 3-7 (channels + enable,
    # horizontal, decode, bus trigger). The TERmination writes are
    # 241-tolerated (step-3 probe result). BUS:ADDNew "B1" is written
    # exactly ONCE, inside cmd_setup_i2c_decode (run-report §22) —
    # the probe must NOT write it separately as well: v11 did, and
    # the second write failed with 100 "Specified entity already
    # exists" (ESR=32) on the live scope. NO reference-level writes:
    # S1 does not set the scope's MEASUrement:REFLevels (run-report
    # §22 — the engine thresholds the fetched waveform in Python
    # and Maintainer' recorded manual operation leaves them at
    # defaults). Horizontal targets are the record's values:
    # 40 us/div + 250000 pts (dt 1.6 ns, 400 us window).
    print("--- phase 1: S1 setup (channels, horizontal, decode, "
          "bus trigger 0x50/0x17) ---")
    for ch in (1, 2):
        try_write(s, cmd_channel_enable(ch))
        for c in cmd_setup_channel(ch, 5.0, scale_v_per_div=1.0,
                                   offset_v=2.5):
            try_write(s, c, tolerate_241=(":TERmination " in c))
    for c in cmd_setup_horizontal(250000, 40e-6, model="MSO46B"):
        try_write(s, c)
    for c in cmd_setup_i2c_decode(vdd=5.0, threshold=2.5,
                                  model="MSO46B"):
        try_write(s, c)
    s.write("ACQuire:STOPAfter SEQuence")
    print("wrote: ACQuire:STOPAfter SEQuence")
    for c in cmd_setup_i2c_trigger(address7=0x50, data=[0x17],
                                   direction="NOCARE"):
        try_write(s, c)
    rb1 = readbacks(s, TRIGGER_QUERIES, "phase 1 readbacks (before "
                    "Autoset)")

    # Phase 2: Autoset (Maintainer' sequence step 9) + re-read. The open
    # question is whether Autoset preserves the Bus trigger: if
    # TRIGger:A:TYPe? is no longer BUS, Autoset replaced it and
    # the flow must re-apply the trigger setup (step 7b).
    print("--- phase 2: Autoset + re-read ---")
    s.write(cmd_autoset_execute())
    print("wrote: %s" % cmd_autoset_execute())
    s.query("*OPC?")
    print("  (*OPC? returned — Autoset finished)")
    rb2 = readbacks(s, TRIGGER_QUERIES, "phase 2 readbacks (after "
                    "Autoset)")
    for q in ("HORizontal:SCAle?", "HORizontal:SAMPLERate?",
              "CH1:SCAle?", "CH2:SCAle?"):
        try:
            print("%s %s" % (q, s.query(q).strip()))
        except Exception as e:  # noqa: BLE001
            print("%s QUERY FAILED: %s" % (q, e))
    t1 = (rb1.get("TRIGger:A:TYPe?") or "").strip().upper()
    t2 = (rb2.get("TRIGger:A:TYPe?") or "").strip().upper()
    if t1 == "BUS" and t2 == "BUS":
        print("AUTOSET VERDICT: Bus trigger PRESERVED (TYPe? BUS "
              "before and after Autoset)")
    elif t2 == "BUS":
        print("AUTOSET VERDICT: TYPe? is BUS after Autoset "
              "(was %r before — readback oddity, check phase 1)" % t1)
    else:
        print("AUTOSET VERDICT: Bus trigger NOT preserved — TYPe? "
              "was %r before Autoset, %r after. The flow re-applies "
              "the Bus trigger setup after Autoset (step 7b); if "
              "that does not restore BUS, S1 stops."
              % (t1, t2))

    # Phase 3: mirror the flow's step 7b (trigger guard) and 7c
    # (horizontal-only re-apply) exactly — same functions, same
    # criteria, so the probe cannot drift from S1. The v10 version
    # of this script re-applied channels + timebase here and never
    # re-wrote the trigger: Autoset had flipped TYPe BUS -> EDGE,
    # nothing restored it, and phase 4 armed on the EDGE trigger —
    # so the "NO trigger in 60 s" conclusion said nothing about
    # the 0x50/0x17 Bus trigger (run-report §22). This version:
    #   * re-writes the Bus trigger ONLY if Autoset changed the
    #     type (phase-2 TYPe? != BUS), then verifies TYPe? is BUS;
    #     if it is not, stop here instead of arming on the wrong
    #     trigger;
    #   * re-applies the horizontal setup ONLY if
    #     _autoset_needs_reapply says the Autoset result fails a
    #     measurement need (window < 400 us or dt too coarse);
    #   * NEVER re-applies channels — Autoset's scale/offset stay,
    #     exactly as Maintainer' recorded manual operation does.
    print("--- phase 3: Bus trigger guard + conditional horizontal "
          "re-apply, re-check type ---")
    # t2 is the phase-2 TYPe? readback (AUTOSET VERDICT block).
    if t2 != "BUS":
        print("Autoset changed TYPe? to %r — re-writing the Bus "
              "trigger (flow step 7b)." % t2)
        for c in cmd_setup_i2c_trigger(address7=0x50, data=[0x17],
                                       direction="NOCARE"):
            try_write(s, c)
    else:
        print("TYPe? stayed BUS after Autoset — no trigger "
              "re-write needed.")
    try:
        tb2 = float(s.query("HORizontal:SCAle?"))
    except (TypeError, ValueError):
        tb2 = None
    try:
        sr2 = float(s.query("HORizontal:SAMPLERate?"))
        dt2 = 1.0 / sr2 if sr2 else None
    except (TypeError, ValueError):
        dt2 = None
    reasons = _autoset_needs_reapply(
        {"timebase_s_per_div": tb2, "dt_s": dt2},
        CapabilityProfile())
    if reasons:
        print("Autoset horizontal fails the measurement needs: %s "
              "— re-applying 40 us/div + 250000 pts (flow step 7c)."
              % "; ".join(reasons))
        for c in cmd_setup_horizontal(250000, 40e-6, model="MSO46B"):
            try_write(s, c)
    else:
        print("Autoset horizontal meets the needs (window %.0f us, "
              "dt %s ns) — keeping it, channels untouched."
              % (tb2 * 10 * 1e6 if tb2 else float("nan"),
                 dt2 * 1e9 if dt2 else None))
    rb3 = readbacks(s, TRIGGER_QUERIES, "phase 3 readbacks (after "
                    "re-apply)")
    t3 = (rb3.get("TRIGger:A:TYPe?") or "").strip().upper()
    addr3 = (rb3.get("TRIGger:A:BUS:B1:I2C:ADDRess:VALue?") or ""
             ).strip().strip('"')
    data3 = (rb3.get("TRIGger:A:BUS:B1:I2C:DATa:VALue?") or ""
             ).strip().strip('"')
    if t3 != "BUS":
        print("STOP: TRIGger:A:TYPe? is %r after re-applying the Bus "
              "trigger (expect BUS) — arming now would test the "
              "wrong trigger. Fix the trigger setup before phase 4."
              % t3)
        s.close()
        return
    if addr3 != "1010000" or data3 != "00010111":
        print("WARNING: trigger values after re-apply are address=%r "
              "data=%r (expect \"1010000\"/\"00010111\") — the Bus "
              "trigger condition is not what S1 asked for; phase 4 "
              "still arms, but treat its result with suspicion."
              % (addr3, data3))
    print("phase 3 verdict: Bus trigger restored (TYPe? BUS, "
          "address=%r data=%r) — arming on 0x50/0x17."
          % (addr3, data3))

    # Phase 4: arm, wait for a trigger, re-arm, repeat. Each cycle
    # writes ACQuire:STATE RUN (flow step 8) and polls
    # TRIGger:STATE? until TRIG/STOP/SAVE or the cycle budget runs
    # out. SAVE counts as a trigger event ("acquired", run-report
    # §22): manual p.1732 defines it as "in save mode and is not
    # acquiring data", i.e. the resting state after a completed
    # single-sequence acquisition — the v10 run showed the scope
    # reaching SAVE on DUT bursts while the old TRIG/STOP-only
    # poller reported NO trigger. Each state transition also logs
    # ACQuire:STATE? / STOPAfter? so the ARMED->SAVE cycling seen
    # live can be told apart from a stuck trigger (is the scope
    # still in single-sequence mode, or did Autoset leave it
    # continuous?). The clock is time.monotonic() so the intervals
    # are wall-clock intervals between 0x50/0x17 transactions.
    print("--- phase 4: arm and watch (budget %.0f s, up to %d "
          "triggers on 0x50/0x17) ---" % (budget_s, max_trig))
    t0 = time.monotonic()
    triggers = []  # (elapsed seconds, parsed form) at each trigger
    deadline = t0 + budget_s
    while len(triggers) < max_trig and time.monotonic() < deadline:
        t_arm = time.monotonic()
        s.write("ACQuire:STATE RUN")
        print("t=+%6.2fs armed (ACQuire:STATE RUN)" % (t_arm - t0))
        last_state = None
        while time.monotonic() < deadline:
            state = s.query("TRIGger:STATE?").strip()
            parsed = parse_trigger_state(state)
            if state != last_state:
                extra = ""
                for q in ("ACQuire:STATE?", "ACQuire:STOPAfter?"):
                    try:
                        extra += " %s=%s" % (q, s.query(q).strip())
                    except Exception as e:  # noqa: BLE001
                        extra += " %s=QUERY FAILED (%s)" % (q, e)
                print("t=+%6.2fs TRIGger:STATE? %r (parsed %s)%s"
                      % (time.monotonic() - t0, state, parsed, extra))
                last_state = state
            if parsed in ("triggered", "stopped", "acquired"):
                triggers.append((time.monotonic() - t0, parsed))
                print("t=+%6.2fs TRIGGERED on 0x50/0x17 (cycle %d, "
                      "state parsed %s)"
                      % (triggers[-1][0], len(triggers),
                         triggers[-1][1]))
                break
            time.sleep(POLL_S)
        else:
            print("t=+%6.2fs cycle budget exhausted without a trigger"
                  % (time.monotonic() - t0))
            break

    print("--- SUMMARY ---")
    if not triggers:
        print("RESULT: trigger probe: NO trigger in %.0f s on "
              "0x50/0x17 under S1's new setup. Either the DUT has "
              "not sent a 0x50/0x17 transaction in %.0f s, or the "
              "Bus trigger condition is wrong. Check the phase-1 "
              "readbacks above (TYPe?/CONDition?/ADDRess?/DATa?) "
              "and whether the DUT is transmitting at all."
              % (budget_s, budget_s))
    else:
        print("RESULT: trigger probe: %d trigger(s) on 0x50/0x17 "
              "in %.1f s:" % (len(triggers), time.monotonic() - t0))
        for i, (t_trig, parsed) in enumerate(triggers):
            if i == 0:
                print("  trigger %d at t=+%.2fs (parsed %s; first "
                      "0x50/0x17 transaction after arming)"
                      % (i + 1, t_trig, parsed))
            else:
                print("  trigger %d at t=+%.2fs (parsed %s; "
                      "0x50/0x17 interval %.2fs since trigger %d)"
                      % (i + 1, t_trig, parsed,
                         t_trig - triggers[i - 1][0], i))
        intervals = [triggers[i][0] - triggers[i - 1][0]
                     for i in range(1, len(triggers))]
        if intervals and max(intervals) > 10.0:
            print("  -> longest observed 0x50/0x17 interval %.2fs "
                  "EXCEEDS the old 10 s step-8 timeout: the S1 v9 "
                  "timeout is explained by sparse bursts, and the "
                  "Bus trigger itself works." % max(intervals))
        elif triggers and triggers[0][0] > 10.0:
            print("  -> first 0x50/0x17 transaction came %.2fs after "
                  "arming, past the old 10 s step-8 timeout: same "
                  "conclusion (sparse bursts)." % triggers[0][0])
        else:
            print("  -> 0x50/0x17 transactions are frequent (all "
                  "within 10 s): the Bus trigger works and the v9 "
                  "EDGE timeout is superseded by this setup.")
        if any(p == "acquired" for _t, p in triggers):
            print("  -> note: at least one trigger arrived as SAVE "
                  "(parsed 'acquired', manual p.1732: save mode, "
                  "not acquiring) — the scope's post-acquisition "
                  "resting state in single-sequence mode, not a "
                  "missed trigger.")

    s.close()


if __name__ == "__main__":
    main()
