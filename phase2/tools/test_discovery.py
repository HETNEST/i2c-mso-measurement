#!/usr/bin/env python3
"""Instrument-discovery probe (standalone, Windows PC).

Maintainer' direction (2026-12-11 17:33): instrument connection must
show the MODEL like NI MAX so the user cannot connect to the
wrong instrument. This probe runs the backend discovery
(discovery.py) once and prints the MAX-style listing — model,
resource, interface, serial, offline marks — plus the deduped
GUI list, so Maintainer can paste it back for verification.

v17 live run (Maintainer, 2026-12-14) established three facts this
probe now exercises (run-report §33):
  * The S1 LAN address (192.0.2.10) was NOT in the VISA
    enumeration — list_resources returns configured resources
    only, it does not scan the subnet. Manual/remembered
    candidates (--host / --extra) are probed as extras.
  * The same MSO46B enumerated twice (USB0::... and USB::...);
    same serial+interface collapses to one GUI row (USB0::
    spelling). After Maintainer re-searched in NI MAX, enumeration
    gave x3 (USB0::, TCPIP0::192.0.2.10::inst0::, USB::,
    all reachable, 1.05 s): USB vs LAN are different connection
    methods, GUI keeps both rows, interface labelled. Manual
    IP is the backup when the list is empty/missing the scope.
  * Probing a stale link-local entry triggered an NI VISA
    access violation; probes now run in child processes so a
    native crash cannot take down the listing (default;
    --no-isolate restores in-process probing for comparison).

This probe PRINTS offline entries (marked) for comparison, but
the GUI presentation rule (Maintainer 2026-12-11 17:36-17:37) is:
flat list, reachable only, one row per (instrument,
interface) — USB and LAN rows for one scope both appear,
interface labelled — model first — the "GUI LIST" section below is exactly that.
Probing sends ONLY "*IDN?" per resource (short timeout, session
closed right after) — it does not change any instrument state,
so it is safe to run while the scope is set up for measurement.

Usage (PowerShell, inside the phase2 folder):
    python -X utf8 test_discovery.py
    python -X utf8 test_discovery.py --host 192.0.2.10
    (--host probes hislip0 AND inst0; LAN enumeration likewise
    expands to both protocols, GUI rows LAN-HiSLIP / LAN)
    python -X utf8 test_discovery.py --extra "TCPIP::192.0.2.10::INSTR"
    python -X utf8 test_discovery.py --backend @py
    python -X utf8 test_discovery.py --timeout 2

What to paste back: the whole output (listing, GUI list,
summary, elapsed).
"""

# v37.7 slimming: probes moved to phase2/tools/; keep imports working
import os as _os, sys as _sys
_TOOLS_DIR = _os.path.dirname(_os.path.abspath(__file__))
_PHASE2_DIR = _os.path.dirname(_TOOLS_DIR)
for _p in (_PHASE2_DIR, _os.path.join(_os.path.dirname(_PHASE2_DIR), "phase1")):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
import argparse
import time


def main():
    ap = argparse.ArgumentParser(
        description="MAX-style instrument discovery probe "
                    "(model + resource per VISA entry).")
    ap.add_argument("--backend", default=None,
                    help="VISA backend (default: system default; "
                         "e.g. @py for PyVISA-py)")
    ap.add_argument("--timeout", type=float, default=1.5,
                    help="per-resource probe timeout s "
                         "(default 1.5)")
    ap.add_argument("--host", action="append", default=[],
                    metavar="IP_OR_HOSTNAME",
                    help="manual instrument IP/hostname, probed "
                         "as an extra candidate (repeatable); "
                         "this is what the GUI manual-IP field "
                         "will feed discovery")
    ap.add_argument("--extra", action="append", default=[],
                    metavar="RESOURCE",
                    help="extra candidate VISA resource string "
                         "(repeatable), e.g. the remembered "
                         "last-connected resource")
    ap.add_argument("--no-isolate", action="store_true",
                    help="probe in-process instead of child "
                         "processes (default: isolated, so a "
                         "native VISA crash kills one probe, "
                         "not the listing)")
    args = ap.parse_args()

    from discovery import (discover_instruments, format_discovery,
                           gui_instruments, host_candidates)
    from live_session import hislip_backend_support

    extras = list(args.extra)
    for host in args.host:
        # Manual IP probes BOTH LAN protocols (HiSLIP batch).
        extras.extend(host_candidates(host))
    support = hislip_backend_support(args.backend)
    print("HiSLIP backend support: %s -- %s"
          % (support["supported"], support["note"]))
    print("--- instrument discovery (backend=%s, timeout=%.1f s, "
          "isolated=%s, extras=%d) ---"
          % (args.backend or "system default", args.timeout,
             not args.no_isolate, len(extras)))
    t0 = time.monotonic()
    entries = discover_instruments(
        backend=args.backend, timeout_s=args.timeout,
        extra_resources=extras,
        expand_lan_protocols=True,
        isolate=False if args.no_isolate else None)
    elapsed = time.monotonic() - t0
    for line in format_discovery(entries):
        print(line)
    print("--- GUI LIST (flat, reachable only, one row per "
          "instrument+interface) ---")
    gui = gui_instruments(entries)
    if gui:
        for line in format_discovery(gui):
            print(line)
    else:
        print("(empty — no reachable instrument; search in "
              "NI MAX first, or use --host manual IP backup)")
    reachable = [e for e in entries if e["reachable"]]
    serials = sorted({e["serial"] for e in reachable if e["serial"]})
    print("--- SUMMARY ---")
    print("resources: %d, reachable: %d, distinct serials: %s, "
          "gui rows: %d, elapsed %.2f s"
          % (len(entries), len(reachable),
             ", ".join(serials) or "(none)", len(gui), elapsed))
    for e in reachable:
        print("  %s  idn=%r" % (e["resource"], e["idn"]))


if __name__ == "__main__":
    main()
