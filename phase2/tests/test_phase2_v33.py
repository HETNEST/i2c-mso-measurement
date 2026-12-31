#!/usr/bin/env python3
"""v33 tests (Developer, 2026-12-23): MDO34 WFMOutpre parse +
HiSLIP known-model probing + series-level verification +
scope-style decode table.

1. MDO34 live WFMOutpre? bare reply (Maintainer v32 acceptance
   screenshot): BIN;RI;LSB (no ASC_FMT), PT_ORDER "LINEA",
   trailing TIM;ANALOG;0;0. Manual basis: 3 Series MDO
   077149806 Appendix D pp.D-1..D-3 field order, PT_ORDER
   always LINear p.D-2 / p.2-857, VERBose OFF minimum-length
   keywords p.2-826, ENCdg BINary p.2-855, DOMain TIMe
   p.2-854. Unknown PT_ORDER still fails loudly.
2. Known model without HiSLIP (non-B MSO44/46/54/56/58,
   MDO32/34): LAN connect goes straight to VXI-11, no
   HiSLIP probe, no hint text. Unknown model and
   HiSLIP-capable models unchanged.
3. Series verification (Maintainer 2026-12-23): MSO24/MSO46B/
   MSO58B representatives verified; 2/4/5 Series MSO no
   unverified label; MDO32/34 still labelled.
   v34 update (Maintainer 2026-12-23): MDO34 live-verified, four
   representatives, MDO32/34 verified; see test below.
4. Decode table scope style: Write 0x50 17 + Sr + Read
   0x50 3E = two rows, Ack "--" both, no red.
"""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import discovery  # noqa: E402
import gui_model  # noqa: E402
import instrument  # noqa: E402
from capability import (MODEL_TABLE,  # noqa: E402
                        VERIFIED_REPRESENTATIVES,
                        unverified_notice, verification_status)
from fake_session import FakeResourceManager, FakeSession  # noqa: E402
from live_session import connect_with_fallback  # noqa: E402

MDO34_LIVE = (
    '2;16;BIN;RI;LSB;"Ch1, DC coupling, 5.000V/div, '
    '40.00us/div, 1000000 points, Sample mode";1000000;Y;'
    'LINEA;"s";400.0000E-12;-200.0000E-6;0;"V";'
    '781.2500E-6;12.8000E+3;0.0E+0;TIM;ANALOG;0.0E+0;0.0E+0')


class TestMdo34Wfmoutpre(unittest.TestCase):
    def test_live_reply_parses(self):
        pre = instrument.parse_wfmoutpre(MDO34_LIVE)
        self.assertEqual(pre["BYT_NR"], 2)
        self.assertEqual(pre["BIT_NR"], 16)
        self.assertEqual(pre["ENCDG"], "BIN")
        self.assertEqual(pre["BN_FMT"], "RI")
        self.assertNotIn("ASC_FMT", pre)
        self.assertEqual(pre["BYT_OR"], "LSB")
        self.assertEqual(pre["NR_PT"], 1000000)
        self.assertEqual(pre["PT_FMT"], "Y")
        self.assertEqual(pre["PT_ORDER"], "LINEA")
        self.assertEqual(pre["XUNIT"], "s")
        self.assertAlmostEqual(pre["XINCR"], 400e-12)
        self.assertAlmostEqual(pre["XZERO"], -200e-6)
        self.assertEqual(pre["PT_OFF"], 0)
        self.assertEqual(pre["YUNIT"], "V")
        self.assertAlmostEqual(pre["YMULT"], 781.25e-6)
        self.assertAlmostEqual(pre["YOFF"], 12800.0)
        self.assertAlmostEqual(pre["YZERO"], 0.0)
        self.assertEqual(pre["DOMAIN"], "TIM")
        self.assertEqual(pre["WFMTYPE"], "ANALOG")
        # Time axis: 1M points x 400 ps from -200 us.
        t = instrument.build_time_axis(pre)
        self.assertEqual(len(t), 1000000)
        self.assertAlmostEqual(t[0], -200e-6)
        self.assertAlmostEqual(t[-1], -200e-6 + 999999 * 400e-12)

    def test_unknown_pt_order_still_fails_loudly(self):
        bad = MDO34_LIVE.replace(";LINEA;", ";XXXXX;")
        with self.assertRaises(ValueError) as cm:
            instrument.parse_wfmoutpre(bad)
        self.assertIn("PT_ORDER", str(cm.exception))
        # Misaligned BYT_OR still fails too (guard retained).
        bad2 = MDO34_LIVE.replace(";LSB;", ";INT;")
        with self.assertRaises(ValueError):
            instrument.parse_wfmoutpre(bad2)

    def test_mso_family_forms_unchanged(self):
        # MSO46B full-length and MSO24 abbreviated forms.
        for reply, pt in (
                ('2;16;BINARY;RI;INTEGER;LSB;"Ch1";625000;Y;'
                 'LINEAR;"s";640.00E-12;0;312500;"V";'
                 '100.0000E-6;0.0E+0;0.0E+0;TIME;ANALOG;'
                 '0.0E+0;0.0E+0;0.0E+0;1;VECTOR', "LINEAR"),
                ('2;16;BIN;RI;INT;LSB;"Ch1";500000;Y;LIN;"s";'
                 '800.00E-12;0;250000;"V";100.0000E-6;0.0E+0;'
                 '0.0E+0;TIME;ANALOG;0.0E+0;0.0E+0;0.0E+0;'
                 '1;VEC', "LIN")):
            pre = instrument.parse_wfmoutpre(reply)
            self.assertEqual(pre["PT_ORDER"], pt)

    def test_fake_mdo3_preamble_is_live_shape(self):
        import numpy as np
        t = np.arange(1000) * 400e-12 - 200e-6
        ch = np.zeros(1000)
        for model in ("MDO32", "MDO34"):
            from fake_session import fake_idn
            sess = FakeSession(t, ch, ch, idn=fake_idn(model))
            reply = sess._preamble(1)
            self.assertIn(";BIN;RI;LSB;", reply, model)
            self.assertIn(";LINEA;", reply, model)
            self.assertTrue(
                reply.endswith(";TIM;ANALOG;0.0E+0;0.0E+0"),
                reply)
            pre = instrument.parse_wfmoutpre(reply)
            self.assertEqual(pre["NR_PT"], 1000)
            self.assertEqual(pre["PT_ORDER"], "LINEA")


class TestHislipKnownModel(unittest.TestCase):
    VXI11 = "TCPIP0::10.0.0.34::inst0::INSTR"
    HISLIP = "TCPIP0::10.0.0.34::hislip0::INSTR"
    USB = "USB0::0x0699::0x0527::C000034::INSTR"

    def _rows(self, model):
        return [
            {"resource": self.USB, "serial": "C000034",
             "interface": "USB", "model": model},
            {"resource": self.VXI11, "serial": "C000034",
             "interface": "LAN", "model": model}]

    def test_known_no_hislip_lan_row_skips_hislip(self):
        for model in ("MDO32", "MDO34", "MSO44", "MSO46",
                      "MSO54", "MSO56", "MSO58"):
            candidates, explicit = discovery.connect_candidates(
                resource=self.VXI11, rows=self._rows(model))
            self.assertEqual(candidates, [self.VXI11, self.USB],
                             model)
            self.assertFalse(explicit)
            self.assertIs(discovery.hislip_expected_for(
                resource=self.VXI11, rows=self._rows(model)),
                False)

    def test_known_hislip_and_unknown_unchanged(self):
        for model in ("MSO22", "MSO24", "MSO44B", "MSO46B",
                      "MSO54B", "MSO56B", "MSO58B"):
            candidates, _ = discovery.connect_candidates(
                resource=self.VXI11, rows=self._rows(model))
            self.assertEqual(
                candidates, [self.HISLIP, self.VXI11, self.USB],
                model)
        # Model unknown (no rows / no model): HiSLIP first.
        candidates, _ = discovery.connect_candidates(
            resource=self.VXI11, rows=[])
        self.assertEqual(candidates, [self.HISLIP, self.VXI11])
        candidates, _ = discovery.connect_candidates(
            manual_host="10.0.0.34")
        self.assertEqual(candidates, [self.HISLIP, self.VXI11])
        self.assertIsNone(discovery.hislip_expected_for(
            manual_host="10.0.0.34"))

    def test_known_no_hislip_manual_host_vxi_only(self):
        candidates, _ = discovery.connect_candidates(
            manual_host="10.0.0.34", model="MDO34")
        self.assertEqual(candidates, [self.VXI11])
        # Known via rows for the same host.
        candidates, _ = discovery.connect_candidates(
            manual_host="10.0.0.34", rows=self._rows("MDO34"))
        self.assertEqual(candidates, [self.VXI11])

    def test_probe_manual_host_known_model_vxi_only(self):
        idn = "TEKTRONIX,MDO34,C000034,CF:91.1CT FV:1.0"
        entries = discovery.probe_manual_host(
            "10.0.0.34", model="MDO34",
            rm_factory=lambda: FakeResourceManager(
                {self.VXI11: idn, self.HISLIP: idn}))
        self.assertEqual([e["resource"] for e in entries],
                         [self.VXI11])
        self.assertTrue(entries[0]["reachable"])
        self.assertIs(entries[0]["hislip_expected"], False)
        # Unknown model still probes both.
        entries = discovery.probe_manual_host(
            "10.0.0.34",
            rm_factory=lambda: FakeResourceManager(
                {self.VXI11: idn, self.HISLIP: idn}))
        self.assertEqual(len(entries), 2)

    def test_hint_suppressed_for_known_no_hislip(self):
        class Sess:
            def __init__(self, resource):
                self.resource = resource
                self.log = []

            def __enter__(self):
                if "hislip" in self.resource:
                    raise RuntimeError("VI_ERROR_RSRC_NFOUND")
                return self

            def query(self, cmd):
                return "TEKTRONIX,MDO34,C000034,CF:91.1CT FV:1.0"

            def drain_errors(self):
                return []

            def check_esr(self):
                return 0

            def close(self):
                pass

        _sess, _idn, info = connect_with_fallback(
            [self.HISLIP, self.VXI11],
            session_factory=Sess, hislip_expected=False)
        self.assertNotIn("HISLip:ENCRyption",
                         info["fallback_reason"])
        self.assertNotIn("fallback VXI-11",
                         info["fallback_reason"])
        # Capable/unknown model: short hint present (v37.6).
        _sess, _idn, info = connect_with_fallback(
            [self.HISLIP, self.VXI11], session_factory=Sess)
        self.assertIn("fallback VXI-11", info["fallback_reason"])


class TestSeriesVerification(unittest.TestCase):
    def test_representatives_and_series(self):
        # v34: MDO34 joins as 3 Series representative.
        self.assertEqual(set(VERIFIED_REPRESENTATIVES),
                         {"MSO24", "MSO46B", "MSO58B", "MDO34"})
        for model, entry in MODEL_TABLE.items():
            self.assertTrue(entry["series_verified_live"], model)
            self.assertEqual(verification_status(model),
                             "verified", model)
            self.assertIsNone(unverified_notice(model), model)


def _packet_write_sr_read():
    """Packetizer-shaped packet: Write 0x50 17, Sr, Read
    0x50 3E (NACK end-of-read)."""
    def byte(i, value, ack, t):
        return {"index": i, "value": value, "ack": ack,
                "t_first_clock_us": t, "t_last_clock_us": t + 1,
                "t_ack_us": t + 1}
    return {
        "packet_id": 0, "t_start_us": -86.04604,
        "t_stop_us": 40.0, "complete": True,
        "segments": [
            {"t_start_us": -86.04604, "direction": "WRITE",
             "byte_index_start": 0, "address": 0x50,
             "address_bits": 7, "address_byte_indexes": [0]},
            {"t_start_us": 12.10372, "direction": "READ",
             "byte_index_start": 2, "address": 0x50,
             "address_bits": 7, "address_byte_indexes": [2]}],
        "address_7bit": 0x50, "address": 0x50,
        "address_bits": 7, "address_byte": 0xA0, "rw": "WRITE",
        "bytes": [byte(0, 0xA0, "ACK", -80.0),
                  byte(1, 0x17, "ACK", -40.0),
                  byte(2, 0xA1, "ACK", 18.0),
                  byte(3, 0x3E, "NACK", 30.0)],
        "undecodable_bits": 0, "notes": [],
        "scope_cross_check": "no_scope_decode"}


class TestDecodeScopeStyle(unittest.TestCase):
    def _rows(self):
        import decode_table
        import i2c_phase1 as p1
        return decode_table.build_decode_table(
            [_packet_write_sr_read()], {}, {},
            p1.decode_declaration())

    def test_write_sr_read_two_rows_no_red(self):
        rows = self._rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual([r["index"] for r in rows], [1, 2])
        self.assertEqual([r["packet_id"] for r in rows], [0, 0])
        cells = [gui_model.format_decode_row(r) for r in rows]
        self.assertEqual(cells[0], ("1", "-86.04604µs",
                                    "50:Write", "17",
                                    "--", "--"))
        self.assertEqual(cells[1], ("2", "12.10372µs",
                                    "50:Read", "3E",
                                    "--", "--"))
        # No (A0)/(A1) parenthesis in Address (Maintainer
        # 2026-12-23); search A0/A1/F2 still hits (below).
        for cell in cells:
            self.assertNotIn("(", cell[2])
        for r in rows:
            self.assertFalse(gui_model.decode_row_is_error(r))
        self.assertEqual(gui_model.decode_count_text(2, 2, ""),
                         "2 Packets Decoded")

    def test_ack_attribution_and_search(self):
        import decode_table
        rows = self._rows()
        # Ack flags belong to their own transaction.
        self.assertEqual(rows[0]["ack_flags"], "ACK ACK")
        self.assertEqual(rows[1]["ack_flags"], "ACK NACK")
        for query, want in (("A0", [1]), ("A1", [2]),
                            ("17", [1]), ("3E", [2]),
                            ("50", [1, 2]), ("read", [2]),
                            ("write", [1]), ("nack", [2])):
            self.assertEqual(
                [r["index"] for r in decode_table.search(
                    rows, query)], want, query)

    def test_unexpected_nack_and_error_are_red(self):
        pkt = _packet_write_sr_read()
        pkt["bytes"][1]["ack"] = "NACK"  # write data NACK
        import decode_table
        import i2c_phase1 as p1
        rows = decode_table.build_decode_table(
            [pkt], {}, {}, p1.decode_declaration())
        self.assertTrue(gui_model.decode_row_is_error(rows[0]))
        self.assertEqual(
            gui_model.format_decode_row(rows[0])[4], "NACK")
        self.assertFalse(gui_model.decode_row_is_error(rows[1]))
        # Framing error text on the last segment.
        pkt2 = _packet_write_sr_read()
        pkt2["undecodable_bits"] = 3
        pkt2["complete"] = False
        rows2 = decode_table.build_decode_table(
            [pkt2], {}, {}, p1.decode_declaration())
        self.assertEqual(rows2[1]["error"],
                         "Framing Error; No STOP")
        self.assertTrue(gui_model.decode_row_is_error(rows2[1]))
        self.assertEqual(rows2[0]["error"], "")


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
