#!/usr/bin/env python3
"""Phase 2 instrument discovery — MAX-style model/serial listing.

Maintainer' direction (2026-12-11 17:33): the instrument-connection UI
must show the instrument MODEL next to each VISA resource, like
NI MAX, so the user cannot connect to the wrong instrument. A bare
resource string ("TCPIP0::192.0.2.10::inst0::INSTR") does not
say what is on the other end; the model/serial from *IDN? does.
Presentation rules (Maintainer 2026-12-11 17:36-17:37): the GUI lists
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
    never dies on one dead resource (Maintainer' MAX shows three
    offline TekscopeSW entries next to the live MSO46B).
  * The same instrument reachable through several resources is
    listed once PER RESOURCE in the backend result (debug), but
    exactly one entry per (serial, interface) is marked primary
    — the GUI shows only primary entries. Same serial + same
    interface is a duplicate spelling and collapses to one row
    (Maintainer' v17 live run, 2026-12-14: the MSO46B enumerated
    twice as USB0::... and USB::...); same serial on DIFFERENT
    interfaces (USB vs LAN) is a different connection method
    and stays as separate GUI rows, interface labelled (after
    Maintainer re-searched in NI MAX the same scope enumerated x3:
    USB0::, TCPIP0::192.0.2.10::inst0::, USB:: — GUI rows:
    USB + LAN). Primary preference within an interface: INSTR
    over SOCKET, board-index spelling ("USB0::") over bare
    ("USB::"), then enumeration order.
  * Extra candidate resources (extra_resources) are probed too:
    a manually entered IP/host (tcpip_resource()) or the last
    successfully connected resource (settings.last_resource).
    VISA enumeration only returns CONFIGURED resources — it does
    not scan the subnet, so the S1 LAN address 192.0.2.10
    was absent from Maintainer' first v17 enumeration entirely.
    Enumeration freshness depends on the NI MAX configuration:
    after Maintainer re-searched in MAX, the LAN entry enumerated and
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
    touches the VISA library. Maintainer' v17 run hit an NI VISA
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
  interface                         "USB" / "LAN" (VXI-11) /
                                    "LAN-HiSLIP" / "GPIB" / "ASRL"
                                    / "other" -- HiSLIP and VXI-11
                                    are different connection
                                    methods, so the same scope
                                    keeps one GUI row per path
                                    (USB / LAN / LAN-HiSLIP)
  protocol                          "HiSLIP" / "VXI-11" / "SOCKET"
                                    / "USB" / ... (from the
                                    resource string)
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

from capability import MODEL_TABLE, parse_idn, verification_status
from live_session import (open_resource_manager, require_pyvisa)

DEFAULT_TIMEOUT_S = 1.5
DEFAULT_MAX_WORKERS = 8
# Overall sweep cap as a multiple of the per-resource timeout:
# open (<=1x) + query (<=1x) + slack (child startup when
# isolated). A probe still running past this is reported
# unreachable instead of blocking the listing.
TOTAL_BUDGET_FACTOR = 3.0


def _tcpip_parts(resource):
    """(host, device_name, transport) for a TCPIP resource, else
    None. Handles the bracketed-IPv6 host form
    "TCPIP0::[fe80::1]::hislip0::INSTR" (the host itself
    contains "::"). device_name is "" when omitted (VXI-11
    default inst0)."""
    import re
    m = re.match(
        r"(?i)TCPIP\d*::(\[[^\]]+\]|[^:]+)"
        r"(?:::([^:]+))?(?:::(INSTR|SOCKET))?$",
        (resource or "").strip())
    if not m:
        return None
    host, device, transport = m.groups()
    return host, (device or ""), (transport or "INSTR").upper()


def protocol_of(resource):
    """LAN/USB protocol from a VISA resource string.

    HiSLIP is selected by the device name (hislip0, optionally
    "hislip0,4880"); inst0 / omitted device name is VXI-11;
    a numeric port + SOCKET is the raw socket. Anything else
    reports its interface kind ("USB", "GPIB", ...).
    """
    parts = _tcpip_parts(resource)
    if parts is not None:
        _host, device, transport = parts
        if transport == "SOCKET":
            return "SOCKET"
        if device.lower().startswith("hislip"):
            return "HiSLIP"
        return "VXI-11"
    head = (resource or "").split("::", 1)[0].upper()
    return head.rstrip("0123456789") or "other"


def interface_of(resource):
    """(interface, transport) from a VISA resource string.

    "USB0::0x0699::0x0527::C000000::INSTR"        -> ("USB", "INSTR")
    "TCPIP0::192.0.2.10::inst0::INSTR"        -> ("LAN", "INSTR")
    "TCPIP0::192.0.2.10::hislip0::INSTR"      -> ("LAN-HiSLIP", "INSTR")
    "TCPIP0::192.0.2.10::4000::SOCKET"        -> ("LAN", "SOCKET")

    HiSLIP gets its own interface label (Maintainer 2026-12-23):
    same serial on USB / LAN (VXI-11) / LAN-HiSLIP is three
    connection methods and keeps three GUI rows, exactly like
    the USB-vs-LAN rule; duplicate spellings within one method
    still collapse to one primary.
    """
    head = resource.split("::", 1)[0].upper()
    # Strip the board index digits: USB0 -> USB, TCPIP0 -> TCPIP.
    kind = head.rstrip("0123456789")
    interface = {"USB": "USB", "TCPIP": "LAN", "GPIB": "GPIB",
                 "ASRL": "ASRL"}.get(kind, "other")
    if protocol_of(resource) == "HiSLIP":
        interface = "LAN-HiSLIP"
    tail = resource.rsplit("::", 1)[-1].upper()
    transport = tail if tail in ("INSTR", "SOCKET") else None
    return interface, transport


def lan_twin_resource(resource):
    """The other LAN protocol's resource for the same host:
    VXI-11 <-> HiSLIP. None for USB/SOCKET/other resources.

    Discovery expansion and the HiSLIP-first connect fallback
    both derive the twin from whichever spelling enumeration
    (or the user) supplied, so a scope configured in NI MAX
    only as inst0 is still probed/tried as hislip0 and vice
    versa."""
    parts = _tcpip_parts(resource)
    if parts is None:
        return None
    host, _device, transport = parts
    if transport == "SOCKET":
        return None
    if protocol_of(resource) == "HiSLIP":
        return "TCPIP0::%s::inst0::INSTR" % host
    return "TCPIP0::%s::hislip0::INSTR" % host


def tcpip_resource(host, socket=False, hislip=False):
    """VISA resource for a manually entered IP/hostname.

    The GUI manual-IP field (spec note, run-report §33) feeds the
    typed host through here and passes the result as an
    extra_resources candidate. socket=True selects the raw
    Tektronix port-4000 SOCKET form; hislip=True selects the
    HiSLIP 1.0 form (hislip0); default is the VXI-11/LXI INSTR
    form S1 uses ("TCPIP::192.0.2.10::INSTR" family).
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
    if socket and hislip:
        raise ValueError("socket and hislip are mutually exclusive")
    if socket:
        return "TCPIP0::%s::4000::SOCKET" % host
    if hislip:
        return "TCPIP0::%s::hislip0::INSTR" % host
    return "TCPIP0::%s::inst0::INSTR" % host


def host_candidates(host):
    """Manual-IP connect/discovery candidates, HiSLIP first
    (Maintainer 2026-12-23): [hislip0, inst0] for one host."""
    return [tcpip_resource(host, hislip=True),
            tcpip_resource(host)]


def hislip_expected_for(resource=None, rows=None,
                        manual_host=None, model=None):
    """True/False when the target model is KNOWN (explicit
    model, the picked row's model, or a row for the manual
    host), None when unknown. Single source: capability
    MODEL_TABLE hislip (v2.30.14 covers MSO22/24, 44B/46B,
    54B/56B/58B only; non-B 4/5 and MDO32/34 have no HiSLIP).
    Rows may carry hislip_expected directly (discovery
    entries / GUI rows)."""
    if model is None:
        for row in rows or []:
            if resource and row.get("resource") == resource:
                model = row.get("model")
                if row.get("hislip_expected") is not None:
                    return bool(row["hislip_expected"])
                break
    if model is None and manual_host:
        host = manual_host.strip()
        for row in rows or []:
            parts = _tcpip_parts(row.get("resource") or "")
            if parts and parts[0] == host and row.get("model"):
                model = row["model"]
                if row.get("hislip_expected") is not None:
                    return bool(row["hislip_expected"])
                break
    entry = MODEL_TABLE.get(model) if model else None
    return entry["hislip"] if entry else None


def connect_candidates(resource=None, rows=None, manual_host=None,
                       force_explicit=False, model=None,
                       hislip_enabled=True):
    """Ordered connect candidates + explicit-choice flag.

    Design (Maintainer 2026-12-23, HiSLIP batch):
      * Manual IP (no picked row): a LAN target, not a specific
        interface -- try HiSLIP first, fall back to VXI-11.
      * Picked "LAN" (VXI-11) row: also a LAN target -- try the
        HiSLIP twin first, then the picked VXI-11 resource,
        then the same-serial USB row when discovery found one.
        Every fallback is reported by the caller (status line /
        log / live_meta), never silent.
      * Picked "LAN-HiSLIP" or "USB" (or any other) row: the
        user chose a specific interface -- respect it exactly,
        no path switching (explicit=True, one candidate). If it
        fails, the error tells the user to pick another row.
      * force_explicit=True (CLI --resource, Verifier M1): the
        resource string itself is the explicit interface
        choice, VXI-11 (inst0) included -- respect it exactly,
        no HiSLIP-first, no fallback. The GUI never sets this:
        a picked LAN row keeps the HiSLIP-first LAN-target
        behaviour above.
      * Known model without HiSLIP (v33, Verifier L2 / MDO34
        acceptance): a LAN target goes straight to VXI-11
        (+ same-serial USB fallback) -- no HiSLIP probe first,
        so no HiSLIP failure/hint text either. Model unknown
        keeps the HiSLIP-first probing; HiSLIP-capable models
        keep the explicit fallback + hint unchanged.
    rows: discovery entries or GUI rows (resource/serial/
    interface/model keys) for the same-serial USB fallback
    and known-model lookup. Returns (candidates, explicit).
    """
    # v37.6 switch (Maintainer 2026-12-30): HiSLIP 2.0 (LAN)
    # defaults OFF -- LAN stays VXI-11, HiSLIP not probed.
    # Backend default True preserves the historical contract;
    # GUI/CLI pass the user's setting explicitly.
    known_no_hislip = (not hislip_enabled) or \
        hislip_expected_for(
            resource=resource, rows=rows,
            manual_host=manual_host, model=model) is False
    if not resource and manual_host and manual_host.strip():
        host = manual_host.strip()
        if known_no_hislip:
            return [tcpip_resource(host)], False
        return host_candidates(host), False
    if not resource:
        return [], True
    if force_explicit or protocol_of(resource) != "VXI-11":
        return [resource], True
    candidates = ([resource] if known_no_hislip
                  else [lan_twin_resource(resource), resource])
    serial = None
    for row in rows or []:
        if row.get("resource") == resource:
            serial = row.get("serial")
            break
    if serial:
        for row in rows or []:
            if (row.get("serial") == serial
                    and row.get("interface") == "USB"
                    and row.get("resource") not in candidates):
                candidates.append(row["resource"])
                break
    return candidates, False


def _blank_entry(resource, source="enumerated"):
    interface, transport = interface_of(resource)
    return {"model": None, "serial": None, "vendor": None,
            "firmware": None, "resource": resource,
            "interface": interface, "transport": transport,
            "protocol": protocol_of(resource),
            "reachable": False, "idn": None, "error": None,
            "same_serial_count": 0, "primary": False,
            "source": source,
            # v32: filled from capability table after *IDN?;
            # None = model unknown. hislip_expected False for
            # MDO3 / non-B 4/5 (no v2.30.14 HiSLIP claim).
            "hislip_expected": None,
            "verification_status": None}


def probe_resource(rm, resource, timeout_s=DEFAULT_TIMEOUT_S,
                   source="enumerated"):
    """Probe one resource on an existing ResourceManager.

    Sends only "*IDN?"; the session is always closed. Never
    raises — every failure lands in entry["error"].
    """
    entry = _blank_entry(resource, source)
    if entry["protocol"] == "HiSLIP" and rm is None:
        # v37.6: judge reachability with the HiSLIP 2.0
        # plaintext client, not the VISA library (1.0 clients
        # are rejected by firmware 2.30.14).
        from hislip_client import (parse_hislip_resource,
                                   probe_hislip)
        parsed = parse_hislip_resource(resource)
        try:
            idn = probe_hislip(parsed[0], parsed[1],
                               timeout_s=timeout_s)
        except Exception as e:  # noqa: BLE001
            entry["error"] = "%s: %s" % (type(e).__name__, e)
            return entry
        entry["idn"] = idn
        entry["reachable"] = True
        try:
            ident = parse_idn(idn)
        except ValueError as e:
            entry["error"] = str(e)
            return entry
        entry.update(model=ident["model"],
                     serial=ident["serial"],
                     vendor=ident["vendor"],
                     firmware=ident["firmware"])
        _cap = MODEL_TABLE.get(ident["model"])
        entry["hislip_expected"] = (
            _cap["hislip"] if _cap else None)
        entry["verification_status"] = verification_status(
            ident["model"])
        return entry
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
    _cap = MODEL_TABLE.get(ident["model"])
    entry["hislip_expected"] = (_cap["hislip"] if _cap else None)
    entry["verification_status"] = verification_status(
        ident["model"])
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
    # duplicate spelling ("USB::") Maintainer' PC enumerates.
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


_DISCOVERY_CACHE = {}
CACHE_TTL_S = 120.0  # v37.17: repeat search within TTL hits


def clear_discovery_cache():
    """Manual re-search invalidates the discovery cache."""
    _DISCOVERY_CACHE.clear()


def discover_instruments(backend=None, timeout_s=DEFAULT_TIMEOUT_S,
                         max_workers=DEFAULT_MAX_WORKERS,
                         rm_factory=None, resources=None,
                         extra_resources=None, isolate=None,
                         expand_lan_protocols=False,
                         _child_cmd=None, hislip_enabled=True,
                         use_cache=False):
    """List instruments MAX-style: one entry per VISA resource.

    extra_resources: candidate resource strings probed in
    addition to enumeration (manual IP via tcpip_resource(), or
    the remembered last-connected resource). Exact duplicates of
    enumerated resources are probed once, as enumerated.
    expand_lan_protocols (Maintainer 2026-12-23, HiSLIP batch; the
    GUI and test_discovery.py enable it): every LAN INSTR
    candidate also probes its other-protocol twin
    (lan_twin_resource), so HiSLIP (hislip0) and VXI-11 (inst0)
    are listed side by side even when enumeration/NI MAX only
    configured one spelling. Twins are source="derived",
    inserted right after their origin; a twin already in the
    plan is not probed twice. USB/SOCKET are never expanded.
    The model is unknown before probing, so a LAN twin is
    probed even for MDO3/non-B models (no HiSLIP claim --
    entry["hislip_expected"] says so after *IDN?); an
    unreachable derived HiSLIP entry never reaches the GUI
    list, and connect fallback stays explicit. Default False keeps the historical backend
    contract for existing callers/tests.
    isolate: child-process probing (see module docstring);
    defaults to True with a real backend, False with an injected
    rm_factory (offline tests). rm_factory / resources /
    _child_cmd are injectable for offline tests; on the
    deployment PC they default to real PyVISA (backend None =
    system default, never passed through as an argument —
    live_session.open_resource_manager). Entries keep
    enumeration order, extras last.
    """
    # v37.6 discovery cache (Echo design): repeated discovery
    # in one session reuses the last sweep (<1 s); manual
    # re-search passes use_cache=False / clears the cache, so
    # a changed bench is never masked by a stale list. The
    # interface label still comes from the cached probe of
    # that sweep; connect re-verifies with *IDN? anyway.
    import copy as _copy
    cache_key = (backend, timeout_s,
                 tuple(resources) if resources is not None
                 else None,
                 tuple(extra_resources or ()),
                 bool(expand_lan_protocols),
                 bool(hislip_enabled))
    if use_cache:
        hit = _DISCOVERY_CACHE.get(cache_key)
        if hit is not None and \
                time.monotonic() - hit[0] < CACHE_TTL_S:
            return _copy.deepcopy(hit[1])
    _injected_rm = rm_factory is not None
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
    if not hislip_enabled:
        # Switch off: do not probe HiSLIP at all (Maintainer
        # 2026-12-30); enumerated hislip rows are dropped.
        resources = [r for r in resources
                     if protocol_of(r) != "HiSLIP"]
        extra_resources = [r for r in (extra_resources or [])
                           if protocol_of(r) != "HiSLIP"]
        expand_lan_protocols = False
    plan = [(r, "enumerated") for r in resources]
    seen = {r.upper() for r in resources}
    for r in extra_resources or []:
        if r and r.upper() not in seen:
            seen.add(r.upper())
            plan.append((r, "extra"))
    if expand_lan_protocols:
        expanded = []
        for res, source in plan:
            expanded.append((res, source))
            twin = lan_twin_resource(res)
            if twin and twin.upper() not in seen:
                seen.add(twin.upper())
                expanded.append((twin, "derived"))
        plan = expanded
    entries = [None] * len(plan)
    if plan:
        budget_s = timeout_s * TOTAL_BUDGET_FACTOR
        deadline = time.monotonic() + budget_s
        pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=max(1, min(max_workers, len(plan))))
        try:
            futures = {}
            for i, (res, source) in enumerate(plan):
                if protocol_of(res) == "HiSLIP" and \
                        not _injected_rm:
                    fut = pool.submit(
                        probe_resource, None, res, timeout_s,
                        source)
                elif isolate:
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
    entries = _annotate(entries)
    # Always populate (v37.17: a forced sweep previously left
    # the cache empty, so every repeat search re-probed).
    _DISCOVERY_CACHE[cache_key] = (
        time.monotonic(), _copy.deepcopy(entries))
    return entries


def probe_manual_host(host, backend=None, timeout_s=DEFAULT_TIMEOUT_S,
                      rm_factory=None, isolate=None, model=None,
                      hislip_enabled=True):
    """Probe a manually entered IP/host on BOTH LAN paths
    (v30, Maintainer 2026-12-23: typing an IP must add the scope to
    the connectable list). HiSLIP (hislip0) and VXI-11 (inst0)
    are both tried; returns the two annotated entries (either
    may be unreachable — classification/presentation is the
    caller's, gui_model.classify_manual_host). Raises
    ValueError for a malformed host (tcpip_resource contract).
    Probing sends only *IDN?, same as discovery. When the
    host's model is already known to have no HiSLIP (v33:
    non-B 4/5, MDO32/34), only VXI-11 is probed; unknown
    model keeps both-path probing."""
    host = (host or "").strip()
    if (not hislip_enabled
            or hislip_expected_for(
                manual_host=host, model=model) is False):
        candidates = [tcpip_resource(host)]
    else:
        candidates = host_candidates(host)
    return discover_instruments(
        backend=backend, timeout_s=timeout_s,
        rm_factory=rm_factory, resources=[],
        extra_resources=candidates, isolate=isolate,
        hislip_enabled=hislip_enabled)


def merge_discovery_entries(existing, new):
    """Merge probe entries into a discovery list (v30 manual
    IP): same resource string (case-insensitive) is replaced
    by the newer probe, new resources append in probe order,
    then primary/dedup annotation re-runs over the whole list
    — so same serial + same interface still collapses to one
    GUI row while USB / LAN / LAN-HiSLIP rows all stay.
    Inputs are not mutated."""
    merged = [dict(e) for e in existing or []]
    pos = {e["resource"].upper(): i for i, e in enumerate(merged)}
    for entry in new or []:
        key = entry["resource"].upper()
        if key in pos:
            merged[pos[key]] = dict(entry)
        else:
            pos[key] = len(merged)
            merged.append(dict(entry))
    return _annotate(merged)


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
        if e.get("protocol") in ("HiSLIP", "VXI-11"):
            notes.append(e["protocol"])
        if e.get("source") == "extra":
            notes.append("extra candidate")
        elif e.get("source") == "derived":
            notes.append("derived twin candidate")
        if not e["reachable"]:
            notes.append("no response: %s" % e["error"])
        elif e["error"]:
            notes.append(e["error"])
        lines.append('%-16s "%s"  (%s)'
                     % (name, e["resource"], ", ".join(notes)))
    return lines


if __name__ == "__main__":
    sys.exit(_child_main(sys.argv[1:]))
