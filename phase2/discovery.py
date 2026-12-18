#!/usr/bin/env python3
"""Phase 2 instrument discovery — MAX-style model/serial listing.

the project owner's direction (2026-12-11 17:33): the instrument-connection UI
must show the instrument MODEL next to each VISA resource, like
NI MAX, so the user cannot connect to the wrong instrument. A bare
resource string ("TCPIP0::192.0.2.10::inst0::INSTR") does not
say what is on the other end; the model/serial from *IDN? does.
Presentation rules (the project owner 2026-12-11 17:36-17:37): the GUI lists
ONLY reachable instruments (unreachable entries are not shown),
as one FLAT list (no Devices-and-Interfaces / Network-Devices
grouping), model first. This backend still returns every entry
with its reachable flag for debugging/records; filtering is a
presentation-layer decision (gui_instruments() below encodes it).

Behaviour:
  * Enumerate VISA resources (PyVISA list_resources — USB and
    TCPIP INSTR/SOCKET alike, whatever the backend reports).
  * Probe each with a short timeout: open the session, send ONLY
    "*IDN?", parse model/serial, close. Probing must never change
    instrument state — no *RST, no settings writes (the session
    timeout / socket terminations are PC-side session config, not
    instrument state).
  * No answer (open failure, timeout, garbage) marks that entry
    reachable=False with the error recorded; discovery as a whole
    never dies on one dead resource (the project owner's MAX shows three
    offline TekscopeSW entries next to the live MSO46B).
  * The same instrument reachable through several resources is
    listed once PER RESOURCE in the backend result (debug), but
    exactly one entry per (serial, interface) is marked primary
    — the GUI shows only primary entries. Same serial + same
    interface is a duplicate spelling and collapses to one row
    (the project owner's v17 live run, 2026-12-14: the MSO46B enumerated
    twice as USB0::... and USB::...); same serial on DIFFERENT
    interfaces (USB vs LAN) is a different connection method
    and stays as separate GUI rows, interface labelled (after
    the project owner re-searched in NI MAX the same scope enumerated x3:
    USB0::, TCPIP0::192.0.2.10::inst0::, USB:: — GUI rows:
    USB + LAN). Primary preference within an interface: INSTR
    over SOCKET, board-index spelling ("USB0::") over bare
    ("USB::"), then enumeration order.
  * Extra candidate resources (extra_resources) are probed too:
    a manually entered IP/host (tcpip_resource()) or the last
    successfully connected resource (settings.last_resource).
    VISA enumeration only returns CONFIGURED resources — it does
    not scan the subnet, so the S1 LAN address 192.0.2.10
    was absent from the project owner's first v17 enumeration entirely.
    Enumeration freshness depends on the NI MAX configuration:
    after the project owner re-searched in MAX, the LAN entry enumerated and
    answered (IP unchanged), so manual entry is the BACKUP path
    — the GUI offers it (with a "search in NI MAX first" hint)
    when the list is empty or the instrument is missing, not as
    the primary flow. Extras join the GUI list only when
    reachable, same rule. Exact-string duplicates of enumerated
    resources are probed once.
  * Probes run in parallel and the whole sweep has a hard
    wall-clock cap, so N dead resources cost ~one timeout, not N
    timeouts. open_timeout bounds the connect itself — an offline
    TCPIP entry can otherwise block in the OS TCP connect far
    longer than the session timeout.
  * Native-crash isolation: with a real VISA backend, enumeration
    and every probe run in a CHILD PROCESS (this file re-invoked
    with --list / --probe-one, JSON on stdout); the parent never
    touches the VISA library. the project owner's v17 run hit an NI VISA
    access violation probing a stale link-local entry — it
    surfaced as a catchable OSError that time, but a native
    fault in-process can kill the whole GUI. In a child it kills
    only that probe: the entry comes back unreachable with the
    child exit code recorded, every other result intact.
    Trade-off: one Python+PyVISA startup per resource (parallel,
    bounded by the sweep budget; ~0.1-1 s each on the PC) buys
    crash containment. Injected fake ResourceManagers (offline
    tests) probe in-process — a fake cannot fault natively.

Entry shape (dict, JSON-serialisable for the GUI):
  model, serial, vendor, firmware   from *IDN? (None if unknown)
  resource                          VISA resource string
  interface                         "USB" / "LAN" / "GPIB" / "ASRL"
                                    / "other"
  transport                         "INSTR" / "SOCKET" / None
  reachable                         True iff *IDN? answered
  idn                               raw *IDN? reply (None if none)
  error                             why not reachable / unparsable
  same_serial_count                 entries sharing this serial
                                    (1 = unique, 0 = serial unknown)
  primary                           GUI row for this connection:
                                    one per (serial, interface);
                                    reachable serial-less entries
                                    are each primary; unreachable
                                    entries never are
  source                            "enumerated" / "extra"

PyVISA is imported lazily via live_session.require_pyvisa, same
contract as the rest of Phase 2 (Windows PC only; this VM tests
with a fake ResourceManager).
"""
import concurrent.futures
import json
import os
import subprocess
import sys
import time

from capability import parse_idn
from live_session import open_resource_manager, require_pyvisa

DEFAULT_TIMEOUT_S = 1.5
DEFAULT_MAX_WORKERS = 8
# Overall sweep cap as a multiple of the per-resource timeout:
# open (<=1x) + query (<=1x) + slack (child startup when
# isolated). A probe still running past this is reported
# unreachable instead of blocking the listing.
TOTAL_BUDGET_FACTOR = 3.0


def interface_of(resource):
    """(interface, transport) from a VISA resource string.

    "USB0::0x0699::0x0527::C000000::INSTR"        -> ("USB", "INSTR")
    "TCPIP0::192.0.2.10::inst0::INSTR"        -> ("LAN", "INSTR")
    "TCPIP0::192.0.2.10::4000::SOCKET"        -> ("LAN", "SOCKET")
    """
    head = resource.split("::", 1)[0].upper()
    # Strip the board index digits: USB0 -> USB, TCPIP0 -> TCPIP.
    kind = head.rstrip("0123456789")
    interface = {"USB": "USB", "TCPIP": "LAN", "GPIB": "GPIB",
                 "ASRL": "ASRL"}.get(kind, "other")
    tail = resource.rsplit("::", 1)[-1].upper()
    transport = tail if tail in ("INSTR", "SOCKET") else None
    return interface, transport


def tcpip_resource(host, socket=False):
    """VISA resource for a manually entered IP/hostname.

    The GUI manual-IP field (spec note, run-report §33) feeds the
    typed host through here and passes the result as an
    extra_resources candidate. socket=True selects the raw
    Tektronix port-4000 SOCKET form; default is the VXI-11/LXI
    INSTR form S1 uses ("TCPIP::192.0.2.10::INSTR" family).
    A full resource string is rejected — pass those to
    extra_resources directly, never wrap them twice.
    """
    host = (host or "").strip()
    if not host:
        raise ValueError("empty host for manual instrument entry")
    if "::" in host or any(c.isspace() for c in host):
        raise ValueError(
            "%r is not a bare IP/hostname; pass full VISA "
            "resource strings via extra_resources" % host)
    if socket:
        return "TCPIP0::%s::4000::SOCKET" % host
    return "TCPIP0::%s::inst0::INSTR" % host


def _blank_entry(resource, source="enumerated"):
    interface, transport = interface_of(resource)
    return {"model": None, "serial": None, "vendor": None,
            "firmware": None, "resource": resource,
            "interface": interface, "transport": transport,
            "reachable": False, "idn": None, "error": None,
            "same_serial_count": 0, "primary": False,
            "source": source}


def probe_resource(rm, resource, timeout_s=DEFAULT_TIMEOUT_S,
                   source="enumerated"):
    """Probe one resource on an existing ResourceManager.

    Sends only "*IDN?"; the session is always closed. Never
    raises — every failure lands in entry["error"].
    """
    entry = _blank_entry(resource, source)
    inst = None
    try:
        # open_timeout bounds the connect itself (offline TCPIP
        # entries); the session timeout bounds the *IDN? read.
        inst = rm.open_resource(resource,
                                open_timeout=int(timeout_s * 1000))
        inst.timeout = int(timeout_s * 1000)
        if entry["transport"] == "SOCKET":
            # Raw socket (Tek port 4000): replies are newline-
            # terminated; without a read termination the query
            # would wait for the full timeout on every probe.
            inst.read_termination = "\n"
            inst.write_termination = "\n"
        idn = inst.query("*IDN?").strip()
    except Exception as e:  # noqa: BLE001 - one dead resource
        entry["error"] = "%s: %s" % (type(e).__name__, e)
        return entry
    finally:
        if inst is not None:
            try:
                inst.close()
            except Exception:
                pass
    entry["idn"] = idn
    entry["reachable"] = True
    try:
        ident = parse_idn(idn)
    except ValueError as e:
        # It answered, so it is reachable — but never guess a
        # model from a malformed reply (capability.parse_idn
        # contract); the GUI shows the raw IDN instead.
        entry["error"] = str(e)
        return entry
    entry.update(model=ident["model"], serial=ident["serial"],
                 vendor=ident["vendor"], firmware=ident["firmware"])
    return entry


def _probe_with_own_rm(rm_factory, resource, timeout_s, source):
    rm = rm_factory()
    try:
        return probe_resource(rm, resource, timeout_s, source)
    finally:
        try:
            rm.close()
        except Exception:
            pass


# --- child-process isolation -------------------------------------
# The child is this same file: `python discovery.py --list` or
# `--probe-one RESOURCE`, one JSON object on stdout. Parent-side
# helpers below turn ANY child failure (crash, timeout, garbage)
# into an unreachable entry — discovery never dies with a probe.

def _child_command(child_cmd, backend, timeout_s, mode_args):
    cmd = list(child_cmd) if child_cmd else [
        sys.executable, os.path.abspath(__file__)]
    cmd += mode_args + ["--timeout", repr(float(timeout_s))]
    if backend:
        cmd += ["--backend", backend]
    return cmd


def _run_child(cmd, budget_s):
    """Run one discovery child; return (parsed_json, error)."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=max(0.1, budget_s))
    except subprocess.TimeoutExpired:
        return None, "probe process exceeded %.1f s budget" % budget_s
    except OSError as e:
        return None, "probe process failed to start: %s" % e
    out = (proc.stdout or "").strip().splitlines()
    if out:
        try:
            return json.loads(out[-1]), None
        except ValueError:
            pass
    tail = (proc.stderr or "").strip().splitlines()
    detail = tail[-1][:200] if tail else "no output"
    return None, ("probe process exited %d (native VISA crash "
                  "isolated): %s" % (proc.returncode, detail))


def _list_isolated(backend, timeout_s, child_cmd):
    cmd = _child_command(child_cmd, backend, timeout_s, ["--list"])
    data, error = _run_child(cmd, timeout_s * TOTAL_BUDGET_FACTOR)
    if error or not isinstance(data, dict) \
            or not isinstance(data.get("resources"), list):
        # Enumeration itself failed/crashed: report no enumerated
        # resources rather than dying; extras still get probed.
        return [], error or "enumeration returned no resource list"
    return [str(r) for r in data["resources"]], None


def _probe_isolated(backend, resource, timeout_s, source,
                    child_cmd, budget_s):
    cmd = _child_command(child_cmd, backend, timeout_s,
                         ["--probe-one", resource])
    data, error = _run_child(cmd, budget_s)
    if error or not isinstance(data, dict) \
            or data.get("resource") != resource:
        entry = _blank_entry(resource, source)
        entry["error"] = error or "probe process returned garbage"
        return entry
    entry = _blank_entry(resource, source)
    entry.update({k: data.get(k) for k in entry if k in data})
    entry["resource"] = resource
    entry["source"] = source
    return entry


def _child_main(argv):
    """Child entry point: enumerate or probe one, JSON to stdout.

    Runs the real PyVISA path; a native fault here kills only
    this process, which is the point. Errors that Python can
    catch are reported in-band like the in-process path.
    """
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--probe-one", default=None)
    ap.add_argument("--backend", default=None)
    ap.add_argument("--timeout", type=float,
                    default=DEFAULT_TIMEOUT_S)
    args = ap.parse_args(argv)
    pyvisa = require_pyvisa()
    rm = open_resource_manager(pyvisa, args.backend)
    try:
        if args.list:
            print(json.dumps(
                {"resources": list(rm.list_resources())}))
        else:
            print(json.dumps(probe_resource(
                rm, args.probe_one, args.timeout)))
    finally:
        try:
            rm.close()
        except Exception:
            pass
    return 0


# --- primary selection / GUI presentation ------------------------

_TRANSPORT_RANK = {"INSTR": 0, "SOCKET": 1, None: 2}


def _primary_rank(index, entry):
    head = entry["resource"].split("::", 1)[0]
    # Board-index spelling ("USB0::", "TCPIP0::") beats the bare
    # duplicate spelling ("USB::") the project owner's PC enumerates.
    bare = 0 if head and head[-1].isdigit() else 1
    return (_TRANSPORT_RANK.get(entry["transport"], 2),
            bare, index)


def _annotate(entries):
    """same_serial_count + one primary per (serial, interface).

    Same serial + same interface = duplicate spelling, one GUI
    row; same serial on different interfaces (USB vs LAN) =
    different connection methods, one row each (§33).
    same_serial_count stays the per-serial total (x3 note).
    """
    counts = {}
    for e in entries:
        if e["serial"]:
            counts[e["serial"]] = counts.get(e["serial"], 0) + 1
    best = {}
    for i, e in enumerate(entries):
        e["primary"] = False
        if e["serial"]:
            e["same_serial_count"] = counts[e["serial"]]
            if e["reachable"]:
                key = (e["serial"], e["interface"])
                rank = _primary_rank(i, e)
                if key not in best or rank < best[key][0]:
                    best[key] = (rank, i)
        elif e["reachable"]:
            # Answered but no serial to dedup on: its own row.
            e["primary"] = True
    for _rank, i in best.values():
        entries[i]["primary"] = True
    return entries


def gui_instruments(entries):
    """The GUI connection list: flat, reachable only, one row
    per (instrument, interface) — USB and LAN rows for the same
    scope both appear, interface labelled in the entry; model
    first by the entry's own fields. Order follows discovery
    order."""
    return [e for e in entries if e["reachable"] and e["primary"]]


def discover_instruments(backend=None, timeout_s=DEFAULT_TIMEOUT_S,
                         max_workers=DEFAULT_MAX_WORKERS,
                         rm_factory=None, resources=None,
                         extra_resources=None, isolate=None,
                         _child_cmd=None):
    """List instruments MAX-style: one entry per VISA resource.

    extra_resources: candidate resource strings probed in
    addition to enumeration (manual IP via tcpip_resource(), or
    the remembered last-connected resource). Exact duplicates of
    enumerated resources are probed once, as enumerated.
    isolate: child-process probing (see module docstring);
    defaults to True with a real backend, False with an injected
    rm_factory (offline tests). rm_factory / resources /
    _child_cmd are injectable for offline tests; on the
    deployment PC they default to real PyVISA (backend None =
    system default, never passed through as an argument —
    live_session.open_resource_manager). Entries keep
    enumeration order, extras last.
    """
    if isolate is None:
        isolate = rm_factory is None
    if not isolate and rm_factory is None:
        pyvisa = require_pyvisa()
        rm_factory = lambda: open_resource_manager(pyvisa, backend)  # noqa: E731
    if resources is None:
        if isolate:
            resources, _enum_error = _list_isolated(
                backend, timeout_s, _child_cmd)
        else:
            rm = rm_factory()
            try:
                resources = list(rm.list_resources())
            finally:
                rm.close()
    plan = [(r, "enumerated") for r in resources]
    seen = {r.upper() for r in resources}
    for r in extra_resources or []:
        if r and r.upper() not in seen:
            seen.add(r.upper())
            plan.append((r, "extra"))
    entries = [None] * len(plan)
    if plan:
        budget_s = timeout_s * TOTAL_BUDGET_FACTOR
        deadline = time.monotonic() + budget_s
        pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=max(1, min(max_workers, len(plan))))
        try:
            futures = {}
            for i, (res, source) in enumerate(plan):
                if isolate:
                    fut = pool.submit(
                        _probe_isolated, backend, res, timeout_s,
                        source, _child_cmd,
                        max(0.1, deadline - time.monotonic()))
                else:
                    fut = pool.submit(_probe_with_own_rm, rm_factory,
                                      res, timeout_s, source)
                futures[fut] = i
            done, pending = concurrent.futures.wait(
                futures, timeout=max(0.0, deadline - time.monotonic()))
            for fut in done:
                entries[futures[fut]] = fut.result()
            for fut in pending:
                res, source = plan[futures[fut]]
                entry = _blank_entry(res, source)
                entry["error"] = ("probe exceeded %.1f s sweep "
                                  "budget" % budget_s)
                entries[futures[fut]] = entry
        finally:
            # Do not wait for stuck probes: the budget cap is the
            # point. Their VISA/child timeouts bound them.
            pool.shutdown(wait=False)
    return _annotate(entries)


def format_discovery(entries):
    """MAX-style lines: model + resource, offline marked.

        MSO46B  "USB0::0x0699::0x0527::C000000::INSTR"  (USB, S/N C000000, same instrument x2, primary)
        MSO46B  "USB::0x0699::0x0527::C000000::INSTR"  (USB, S/N C000000, same instrument x2, duplicate)
        MSO46B  "TCPIP0::192.0.2.10::inst0::INSTR"  (LAN, S/N C000000, extra candidate)
        (offline)  "TCPIP0::127.0.0.1::inst0::INSTR"  (LAN, no response: ...)
    """
    lines = []
    for e in entries:
        name = e["model"] or ("(unknown model)" if e["reachable"]
                              else "(offline)")
        notes = [e["interface"] + (" " + e["transport"]
                                   if e["transport"] == "SOCKET"
                                   else "")]
        if e["serial"]:
            notes.append("S/N %s" % e["serial"])
        if e["same_serial_count"] > 1:
            notes.append("same instrument x%d, %s"
                         % (e["same_serial_count"],
                            "primary" if e["primary"]
                            else "duplicate"))
        if e.get("source") == "extra":
            notes.append("extra candidate")
        if not e["reachable"]:
            notes.append("no response: %s" % e["error"])
        elif e["error"]:
            notes.append(e["error"])
        lines.append('%-16s "%s"  (%s)'
                     % (name, e["resource"], ", ".join(notes)))
    return lines


if __name__ == "__main__":
    sys.exit(_child_main(sys.argv[1:]))
