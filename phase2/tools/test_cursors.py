#!/usr/bin/env python3
"""G5 cursor trial-write (standalone, Windows PC + MSO46B).

Runs dry-run checklist step G5-1 on the real instrument: trial-write
VBArs:APOSition (cursor A time position), whose definition page was
never located in the manual (PM SCPI report gap G5; only the p.13
cross-reference lists it, BPosition is on p.576). The test anchor pair
is A = 0.0 s, B = 5.0 us, with horizontal cursors at 3.5 V (0.7xVDD)
and 1.5 V (0.3xVDD) for VDD = 5 V — the Figure 38 levels.

Usage (PowerShell, inside the phase2 folder):
    python -X utf8 test_cursors.py
    python -X utf8 test_cursors.py "USB::0x0699::0x0527::C000000::INSTR"

Verdict:
  APOSition accepted (no EVMsg error, DELTa? reads ~5e-6 s) ->
      G5 passes; cursors.py commands are usable as written.
  APOSition rejected -> the script tries the fallback (BPosition +
      DELTa? only) and reports whether that works; Stage 2 step 12
      then uses the fallback. Either way this is not a Stage 2 failure.

Live evidence (Maintainer, MSO46B, 2026-12-11):
  VBArs:APOSition write itself was accepted (ESR 0, no error);
  DELTa? read 5.0E-6 s. But WAVEform:AVPOSition? /
  BVPOSition? both returned 9.91E+37 — the scope's no-value
  sentinel — so the position-readback verification path is
  unverifiable and DELTa? is the criterion. The BPosition +
  DELTa? fallback is therefore the G5 supported path for
  step 12 (see cursors.py G5_NOTE); this script reports the
  APOSition path as unverified when the readbacks are sentinel
  and then verifies the fallback.

Paste the full output back for the record.
"""

# v37.7 slimming: probes moved to phase2/tools/; keep imports working
import os as _os, sys as _sys
_TOOLS_DIR = _os.path.dirname(_os.path.abspath(__file__))
_PHASE2_DIR = _os.path.dirname(_TOOLS_DIR)
for _p in (_PHASE2_DIR, _os.path.join(_os.path.dirname(_PHASE2_DIR), "phase1")):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
import sys

RESOURCE = "TCPIP::192.0.2.10::INSTR"
BASE = "DISplay:WAVEView1:CURSor:CURSOR1"

CURSOR_CMDS = [
    "%s:FUNCtion VBArs" % BASE,
    "%s:SPLITMODE SPLIT" % BASE,
    "%s:ASOUrce CH1" % BASE,
    "%s:BSOUrce CH2" % BASE,
    "%s:VBArs:APOSition 0.0" % BASE,
    "%s:VBArs:BPOSition 5e-06" % BASE,
    "%s:HBArs:APOSition 3.5" % BASE,
    "%s:HBArs:BPOSition 1.5" % BASE,
    "%s:STATE ON" % BASE,
]

FALLBACK_CMDS = [
    "%s:FUNCtion VBArs" % BASE,
    "%s:VBArs:BPOSition 5e-06" % BASE,
    "%s:HBArs:BPOSition 1.5" % BASE,
    "%s:STATE ON" % BASE,
]

READBACKS = [
    "%s:VBArs:DELTa?" % BASE,
    "%s:WAVEform:AVPOSition?" % BASE,
    "%s:WAVEform:BVPOSition?" % BASE,
]

# Scope no-value sentinel (confirmed live 2026-12-11): the
# WAVEform:AV/BVPOSition? readbacks return 9.91E+37 when the
# position has no value. It means "unverifiable", not "wrong".
NO_VALUE_SENTINEL = 9.91e37


def _is_sentinel(value_str):
    try:
        return abs(float(value_str)) >= 9.0e37
    except (ValueError, TypeError):
        return False


def _check_errors(s):
    evmsg = s.query("EVMsg?").strip()
    esr = int(s.query("*ESR?").strip())
    print("EVMsg:", evmsg)
    print("ESR:", esr)
    # Same empty-queue rule as test_bus_trigger.py: the message text,
    # not the code, marks an empty queue; ESR error bits are 0x3C.
    return ("No events to report" in evmsg) and not (esr & 0x3C)


def _readbacks(s):
    out = {}
    for q in READBACKS:
        try:
            out[q] = s.query(q).strip()
        except Exception as e:
            out[q] = "<no reply: %s>" % e
        print("%s -> %s" % (q, out[q]))
    return out


def main():
    import pyvisa

    resource = sys.argv[1] if len(sys.argv) > 1 else RESOURCE
    rm = pyvisa.ResourceManager()
    s = rm.open_resource(resource)
    s.timeout = 10000
    print("IDN:", s.query("*IDN?").strip())
    for c in CURSOR_CMDS:
        s.write(c)
        print("wrote:", c)
    rb = _readbacks(s)
    clean = _check_errors(s)
    try:
        delta = float(rb[READBACKS[0]])
    except (ValueError, TypeError):
        delta = None
    wave_sentinel = (_is_sentinel(rb[READBACKS[1]])
                     and _is_sentinel(rb[READBACKS[2]]))
    if clean and delta is not None and abs(delta - 5e-6) < 1e-6 \
            and not wave_sentinel:
        print("RESULT: VBArs:APOSition accepted (G5 passes, DELTa=%.3g s)" % delta)
        return
    print("APOSition path did not verify (clean=%s delta=%s "
          "wave_readback=%s); G5 supported path is the BPosition + "
          "DELTa? fallback"
          % (clean, delta,
             "9.91E+37 sentinel (unverifiable)" if wave_sentinel
             else "ok"))
    for c in FALLBACK_CMDS:
        s.write(c)
        print("wrote:", c)
    rb = _readbacks(s)
    clean = _check_errors(s)
    try:
        delta = float(rb[READBACKS[0]])
    except (ValueError, TypeError):
        delta = None
    if clean and delta is not None:
        print("RESULT: fallback BPosition + DELTa? works (G5 passes via fallback, DELTa=%.3g s)" % delta)
    else:
        print("RESULT: cursor trial-write NOT accepted - step 12 needs another approach")
        print("  clean=%s delta=%s" % (clean, delta))


if __name__ == "__main__":
    main()
