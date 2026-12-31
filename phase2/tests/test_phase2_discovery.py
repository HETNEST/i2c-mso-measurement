#!/usr/bin/env python3
"""Phase 2 instrument-discovery tests (Developer, 2026-12-11).

Maintainer' direction (2026-12-11 17:33): instrument connection shows
the MODEL like NI MAX, so the user cannot connect to the wrong
instrument. discovery.py enumerates VISA resources and probes
each with a short-timeout *IDN? (and nothing else — probing must
not change instrument state).

The fake ResourceManager models Maintainer' actual MAX screenshot:
one MSO46B (S/N C000000) on USB + LAN INSTR + LAN SOCKET +
link-local, plus three offline TekscopeSW entries.

Run:  python3 -m unittest discover -s tests -v   (from phase2/)
"""
import os
import sys
import time
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import discovery  # noqa: E402

IDN = "TEKTRONIX,MSO46B,C000000,CF:91.1CT FV:2.28.19-release.113"
USB = "USB0::0x0699::0x0527::C000000::INSTR"
LAN_SOCKET = "TCPIP0::192.0.2.10::4000::SOCKET"
LAN_INSTR = "TCPIP0::192.0.2.10::inst0::INSTR"
LAN_LINKLOCAL = "TCPIP0::169.254.32.94::inst0::INSTR"
OFFLINE = ["TCPIP0::127.0.0.1::inst0::INSTR",
           "TCPIP0::169.254.240.109::inst0::INSTR"]


class FakeInst:
    """One fake VISA session. behaviour: IDN string to answer,
    an Exception to raise on query, or ("sleep", seconds)."""

    def __init__(self, behaviour, record):
        self.behaviour = behaviour
        self.record = record
        self.timeout = None
        self.read_termination = None
        self.write_termination = None
        self.closed = False

    def query(self, cmd):
        self.record.append(cmd)
        if isinstance(self.behaviour, Exception):
            raise self.behaviour
        if isinstance(self.behaviour, tuple):
            time.sleep(self.behaviour[1])
            return IDN
        return self.behaviour

    def close(self):
        self.closed = True


class FakeRM:
    """Fake ResourceManager: behaviours maps resource ->
    FakeInst behaviour, or an Exception raised by open_resource."""

    def __init__(self, behaviours, record, opened):
        self.behaviours = behaviours
        self.record = record
        self.opened = opened
        self.closed = False

    def list_resources(self):
        return tuple(self.behaviours)

    def open_resource(self, resource, open_timeout=None):
        behaviour = self.behaviours[resource]
        if isinstance(behaviour, Exception) and \
                getattr(behaviour, "_on_open", False):
            raise behaviour
        inst = FakeInst(behaviour, self.record)
        inst.open_timeout = open_timeout
        self.opened.append((resource, inst))
        return inst

    def close(self):
        self.closed = True


def make_factory(behaviours):
    record, opened, rms = [], [], []

    def factory():
        rm = FakeRM(behaviours, record, opened)
        rms.append(rm)
        return rm

    return factory, record, opened, rms


def open_error(msg):
    e = RuntimeError(msg)
    e._on_open = True
    return e


class TestInterfaceOf(unittest.TestCase):
    def test_usb_lan_socket(self):
        self.assertEqual(discovery.interface_of(USB),
                         ("USB", "INSTR"))
        self.assertEqual(discovery.interface_of(LAN_INSTR),
                         ("LAN", "INSTR"))
        self.assertEqual(discovery.interface_of(LAN_SOCKET),
                         ("LAN", "SOCKET"))
        self.assertEqual(
            discovery.interface_of("GPIB0::5::INSTR"),
            ("GPIB", "INSTR"))
        self.assertEqual(discovery.interface_of("ASRL1::INSTR"),
                         ("ASRL", "INSTR"))
        self.assertEqual(discovery.interface_of("PXI0::CHASSIS1"),
                         ("other", None))


class TestDiscovery(unittest.TestCase):
    def test_max_screenshot_scenario(self):
        behaviours = {USB: IDN, LAN_SOCKET: IDN, LAN_INSTR: IDN,
                      LAN_LINKLOCAL: IDN,
                      OFFLINE[0]: TimeoutError("no response"),
                      OFFLINE[1]: open_error("could not connect")}
        factory, record, opened, rms = make_factory(behaviours)
        entries = discovery.discover_instruments(
            rm_factory=factory, timeout_s=1.5)
        # Order preserved, one entry per resource, no merging.
        self.assertEqual([e["resource"] for e in entries],
                         list(behaviours))
        live = entries[:4]
        for e in live:
            self.assertTrue(e["reachable"], e)
            self.assertEqual(e["model"], "MSO46B")
            self.assertEqual(e["serial"], "C000000")
            self.assertEqual(e["idn"], IDN)
            self.assertEqual(e["same_serial_count"], 4)
            self.assertIsNone(e["error"])
        self.assertEqual([e["interface"] for e in live],
                         ["USB", "LAN", "LAN", "LAN"])
        self.assertEqual(live[1]["transport"], "SOCKET")
        for e in entries[4:]:
            self.assertFalse(e["reachable"], e)
            self.assertIsNone(e["model"])
            self.assertEqual(e["same_serial_count"], 0)
            self.assertTrue(e["error"])
        # Probing sent ONLY *IDN? and closed every session.
        self.assertTrue(record)
        self.assertEqual(set(record), {"*IDN?"})
        self.assertTrue(all(inst.closed for _r, inst in opened))
        self.assertTrue(all(rm.closed for rm in rms))
        # Timeouts applied: open + session, 1.5 s -> 1500 ms.
        for _r, inst in opened:
            self.assertEqual(inst.timeout, 1500)
            self.assertEqual(inst.open_timeout, 1500)
        # Socket session got newline terminations, INSTR did not.
        by_res = dict(opened)
        self.assertEqual(by_res[LAN_SOCKET].read_termination, "\n")
        self.assertIsNone(by_res[USB].read_termination)

    def test_malformed_idn_reachable_but_no_model_guess(self):
        factory, _r, _o, _rms = make_factory(
            {LAN_INSTR: "HELLO WORLD"})
        (e,) = discovery.discover_instruments(rm_factory=factory)
        self.assertTrue(e["reachable"])
        self.assertIsNone(e["model"])
        self.assertIsNone(e["serial"])
        self.assertEqual(e["idn"], "HELLO WORLD")
        self.assertIn("unparseable", e["error"])

    def test_distinct_serials_not_grouped(self):
        other = "TEKTRONIX,MSO24,C999999,CF:91.1CT FV:1.0"
        factory, _r, _o, _rms = make_factory(
            {USB: IDN, LAN_INSTR: other})
        entries = discovery.discover_instruments(
            rm_factory=factory)
        self.assertEqual([e["same_serial_count"] for e in entries],
                         [1, 1])
        self.assertEqual(entries[1]["model"], "MSO24")

    def test_slow_resource_capped_by_sweep_budget(self):
        # A probe that hangs 2 s with timeout_s=0.2 must be cut
        # off by the sweep budget (3x), not block the listing.
        behaviours = {USB: IDN, LAN_INSTR: ("sleep", 2.0)}
        factory, _r, _o, _rms = make_factory(behaviours)
        t0 = time.monotonic()
        entries = discovery.discover_instruments(
            rm_factory=factory, timeout_s=0.2)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 1.5)
        self.assertTrue(entries[0]["reachable"])
        self.assertFalse(entries[1]["reachable"])
        self.assertIn("sweep budget", entries[1]["error"])

    def test_explicit_resources_skip_enumeration(self):
        factory, _r, _o, _rms = make_factory({USB: IDN})
        entries = discovery.discover_instruments(
            rm_factory=factory, resources=[USB])
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["reachable"])

    def test_no_resources(self):
        factory, _r, _o, _rms = make_factory({})
        self.assertEqual(
            discovery.discover_instruments(rm_factory=factory), [])

    def test_format_discovery_max_style(self):
        behaviours = {USB: IDN, LAN_SOCKET: IDN,
                      OFFLINE[0]: TimeoutError("timed out")}
        factory, _r, _o, _rms = make_factory(behaviours)
        lines = discovery.format_discovery(
            discovery.discover_instruments(rm_factory=factory))
        self.assertIn("MSO46B", lines[0])
        self.assertIn(USB, lines[0])
        self.assertIn("S/N C000000", lines[0])
        self.assertIn("same instrument x2", lines[0])
        self.assertIn("LAN SOCKET", lines[1])
        self.assertIn("(offline)", lines[2])
        self.assertIn("no response", lines[2])


USB_BARE = "USB::0x0699::0x0527::C000000::INSTR"
LAN_REMEMBERED = "TCPIP::192.0.2.10::INSTR"


class TestPrimaryDedup(unittest.TestCase):
    """v17 live run (Maintainer 2026-12-14, run-report §33): same
    MSO46B enumerated as USB0:: and USB::; GUI shows it once."""

    def test_v17_live_scenario(self):
        behaviours = {
            USB: IDN,
            "TCPIP0::127.0.0.1::inst0::INSTR":
                open_error("VI_ERROR_INV_PROT"),
            "TCPIP0::169.254.240.109::inst0::INSTR":
                open_error("access violation reading "
                           "0x00007FFE3EDEE32B"),
            "TCPIP0::169.254.32.94::inst0::INSTR":
                open_error("VI_ERROR_RSRC_NFOUND"),
            "TCPIP0::PC-TPE-57MFKC4::inst0::INSTR":
                open_error("VI_ERROR_INV_PROT"),
            USB_BARE: IDN,
        }
        factory, _r, _o, _rms = make_factory(behaviours)
        entries = discovery.discover_instruments(
            rm_factory=factory, timeout_s=1.5)
        # Backend keeps every resource for debugging...
        self.assertEqual(len(entries), 6)
        by_res = {e["resource"]: e for e in entries}
        self.assertTrue(by_res[USB]["primary"])
        self.assertFalse(by_res[USB_BARE]["primary"])
        self.assertEqual(by_res[USB]["same_serial_count"], 2)
        self.assertEqual(by_res[USB_BARE]["same_serial_count"], 2)
        # ...the GUI list is one row: the USB0:: spelling.
        gui = discovery.gui_instruments(entries)
        self.assertEqual([e["resource"] for e in gui], [USB])
        self.assertEqual(gui[0]["model"], "MSO46B")
        lines = discovery.format_discovery(entries)
        self.assertIn("primary", lines[0])
        self.assertIn("duplicate", lines[-1])

    def test_primary_preference_within_interface(self):
        # LAN INSTR beats LAN SOCKET (same serial+interface);
        # USB is a different interface = its own GUI row (§33).
        behaviours = {LAN_SOCKET: IDN, LAN_INSTR: IDN, USB_BARE: IDN}
        factory, _r, _o, _rms = make_factory(behaviours)
        entries = discovery.discover_instruments(
            rm_factory=factory)
        gui = discovery.gui_instruments(entries)
        self.assertEqual([e["resource"] for e in gui],
                         [LAN_INSTR, USB_BARE])
        self.assertEqual([e["interface"] for e in gui],
                         ["LAN", "USB"])

    def test_research_x3_scenario(self):
        # Maintainer re-searched in NI MAX and re-ran (2026-12-14):
        # resources 3, reachable 3, same instrument x3, 1.05 s.
        # GUI rows: USB (USB0:: spelling) + LAN, interface shown.
        behaviours = {USB: IDN, LAN_INSTR: IDN, USB_BARE: IDN}
        factory, _r, _o, _rms = make_factory(behaviours)
        entries = discovery.discover_instruments(
            rm_factory=factory)
        self.assertTrue(all(e["same_serial_count"] == 3
                            for e in entries))
        gui = discovery.gui_instruments(entries)
        self.assertEqual([e["resource"] for e in gui],
                         [USB, LAN_INSTR])
        self.assertEqual([e["interface"] for e in gui],
                         ["USB", "LAN"])
        self.assertTrue(all(e["model"] == "MSO46B" for e in gui))

    def test_serial_less_reachable_is_own_gui_row(self):
        factory, _r, _o, _rms = make_factory(
            {LAN_INSTR: "HELLO WORLD", USB: IDN})
        entries = discovery.discover_instruments(
            rm_factory=factory)
        self.assertEqual(
            len(discovery.gui_instruments(entries)), 2)


class TestExtraCandidates(unittest.TestCase):
    """Enumeration misses unconfigured LAN addresses (§33):
    manual/remembered extras are probed and join the GUI list
    only when reachable."""

    def test_remembered_lan_not_enumerated_joins_gui(self):
        # Enumeration: USB only. Extra: the remembered S1 LAN
        # resource. Different interface = its own GUI row (§33).
        behaviours = {USB: IDN, LAN_REMEMBERED: IDN}
        factory, _r, _o, _rms = make_factory(behaviours)
        entries = discovery.discover_instruments(
            rm_factory=factory, resources=[USB],
            extra_resources=[LAN_REMEMBERED])
        self.assertEqual([e["source"] for e in entries],
                         ["enumerated", "extra"])
        self.assertTrue(entries[1]["reachable"])
        self.assertTrue(entries[1]["primary"])
        self.assertEqual(
            [e["resource"] for e in discovery.gui_instruments(entries)],
            [USB, LAN_REMEMBERED])

    def test_manual_ip_only_instrument_joins_gui(self):
        # Nothing enumerated (LAN-only bench): the manual-IP
        # candidate is the only way in, and it becomes primary.
        manual = discovery.tcpip_resource("192.0.2.10")
        factory, _r, _o, _rms = make_factory({manual: IDN})
        entries = discovery.discover_instruments(
            rm_factory=factory, resources=[],
            extra_resources=[manual])
        gui = discovery.gui_instruments(entries)
        self.assertEqual([e["resource"] for e in gui], [manual])
        self.assertEqual(gui[0]["source"], "extra")

    def test_unreachable_extra_not_in_gui(self):
        manual = discovery.tcpip_resource("192.0.2.250")
        factory, _r, _o, _rms = make_factory(
            {USB: IDN, manual: TimeoutError("no response")})
        entries = discovery.discover_instruments(
            rm_factory=factory, resources=[USB],
            extra_resources=[manual])
        self.assertFalse(entries[1]["reachable"])
        self.assertEqual(
            [e["resource"] for e in discovery.gui_instruments(entries)],
            [USB])

    def test_extra_duplicating_enumerated_probed_once(self):
        factory, record, opened, _rms = make_factory({USB: IDN})
        entries = discovery.discover_instruments(
            rm_factory=factory, resources=[USB],
            extra_resources=[USB, USB.lower()])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["source"], "enumerated")
        self.assertEqual(len(opened), 1)

    def test_tcpip_resource_forms(self):
        self.assertEqual(
            discovery.tcpip_resource("192.0.2.10"),
            "TCPIP0::192.0.2.10::inst0::INSTR")
        self.assertEqual(
            discovery.tcpip_resource(" scope.local ", socket=True),
            "TCPIP0::scope.local::4000::SOCKET")
        with self.assertRaises(ValueError):
            discovery.tcpip_resource("")
        with self.assertRaises(ValueError):
            discovery.tcpip_resource("TCPIP::10.0.0.1::INSTR")


# Stub discovery child for isolation tests: behaviour keyed by
# resource substring — "crash" aborts natively, "exit3" exits
# nonzero, "sleep" hangs, anything else answers a good entry.
_STUB_CHILD = r"""
import json, os, sys, time
args = sys.argv[1:]
if "--list" in args:
    print(json.dumps({"resources": [
        "USB0::0x0699::0x0527::C000000::INSTR",
        "TCPIP0::169.254.240.109::inst0::INSTR"]}))
    sys.exit(0)
res = args[args.index("--probe-one") + 1]
if "crash" in res:
    sys.stderr.write("simulated native fault\n")
    os.abort()
if "exit3" in res:
    sys.stderr.write("boom\n")
    sys.exit(3)
if "sleep" in res:
    time.sleep(30)
print(json.dumps({
    "model": "MSO46B", "serial": "C000000", "vendor": "TEKTRONIX",
    "firmware": "2.28.19", "resource": res, "interface": "USB",
    "transport": "INSTR", "reachable": True,
    "idn": "TEKTRONIX,MSO46B,C000000,CF:91.1CT FV:2.28.19",
    "error": None, "same_serial_count": 0, "primary": False,
    "source": "enumerated"}))
"""


class TestIsolation(unittest.TestCase):
    """Native-crash isolation (§33): a child that aborts/exits/
    hangs yields one unreachable entry; the rest survive."""

    def setUp(self):
        import tempfile
        fd, self.stub = tempfile.mkstemp(suffix=".py")
        with os.fdopen(fd, "w") as f:
            f.write(_STUB_CHILD)
        self.child_cmd = [sys.executable, self.stub]

    def tearDown(self):
        os.unlink(self.stub)

    def test_child_crash_isolated(self):
        resources = [USB,
                     "TCPIP0::crash::inst0::INSTR",
                     "TCPIP0::exit3::inst0::INSTR"]
        entries = discovery.discover_instruments(
            resources=resources, isolate=True,
            _child_cmd=self.child_cmd, timeout_s=1.5)
        self.assertTrue(entries[0]["reachable"])
        self.assertEqual(entries[0]["model"], "MSO46B")
        for e in entries[1:]:
            self.assertFalse(e["reachable"], e)
            self.assertIn("isolated", e["error"])
        self.assertEqual(
            [e["resource"] for e in discovery.gui_instruments(entries)],
            [USB])

    def test_child_hang_bounded_by_budget(self):
        t0 = time.monotonic()
        entries = discovery.discover_instruments(
            resources=[USB, "TCPIP0::sleep::inst0::INSTR"],
            isolate=True, _child_cmd=self.child_cmd,
            timeout_s=0.3)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 5.0)
        self.assertTrue(entries[0]["reachable"])
        self.assertFalse(entries[1]["reachable"])
        self.assertTrue(entries[1]["error"])

    def test_isolated_enumeration(self):
        entries = discovery.discover_instruments(
            isolate=True, _child_cmd=self.child_cmd,
            timeout_s=1.5)
        self.assertEqual([e["resource"] for e in entries],
                         [USB, "TCPIP0::169.254.240.109::inst0::INSTR"])
        self.assertTrue(all(e["reachable"] for e in entries))


if __name__ == "__main__":
    unittest.main()

# --- Public-copy fixture guard (appended for GitHub snapshot) ---
# Large golden waveforms (i2c_ALL.csv/Tek000_ALL.csv) are not in the
# public copy; tests needing them skip instead of erroring.
def _public_fixture_guard():
    import unittest as _ut
    def wrap(fn):
        def inner(*a, **k):
            try:
                return fn(*a, **k)
            except FileNotFoundError as e:
                if any(s in str(e) for s in ("example_waveforms",
                        "event_table", "phase1/output", "output/real",
                        "output/tek")):
                    raise _ut.SkipTest("golden fixture not in public copy")
                raise
        return inner
    for _obj in list(globals().values()):
        if isinstance(_obj, type) and issubclass(_obj, _ut.TestCase):
            for _name in list(vars(_obj)):
                if _name.startswith("test_") or _name in ("setUp", "setUpClass"):
                    _fn = vars(_obj)[_name]
                    if isinstance(_fn, classmethod):
                        setattr(_obj, _name, classmethod(wrap(_fn.__func__)))
                    elif callable(_fn):
                        setattr(_obj, _name, wrap(_fn))
_public_fixture_guard()
