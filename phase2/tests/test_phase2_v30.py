#!/usr/bin/env python3
"""v30 tests (Developer, 2026-12-23): MSO24 acceptance fixes.

Bug 1 (blocking): MSO24 (USB, FW v2.30.14-release.140) answers
WFMOutpre? (HEADer 0, bare) with abbreviated VERBose-OFF enums
BIN/INT/LIN/VEC; the parser only recognised INTEGER/LINEAR as
the optional ASC_FMT/PT_ORDER markers, took INT as BYT_OR and
raised. Field order/count are the same 25 tokens as MSO46B
(2 Series MSO Programmer Manual 077177608 Appendix D +
ASC_Fmt p.2-712 / PT_ORder p.2-719 / VERBose p.2-706; live
reply verbatim below). Its 500000-point record cap also makes
dt degrade at every capture window (400 us -> 0.8 ns,
1 ms -> 2 ns, 2 ms -> 4 ns): the degradation must be recorded
in live_meta and visible in GUI + HTML from actual readbacks.

Bug 3: manual IP probe (HiSLIP + VXI-11) joins the list,
failures stated. Bug 2: a discovery poll finishing after 連線 auto-selected
rows[0], raising ValueError out of the Tkinter callback.
gui_model.apply_discovery_rows now decides; connected means
refresh-list-only.

Headless: no tkinter window, no instrument.
"""
import os
import sys
import unittest

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import i2c_phase1 as p1
import gui_model
import html_report
from acquisition import Stage1Flow
from capability import CapabilityProfile
from fake_session import FakeSession
from instrument import parse_wfmoutpre

I2C_ALL = os.path.join(_GOAL, "files", "example_waveforms",
                       "i2c_ALL.csv")

# Verbatim MSO24 live reply, 2026-12-23 acceptance (screenshot +
# VISA capture entry 264; YZERO -1.7700 in the screenshot run,
# -1.7600 in the capture run -- same format).
MSO24_BARE = (
    '2;16;BIN;RI;INT;LSB;"Ch1, DC coupling, 6.09375mV/div, '
    '40us/div, 500000 points, Sample mode";500000;Y;LIN;"s";'
    '800.0E-12;400.0E-12;250000;"V";243.7500E-6;0.0E+0;-1.7700;'
    'TIME;ANALOG;0.0E+0;0.0E+0;0.0E+0;1;VEC')
MSO24_IDN = ("TEKTRONIX,MSO24,C000001,CF:91.1CT "
             "FV:2.30.14-release.140")


class TestMso24Wfmoutpre(unittest.TestCase):
    def test_mso24_bare_live_reply_parses(self):
        pre = parse_wfmoutpre(MSO24_BARE)
        self.assertEqual(pre["BYT_NR"], 2)
        self.assertEqual(pre["BIT_NR"], 16)
        self.assertEqual(pre["ENCDG"], "BIN")
        self.assertEqual(pre["BN_FMT"], "RI")
        self.assertEqual(pre["ASC_FMT"], "INT")
        self.assertEqual(pre["BYT_OR"], "LSB")
        self.assertEqual(pre["NR_PT"], 500000)
        self.assertEqual(pre["PT_FMT"], "Y")
        self.assertEqual(pre["PT_ORDER"], "LIN")
        self.assertAlmostEqual(pre["XINCR"], 800e-12)
        self.assertAlmostEqual(pre["XZERO"], 400e-12)
        self.assertEqual(pre["PT_OFF"], 250000)
        self.assertAlmostEqual(pre["YMULT"], 243.75e-6)
        self.assertAlmostEqual(pre["YOFF"], 0.0)
        self.assertAlmostEqual(pre["YZERO"], -1.7700)
        self.assertEqual(pre["DOMAIN"], "TIME")
        self.assertEqual(pre["WFMTYPE"], "ANALOG")
        # XINCR is exactly 1 / 1.25 GS/s, the samplerate the
        # capture read back with the 500000-point cap.
        self.assertAlmostEqual(pre["XINCR"], 1.0 / 1.25e9)

    def test_misaligned_abbreviated_reply_still_raises(self):
        # The BYT_OR guard must keep failing loudly: an unknown
        # token where ASC_FMT sits shifts BYT_OR off LSB/MSB.
        reply = MSO24_BARE.replace(";INT;", ";XXXX;")
        with self.assertRaises(ValueError):
            parse_wfmoutpre(reply)

    def test_unknown_pt_order_named_not_float_error(self):
        # Verifier L4: an unknown PT_ORDER token used to shift XUNIT
        # into XINCR and die on float('s'). The guard names
        # PT_ORDER and the expected values; still raises.
        reply = MSO24_BARE.replace(";LIN;", ";XXXX;")
        with self.assertRaises(ValueError) as cm:
            parse_wfmoutpre(reply)
        self.assertIn("PT_ORDER", str(cm.exception))
        self.assertIn("XXXX", str(cm.exception))
        self.assertNotIn("could not convert", str(cm.exception))

    def test_fake_mso2_preamble_is_bare_abbreviated(self):
        t, ch = p1.load_tek_merged(I2C_ALL)
        sess = FakeSession(t, ch[1], ch[2], idn=MSO24_IDN,
                           mso2_preamble=True)
        reply = sess._preamble(1)
        self.assertNotIn("BYT_NR", reply)   # HEADer 0 = bare
        self.assertIn(";BIN;RI;INT;LSB;", reply)
        self.assertIn(";Y;LIN;", reply)
        self.assertTrue(reply.endswith(";1;VEC"))
        pre = parse_wfmoutpre(reply)
        self.assertEqual(pre["ASC_FMT"], "INT")
        self.assertEqual(pre["PT_ORDER"], "LIN")
        self.assertEqual(pre["NR_PT"], len(t))

    def test_fake_mso2_fetch_roundtrip(self):
        from waveform_fetch import fetch_both_channels
        t, ch = p1.load_tek_merged(I2C_ALL)
        sess = FakeSession(t, ch[1], ch[2], idn=MSO24_IDN,
                           mso2_preamble=True)
        t_out, ch_out, pre, warnings = fetch_both_channels(
            sess, len(t))
        np.testing.assert_allclose(t_out, t, rtol=0, atol=1e-12)
        for c in (1, 2):
            np.testing.assert_allclose(ch_out[c], ch[c],
                                       atol=10.0 / 65536 + 1e-9)
        self.assertEqual(pre[1]["ENCDG"], "BIN")
        self.assertEqual(warnings, [])

    def test_fake_default_preamble_stays_verbose(self):
        # Golden path unchanged: default fake is still the
        # MSO46B full-length form.
        t, ch = p1.load_tek_merged(I2C_ALL)
        reply = FakeSession(t, ch[1], ch[2])._preamble(1)
        self.assertIn(";BINARY;RI;INTEGER;LSB;", reply)
        self.assertIn(";Y;LINEAR;", reply)
        self.assertTrue(reply.endswith(";1;VECTOR"))


class TestMso24RecordCapDt(unittest.TestCase):
    """500000-point cap at every window: degraded + warning +
    live_meta actuals, measurement continues (never silent)."""

    # window_us -> (t scale for the capped dt, actual dt ns,
    #               target record length)
    CASES = {400: (0.25, 0.8, 625000),
             1000: (0.625, 2.0, 1562500),
             2000: (1.25, 4.0, 3125000)}

    def test_cap_degrades_at_all_windows(self):
        t0, ch = p1.load_tek_merged(I2C_ALL)  # dt 3.2 ns
        for window_us, (scale, dt_ns, target_rl) in \
                sorted(self.CASES.items()):
            with self.subTest(window_us=window_us):
                fake = FakeSession(
                    t0 * scale, ch[1], ch[2], idn=MSO24_IDN,
                    record_length_cap=500000, mso2_preamble=True)
                flow = Stage1Flow(fake, CapabilityProfile(),
                                  trigger="bus",
                                  window_us=window_us)
                try:
                    flow.run()
                finally:
                    flow.step13_disconnect()
                cw = flow.live_meta["capture_window"]
                self.assertTrue(cw["degraded"])
                self.assertEqual(cw["actual_record_length"],
                                 500000)
                self.assertEqual(cw["target_record_length"],
                                 target_rl)
                self.assertAlmostEqual(cw["actual_dt_ns"], dt_ns)
                self.assertIn("coarser", cw["warning"])
                # Top-level actuals (HTML/GUI capture text).
                self.assertEqual(
                    flow.live_meta["record_length"], 500000)
                self.assertAlmostEqual(
                    flow.live_meta["dt_ns"], dt_ns)
                # Step 4 log says degraded, not done.
                step4 = [s for s in flow.log.steps
                         if s["step"] == "4-horizontal"]
                self.assertTrue(step4)
                self.assertEqual(step4[-1]["status"], "degraded")
                # GUI + HTML wording from actual readbacks.
                text = gui_model.capture_window_warning_text(
                    flow.live_meta)
                self.assertIn("500000", text)
                self.assertIn("%.3g ns" % dt_ns, text)
                html_text = html_report._capture_text(
                    flow.live_meta, flow.live_meta["dt_ns"])
                self.assertIn("警告", html_text)
                self.assertIn("500,000", html_text)
                self.assertIn("%.3g ns" % dt_ns, html_text)

    def test_no_warning_when_not_degraded(self):
        self.assertIsNone(
            gui_model.capture_window_warning_text(None))
        self.assertIsNone(gui_model.capture_window_warning_text(
            {"capture_window": {"degraded": False}}))
        self.assertNotIn("警告", html_report._capture_text(
            {"record_length": 625000, "dt_ns": 0.64}, 0.64))


class TestDiscoveryWhileConnected(unittest.TestCase):
    ROWS = [{"label": "MSO24（USB）",
             "resource": "USB0::0x0699::0x0105::C000001::INSTR"},
            {"label": "MSO46B（LAN）",
             "resource": "TCPIP0::192.0.2.1::inst0::INSTR"}]

    def _connected(self):
        m = gui_model.ConnectionMachine()
        m.select(self.ROWS[0]["resource"])
        m.connect(self.ROWS[0]["resource"], "MSO24")
        return m

    def test_disconnected_selects_first(self):
        m = gui_model.ConnectionMachine()
        d = gui_model.apply_discovery_rows(m, self.ROWS)
        self.assertEqual(d["action"], "select_first")
        self.assertEqual(d["resource"], self.ROWS[0]["resource"])
        self.assertEqual(d["index"], 0)
        d = gui_model.apply_discovery_rows(m, [])
        self.assertEqual(d["action"], "none")
        self.assertIsNone(d["resource"])

    def test_connected_keeps_connection(self):
        # The v29 crash: poll finishes after 連線. Decision must
        # be keep_connected and applying it must not call
        # select() (which raises while connected).
        m = self._connected()
        d = gui_model.apply_discovery_rows(m, self.ROWS)
        self.assertEqual(d["action"], "keep_connected")
        self.assertEqual(d["resource"], self.ROWS[0]["resource"])
        self.assertEqual(d["index"], 0)
        self.assertEqual(m.state, "connected")
        self.assertEqual(m.resource, self.ROWS[0]["resource"])
        self.assertEqual(m.target, self.ROWS[0]["resource"])

    def test_connected_empty_or_missing_rows_keep(self):
        m = self._connected()
        d = gui_model.apply_discovery_rows(m, [])
        self.assertEqual(d["action"], "keep_connected")
        self.assertEqual(d["resource"], self.ROWS[0]["resource"])
        self.assertIsNone(d["index"])
        d = gui_model.apply_discovery_rows(m, self.ROWS[1:])
        self.assertEqual(d["action"], "keep_connected")
        self.assertIsNone(d["index"])  # not listed: no pointing
        # at another instrument
        self.assertEqual(m.resource, self.ROWS[0]["resource"])

    def test_measuring_keeps_connection(self):
        m = self._connected()
        m.begin_measure("live")
        d = gui_model.apply_discovery_rows(m, self.ROWS)
        self.assertEqual(d["action"], "keep_connected")
        self.assertEqual(m.state, "measuring")

    def test_gui_done_uses_decision_before_select(self):
        # gui_app wiring guard (headless): refresh_instruments'
        # done() must consult apply_discovery_rows and return on
        # keep_connected before any select() call.
        with open(os.path.join(_PHASE2, "gui_app.py"),
                  encoding="utf-8") as f:
            src = f.read()
        seg = src[src.index("def refresh_instruments"):]
        seg = seg[:seg.index("def on_instrument_pick")]
        self.assertIn("apply_discovery_rows", seg)
        self.assertLess(seg.index("keep_connected"),
                        seg.index(".select("))



class TestManualIpProbe(unittest.TestCase):
    """Bug 3 (Maintainer 2026-12-23): typing a manual IP must probe
    HiSLIP + VXI-11 and add the scope to the connectable list;
    failures are stated, never silent; a probe finishing while
    connected never switches instruments."""

    HOST = "192.0.2.24"
    HISLIP = "TCPIP0::192.0.2.24::hislip0::INSTR"
    VXI11 = "TCPIP0::192.0.2.24::inst0::INSTR"

    def _probe(self, behaviours):
        import discovery
        from fake_session import FakeResourceManager
        return discovery.probe_manual_host(
            self.HOST,
            rm_factory=lambda: FakeResourceManager(behaviours))

    def _rows(self, entries):
        return gui_model.instrument_rows(entries)

    def test_hislip_only_joins_list(self):
        entries = self._probe({self.HISLIP: MSO24_IDN})
        rows = self._rows(entries)
        self.assertEqual([r["resource"] for r in rows],
                         [self.HISLIP])
        self.assertEqual(rows[0]["interface"], "LAN-HiSLIP")
        self.assertEqual(rows[0]["model"], "MSO24")
        self.assertEqual(rows[0]["serial"], "C000001")
        manual = gui_model.classify_manual_host(self.HOST,
                                                entries)
        self.assertEqual(manual["status"], "ok")
        self.assertEqual(manual["preferred_resource"],
                         self.HISLIP)
        self.assertIn("MSO24", manual["message"])
        self.assertIn("LAN-HiSLIP", manual["message"])
        self.assertIn("C000001", manual["message"])

    def test_vxi11_only_joins_list(self):
        entries = self._probe({self.VXI11: MSO24_IDN})
        rows = self._rows(entries)
        self.assertEqual([r["resource"] for r in rows],
                         [self.VXI11])
        self.assertEqual(rows[0]["interface"], "LAN")
        manual = gui_model.classify_manual_host(self.HOST,
                                                entries)
        self.assertEqual(manual["status"], "ok")
        self.assertEqual(manual["preferred_resource"],
                         self.VXI11)

    def test_both_paths_two_rows_hislip_preferred(self):
        entries = self._probe({self.HISLIP: MSO24_IDN,
                               self.VXI11: MSO24_IDN})
        rows = self._rows(entries)
        self.assertEqual([r["interface"] for r in rows],
                         ["LAN-HiSLIP", "LAN"])
        manual = gui_model.classify_manual_host(self.HOST,
                                                entries)
        self.assertEqual(manual["status"], "ok")
        self.assertEqual(manual["preferred_resource"],
                         self.HISLIP)
        self.assertIn("LAN-HiSLIP／LAN", manual["message"])

    def test_unreachable_stated(self):
        entries = self._probe({})
        self.assertEqual(self._rows(entries), [])
        manual = gui_model.classify_manual_host(self.HOST,
                                                entries)
        self.assertEqual(manual["status"], "unreachable")
        self.assertIn(self.HOST, manual["message"])
        self.assertIn("連不上", manual["message"])
        self.assertIsNone(manual["preferred_resource"])

    def test_non_tektronix_stated(self):
        entries = self._probe(
            {self.VXI11: "KEYSIGHT,DSOX1204G,CN12345678,1.0"})
        manual = gui_model.classify_manual_host(self.HOST,
                                                entries)
        self.assertEqual(manual["status"], "not_tektronix")
        self.assertIn("不是 Tektronix", manual["message"])
        self.assertIsNone(manual["preferred_resource"])

    def test_unsupported_model_stated(self):
        entries = self._probe(
            {self.HISLIP: "TEKTRONIX,DPO1,C012345,CF:91.1CT "
                          "FV:2.30.14"})
        manual = gui_model.classify_manual_host(self.HOST,
                                                entries)
        self.assertEqual(manual["status"], "unsupported")
        self.assertIn("DPO1", manual["message"])
        self.assertIn("尚未支援", manual["message"])
        self.assertIn("MSO44", manual["message"])
        self.assertIsNone(manual["preferred_resource"])

    def test_invalid_host_stated(self):
        import discovery
        manual = gui_model.classify_manual_host("bad host", [])
        self.assertEqual(manual["status"], "invalid")
        self.assertIn("格式不正確", manual["message"])
        with self.assertRaises(ValueError):
            discovery.probe_manual_host("bad host")

    def test_merge_dedup_keeps_three_interfaces(self):
        import discovery
        usb = {"model": "MSO24", "serial": "C000001",
               "vendor": "TEKTRONIX", "firmware": "",
               "resource": "USB0::0x0699::0x0105::C000001::INSTR",
               "interface": "USB", "transport": "INSTR",
               "protocol": "USB", "reachable": True,
               "idn": MSO24_IDN, "error": None,
               "same_serial_count": 1, "primary": True,
               "source": "enumerated"}
        manual = self._probe({self.HISLIP: MSO24_IDN,
                              self.VXI11: MSO24_IDN})
        merged = discovery.merge_discovery_entries([usb], manual)
        rows = self._rows(merged)
        self.assertEqual([r["interface"] for r in rows],
                         ["USB", "LAN-HiSLIP", "LAN"])
        # Re-probing the same IP replaces, never duplicates.
        merged2 = discovery.merge_discovery_entries(merged,
                                                    manual)
        self.assertEqual(len(self._rows(merged2)), 3)
        self.assertEqual(len(merged2), 3)

    def test_connected_probe_never_switches(self):
        entries = self._probe({self.HISLIP: MSO24_IDN,
                               self.VXI11: MSO24_IDN})
        rows = self._rows(entries)
        manual = gui_model.classify_manual_host(self.HOST,
                                                entries)
        m = gui_model.ConnectionMachine()
        m.select(rows[1]["resource"])       # LAN row
        m.connect(rows[1]["resource"], "MSO24")
        d = gui_model.apply_discovery_rows(
            m, rows,
            preferred_resource=manual["preferred_resource"])
        self.assertEqual(d["action"], "keep_connected")
        self.assertEqual(d["resource"], rows[1]["resource"])
        self.assertEqual(d["index"], 1)
        self.assertEqual(m.resource, rows[1]["resource"])
        # Disconnected, the preferred manual row is selected.
        m2 = gui_model.ConnectionMachine()
        d2 = gui_model.apply_discovery_rows(
            m2, rows,
            preferred_resource=manual["preferred_resource"])
        self.assertEqual(d2["action"], "select_first")
        self.assertEqual(d2["resource"], self.HISLIP)
        self.assertEqual(d2["index"], 0)

    def test_gui_manual_probe_wiring(self):
        # Headless wiring guard: Enter/button probe exists and
        # the keep_connected guard precedes any select().
        with open(os.path.join(_PHASE2, "gui_app.py"),
                  encoding="utf-8") as f:
            src = f.read()
        self.assertIn('manual_entry.bind("<Return>"', src)
        self.assertIn("manual_btn.config(command=probe_manual_ip)",
                      src)
        seg = src[src.index("def probe_manual_ip"):]
        seg = seg[:seg.index("def on_instrument_pick")]
        self.assertIn("probe_manual_host", seg)
        self.assertIn("merge_discovery_entries", seg)
        self.assertIn("classify_manual_host", seg)
        self.assertLess(seg.index("keep_connected"),
                        seg.index(".select("))


class TestRefreshNonOkManualRow(unittest.TestCase):
    """Verifier M1/L1/L2 (v30 packaging fixes): the 搜尋儀器 refresh
    path with a typed manual IP classified non-ok must never
    auto-select that manual row (probe_manual_ip already did
    not); non-Tektronix / unsupported rows are label-marked;
    a malformed host does not kill enumeration; error status
    lines carry no raw exception text."""

    HOST = "192.0.2.24"
    HISLIP = "TCPIP0::192.0.2.24::hislip0::INSTR"
    VXI11 = "TCPIP0::192.0.2.24::inst0::INSTR"
    USB = "USB0::0x0699::0x0105::C000001::INSTR"

    def _usb_entry(self):
        return {"model": "MSO24", "serial": "C000001",
                "vendor": "TEKTRONIX", "firmware": "",
                "resource": self.USB, "interface": "USB",
                "transport": "INSTR", "protocol": "USB",
                "reachable": True, "idn": MSO24_IDN,
                "error": None, "same_serial_count": 1,
                "primary": True, "source": "enumerated"}

    def _refresh(self, behaviours, with_usb=True):
        """Compose the refresh path exactly as gui_app does:
        manual candidates probed as extras (rows[0] is the
        manual row), classify, then the discovery decision
        with non-ok manual resources excluded."""
        import discovery
        from fake_session import FakeResourceManager
        manual_entries = discovery.probe_manual_host(
            self.HOST,
            rm_factory=lambda: FakeResourceManager(behaviours))
        entries = discovery.merge_discovery_entries(
            manual_entries,
            [self._usb_entry()] if with_usb else [])
        rows = gui_model.instrument_rows(entries)
        manual = gui_model.classify_manual_host(self.HOST,
                                                entries)
        decision = gui_model.apply_discovery_rows(
            gui_model.ConnectionMachine(), rows,
            preferred_resource=manual["preferred_resource"],
            exclude_resources=(
                manual["manual_resources"]
                if manual["status"] != "ok" else None))
        return rows, manual, decision

    def test_refresh_non_tek_manual_not_selected(self):
        rows, manual, d = self._refresh(
            {self.VXI11: "KEYSIGHT,DSOX1204G,CN12345678,1.0"})
        self.assertEqual(manual["status"], "not_tektronix")
        # Manual row is rows[0], stays listed, label-marked.
        self.assertEqual(rows[0]["resource"], self.VXI11)
        self.assertEqual(rows[0]["label"],
                         "DSOX1204G（LAN）（非 Tektronix）")
        self.assertFalse(rows[0]["supported"])
        # Auto-select lands on the supported USB row instead.
        self.assertEqual(d["action"], "select_first")
        self.assertEqual(d["resource"], self.USB)
        self.assertEqual(d["index"], 1)
        self.assertEqual(rows[1]["label"], "MSO24（USB）")
        self.assertTrue(rows[1]["supported"])

    def test_refresh_unsupported_manual_not_selected(self):
        rows, manual, d = self._refresh(
            {self.HISLIP: "TEKTRONIX,DPO1,C012345,CF:91.1CT "
                          "FV:2.30.14"})
        self.assertEqual(manual["status"], "unsupported")
        self.assertEqual(rows[0]["resource"], self.HISLIP)
        self.assertEqual(rows[0]["label"],
                         "DPO1（LAN-HiSLIP）（尚未支援）")
        self.assertFalse(rows[0]["supported"])
        self.assertEqual(d["action"], "select_first")
        self.assertEqual(d["resource"], self.USB)

    def test_refresh_garbage_idn_manual_not_selected(self):
        rows, manual, d = self._refresh(
            {self.VXI11: "GARBAGE WITHOUT COMMAS"})
        self.assertEqual(manual["status"], "not_tektronix")
        self.assertEqual(rows[0]["label"],
                         "儀器（LAN）（非 Tektronix）")
        self.assertFalse(rows[0]["supported"])
        self.assertEqual(d["resource"], self.USB)

    def test_refresh_only_non_ok_manual_selects_none(self):
        rows, manual, d = self._refresh(
            {self.VXI11: "KEYSIGHT,DSOX1204G,CN12345678,1.0"},
            with_usb=False)
        self.assertEqual(len(rows), 1)   # still listed
        self.assertEqual(d["action"], "none")
        self.assertIsNone(d["resource"])
        self.assertIsNone(d["index"])

    def test_refresh_supported_manual_still_preferred(self):
        rows, manual, d = self._refresh({self.HISLIP: MSO24_IDN,
                                         self.VXI11: MSO24_IDN})
        self.assertEqual(manual["status"], "ok")
        self.assertEqual(rows[0]["label"], "MSO24（LAN-HiSLIP）")
        self.assertTrue(rows[0]["supported"])
        self.assertEqual(d["resource"], self.HISLIP)

    def test_invalid_host_discovery_still_enumerates(self):
        # Verifier L1: 搜尋儀器 with a malformed manual host used to
        # raise out of discover_gui_rows (raw English exception
        # in the status line, enumeration never listed).
        from unittest import mock
        import discovery
        import gui_app
        captured = {}

        def fake_discover(backend=None, extra_resources=None,
                          expand_lan_protocols=False, **_kw):
            captured["extras"] = list(extra_resources or [])
            return [self._usb_entry()]

        with mock.patch.object(discovery, "discover_instruments",
                               fake_discover), \
                mock.patch.object(
                    gui_app, "SETTINGS_PATH",
                    os.path.join(_PHASE2, "no-such-settings.json")):
            rows, entries = gui_app.discover_gui_rows("bad host")
            rows2, _e = gui_app.discover_gui_rows("bad::host")
        # Enumeration ran and its row is listed both times; the
        # malformed host contributed no candidate resource.
        self.assertEqual([r["resource"] for r in rows],
                         [self.USB])
        self.assertEqual([r["resource"] for r in rows2],
                         [self.USB])
        self.assertFalse(any("bad" in r
                             for r in captured["extras"]))
        manual = gui_model.classify_manual_host("bad host",
                                                entries)
        self.assertEqual(manual["status"], "invalid")
        self.assertIn("格式不正確", manual["message"])
        self.assertEqual(manual["manual_resources"], [])

    def test_gui_refresh_wiring_and_no_exception_text(self):
        # Headless wiring guard: refresh excludes non-ok manual
        # rows, and neither error path formats the raw
        # exception into the status line (Verifier L2).
        with open(os.path.join(_PHASE2, "gui_app.py"),
                  encoding="utf-8") as f:
            src = f.read()
        seg = src[src.index("def refresh_instruments"):]
        seg = seg[:seg.index("def probe_manual_ip")]
        self.assertIn("exclude_resources", seg)
        self.assertIn("manual_resources", seg)
        # v34 i18n: fixed texts are keys in gui_app, zh values in
        # i18n.py; the no-raw-exception guard is unchanged.
        self.assertNotIn("search_failed_s", src)
        self.assertNotIn("probe_failed_s", src)
        self.assertIn("gui_app.search_failed_could_not_enumerate_instruments_check", src)
        self.assertIn("gui_app.manual_ip_s_probe_failed_could_not", src)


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
