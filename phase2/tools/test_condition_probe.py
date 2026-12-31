#!/usr/bin/env python3
"""Trigger-condition acceptance probe (Windows PC + MSO46B).

STOP / REPEATstart / ACKMISS were added to the flow offline
(manual p.1638) for the GUI trigger settings; they have never run
on the real scope. This probe writes each condition, reads back
TRIGger:A:TYPe? and TRIGger:A:BUS:B1:I2C:CONDition?, and drains
the error queue — acceptance only, no acquisition, so it is safe
to run any time. Paste the output back for verification.

Usage (phase2 directory):
    python -X utf8 test_condition_probe.py
    python -X utf8 test_condition_probe.py --resource USB0::...
"""

# v37.7 slimming: probes moved to phase2/tools/; keep imports working
import os as _os, sys as _sys
_TOOLS_DIR = _os.path.dirname(_os.path.abspath(__file__))
_PHASE2_DIR = _os.path.dirname(_TOOLS_DIR)
for _p in (_PHASE2_DIR, _os.path.join(_os.path.dirname(_PHASE2_DIR), "phase1")):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
import argparse
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "phase1"))

from instrument import (cmd_setup_i2c_condition_trigger,
                        cmd_trigger_type_query,
                        cmd_trigger_bus_condition_query)
from live_session import LiveSession

CONDITIONS = ("STOP", "REPEATstart", "ACKMISS")
DEFAULT_RESOURCE = "TCPIP0::192.0.2.10::inst0::INSTR"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--resource", default=DEFAULT_RESOURCE)
    ap.add_argument("--backend", default=None)
    args = ap.parse_args()
    print("condition probe on %s" % args.resource)
    with LiveSession(args.resource, visa_backend=args.backend) as s:
        print("IDN: %s" % s.query("*IDN?").strip())
        s.write("HEADer 0")
        for cond in CONDITIONS:
            for cmd in cmd_setup_i2c_condition_trigger(cond):
                s.write(cmd)
            trig_type = s.query(cmd_trigger_type_query()).strip()
            readback = s.query(
                cmd_trigger_bus_condition_query()).strip()
            errs = s.drain_errors()
            esr = s.check_esr()
            ok = (trig_type.upper().endswith("BUS")
                  and cond.upper() in readback.upper()
                  and not errs and not esr)
            print("%-12s TYPe?=%r CONDition?=%r errors=%r esr=%s %s"
                  % (cond, trig_type, readback, errs, esr,
                     "OK" if ok else "CHECK"))
    print("done — paste this output back")


if __name__ == "__main__":
    main()
