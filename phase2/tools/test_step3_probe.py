#!/usr/bin/env python3
"""Step-3 channel-setup probe (standalone, Windows PC + MSO46B).

S1 with v7 failed at step 3-channels:
    FlowError: step 3-channels: instrument error EVMsg?=[] ESR=16
ESR=16 is EXE (0x10, execution error). Step 2 passed, so its *ESR?
read cleared ESR -- the EXE comes from one of step 3's own
commands. The 10 commands are exactly what phase2/instrument.py
cmd_setup_channel() sends (CH1 then CH2, imported here so the probe
can never drift from the flow):
    CH<x>:COUPling DC
    CH<x>:TERmination 1.0E6
    CH<x>:BANdwidth FULl
    CH<x>:SCAle 1
    CH<x>:OFFSet 2.5

All five are syntactically legal per the 4-5-6 manual pp.445-468,
and the values are in range per the 4 Series MSO datasheet (offset
range at 1 V/div, 1 MOhm input, is +/-100 V; termination is 50 Ohm
or 1 MOhm; bandwidth FULl is a legal argument). The EXE is therefore
most likely a value/state conflict, not a syntax error. Prime
suspects (manual basis):
  (1) TERmination 1.0E6 -- manual p.468: "The available arguments
      depend on the instrument model and the attached accessories."
      With a TPP1000 attached the termination is probe-determined
      (1 MOhm); the firmware may reject the write outright.
  (2) OFFSet 2.5 -- in range per the datasheet, but the acceptable
      range depends on the current scale/probe state; the probe
      binary-searches it below if it fails.
  (3) BANdwidth FULl -- legal per manual p.445, but probe-limited
      bandwidth may interact with it.

This script sends the 10 commands one at a time and reads EVMsg? /
*ESR? after each (immediately, then again after a 0.3 s settle, to
catch asynchronously queued error text -- the live S1 failure
showed EVMsg?=[] with ESR=16, i.e. the message text was missing at
first drain). It does NOT stop at the first failure, so a second
failing command is also visible. Phase 2 then tests the acceptable
alternative for each failed command.

Usage (PowerShell, inside the phase2 folder):
    python -X utf8 test_step3_probe.py
    python -X utf8 test_step3_probe.py "USB::0x0699::0x0527::C000000::INSTR"

What to paste back: the whole output (especially the lines marked
FAIL and the SUMMARY at the end).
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
SETTLE_S = 0.3

# Phase-2 alternative values per command (only used when that
# command fails in phase 1).
OFFSET_TRIALS = [0.0, 1.0, 2.0, 2.5]
BANDWIDTH_TRIAL = "CH%d:BANdwidth 500E6"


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
    """(msgs, esr_raw, esr_error_bits) right now, plus a second
    drain after a settle delay when the queue was empty but ESR
    shows an error (async error text)."""
    msgs = drain(s)
    esr_raw = int(s.query("*ESR?").strip())
    esr_err = esr_raw & 0x3C
    if not msgs and esr_err:
        time.sleep(SETTLE_S)
        msgs = drain(s)
    return msgs, esr_raw, esr_err


def try_write(s, cmd):
    """Write one command, check errors, print the outcome.
    Returns (msgs, esr_err)."""
    s.write(cmd)
    print("wrote: %s" % cmd)
    msgs, esr_raw, esr_err = check(s)
    if msgs or esr_err:
        print("  FAIL: EVMsg?=%r ESR=%d (error bits %d)"
              % (msgs, esr_raw, esr_err))
    else:
        print("  ok: EVMsg empty ESR=%d" % esr_raw)
    return msgs, esr_err


def main():
    import pyvisa

    from instrument import cmd_setup_channel

    resource = sys.argv[1] if len(sys.argv) > 1 else RESOURCE
    rm = pyvisa.ResourceManager()
    s = rm.open_resource(resource)
    s.timeout = 10000
    print("IDN:", s.query("*IDN?").strip())

    # Clean start (same as flow step 2): *CLS clears the queue and
    # ESR, so anything found later is from this script's commands.
    s.write("*CLS")
    msgs, esr_raw, esr_err = check(s)
    print("after *CLS: EVMsg?=%r ESR=%d" % (msgs, esr_raw))

    # Initial state (readbacks): probe, coupling, termination,
    # bandwidth, scale, offset, display state per channel.
    print("--- initial state ---")
    for ch in (1, 2):
        for q in ("PRObe:ID?", "COUPling?", "TERmination?",
                  "BANdwidth?", "SCAle?", "OFFSet?"):
            try:
                print("CH%d:%s %s" % (ch, q, s.query(
                    "CH%d:%s" % (ch, q)).strip()))
            except Exception as e:  # noqa: BLE001 - probe must not die
                print("CH%d:%s QUERY FAILED: %s" % (ch, q, e))
        try:
            print("CH%d display STATE? %s" % (
                ch, s.query("DISPlay:GLOBal:CH%d:STATE?" % ch).strip()))
        except Exception as e:  # noqa: BLE001 - probe must not die
            print("CH%d display STATE? QUERY FAILED: %s" % (ch, e))

    # Phase 1: the 10 step-3 commands, one at a time.
    print("--- phase 1: step-3 commands one at a time ---")
    failures = []  # (ch, cmd, msgs, esr_err)
    for ch in (1, 2):
        for cmd in cmd_setup_channel(ch, 5.0, scale_v_per_div=1.0,
                                     offset_v=2.5):
            msgs, esr_err = try_write(s, cmd)
            if msgs or esr_err:
                failures.append((ch, cmd, msgs, esr_err))

    # Phase 2: acceptable alternative for each failed command.
    if failures:
        print("--- phase 2: alternatives for failed commands ---")
        for ch, cmd, msgs, esr_err in failures:
            if ":TERmination" in cmd:
                cur = s.query("CH%d:TERmination?" % ch).strip()
                print("CH%d:TERmination? now %s (termination fixed by "
                      "hardware -- manual p.468; fix: always try the "
                      "write, tolerate ONLY error 241, log it, read "
                      "back TERmination? and continue with the readback "
                      "value; probe-independent, so it works on MSO 2 "
                      "too, which has no probe SCPI; run-report §20)"
                      % (ch, cur))
            elif ":OFFSet" in cmd:
                for v in OFFSET_TRIALS:
                    trial = "CH%d:OFFSet %g" % (ch, v)
                    m2, e2 = try_write(s, trial)
                    print("  OFFSet trial %g V: %s"
                          % (v, "ACCEPTED" if not (m2 or e2)
                             else "rejected"))
                    if not (m2 or e2) and v == 2.5:
                        break
                print("  (highest accepted OFFSet above bounds the "
                      "usable range at 1 V/div with this probe)")
            elif ":BANdwidth" in cmd:
                m2, e2 = try_write(s, BANDWIDTH_TRIAL % ch)
                print("  BANdwidth 500E6 numeric trial: %s"
                      % ("ACCEPTED" if not (m2 or e2) else "rejected"))
            else:
                print("  no alternative trial for %r" % cmd)

    print("--- SUMMARY ---")
    if not failures:
        print("RESULT: step-3 probe: all 10 commands accepted, "
              "EVMsg empty, ESR error bits 0 -- the S1 step-3 EXE "
              "did NOT reproduce in isolation. Suspect state carried "
              "over from earlier steps, or an async/timing effect; "
              "paste the full output for analysis.")
    else:
        print("RESULT: step-3 probe: %d command(s) failed:"
              % len(failures))
        for ch, cmd, msgs, esr_err in failures:
            print("  CH%d %r -> EVMsg?=%r ESR error bits=%d"
                  % (ch, cmd, msgs, esr_err))

    s.close()


if __name__ == "__main__":
    main()
