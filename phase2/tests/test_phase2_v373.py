#!/usr/bin/env python3
"""v37.3 tests (2026-12-29): SMBus spec audit fixes.

Maintainer reported the v37.2 SMBus values did not line up with
SMBus AC Table 2 / Low-High Power DC Tables 3/4. Audit
against SMBus_3_3_1_20241020.pdf found the Table 2 judge
limits already exact; the mismatches were presentation and
scope: tTIMEOUT shown as -/25 instead of the spec 25-35 ms,
tHD;DAT in us instead of the Table 2 ns unit, speed-class label not saying
"device maximum rated", and coarse-dt offline files carrying
no sampling-uncertainty flags beyond tr/tf. These tests lock
every Table 2 limit per speed class and the DC declaration.
"""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

from live_measure import sampling_uncertainty  # noqa: E402
from smbus_pack import SMBusProtocolPack  # noqa: E402

PACK = SMBusProtocolPack()

# SMBus 3.3.1 Table 2 (pp.18-19), transcribed from the PDF.
# item: unit, {class: (min, max)} judge limits.
TABLE2 = {
    "fSMB": ("kHz", {"100k": (10, 100), "400k": (10, 400),
                     "1M": (10, 1000)}),
    "tBUF": ("us", {"100k": (4.7, None), "400k": (1.3, None),
                    "1M": (0.5, None)}),
    "tHD;STA": ("us", {"100k": (4.0, None), "400k": (0.6, None),
                       "1M": (0.26, None)}),
    "tSU;STA": ("us", {"100k": (4.7, None), "400k": (0.6, None),
                       "1M": (0.26, None)}),
    "tSU;STO": ("us", {"100k": (4.0, None), "400k": (0.6, None),
                       "1M": (0.26, None)}),
    "tHD;DAT": ("ns", {"100k": (0, None), "400k": (0, None),
                       "1M": (0, None)}),
    "tSU;DAT": ("ns", {"100k": (250, None), "400k": (100, None),
                       "1M": (50, None)}),
    # Judge limit max 25 ms; spec display range 25-35 ms.
    "tTIMEOUT": ("ms", {"100k": (None, 25), "400k": (None, 25),
                        "1M": (None, 25)}),
    "tLOW": ("us", {"100k": (4.7, None), "400k": (1.3, None),
                    "1M": (0.5, None)}),
    "tHIGH": ("us", {"100k": (4.0, 50), "400k": (0.6, 50),
                     "1M": (0.26, 50)}),
    "tLOW:TEXT": ("ms", {"100k": (None, 25), "400k": (None, 25),
                         "1M": (None, 25)}),
    "tLOW:CEXT": ("ms", {"100k": (None, 10), "400k": (None, 10),
                         "1M": (None, 10)}),
    "tf": ("ns", {"100k": (None, 300), "400k": (None, 300),
                  "1M": (None, 120)}),
    "tr": ("ns", {"100k": (None, 1000), "400k": (None, 300),
                  "1M": (None, 120)}),
}


class Table2LockTest(unittest.TestCase):
    def test_every_table2_limit_every_class(self):
        for mode in ("100k", "400k", "1M"):
            items = PACK.load_items(5.0, mode)
            self.assertEqual(set(items), set(TABLE2), mode)
            for item, (unit, per_class) in TABLE2.items():
                self.assertEqual(items[item]["unit"], unit,
                                 (mode, item))
                self.assertEqual(
                    (items[item]["min"], items[item]["max"]),
                    per_class[mode], (mode, item))

    def test_ttimeout_display_range_judge_unchanged(self):
        items = PACK.load_items(5.0, "100k")
        self.assertEqual(items["tTIMEOUT"]["display_min"], 25)
        self.assertEqual(items["tTIMEOUT"]["display_max"], 35)
        self.assertIsNone(items["tTIMEOUT"]["min"])
        self.assertEqual(items["tTIMEOUT"]["max"], 25)

    def test_dc_declaration_tables_3_4(self):
        dc = PACK.registry()["dc"]
        low, high = dc["low_power"], dc["high_power"]
        for cls in (low, high):
            self.assertEqual(cls["vih_min_v"], 1.35)
            self.assertEqual(cls["vil_max_v"], 0.8)
            self.assertEqual(cls["vol_max_v"], 0.4)
            self.assertEqual(cls["vdd_operating_v"], [1.62, 5.5])
            self.assertTrue(cls["not_measured"])
        self.assertEqual(low["vol_condition"], "IOL = -350 uA")
        self.assertEqual(low["ipullup_ua"], [100, 350])
        self.assertEqual(
            high["vol_condition_by_speed_class"],
            {"100k": "IOL = 4 mA", "400k": "IOL = 6 mA",
             "1M": "IOL = 20 mA"})
        self.assertEqual(high["vhys_min_mv"], 80)


class ThdDatNsTest(unittest.TestCase):
    def test_thd_dat_value_in_ns(self):
        t, scl, sda = PACK.synth_waveform({"dt_us": 0.05})
        items = PACK.load_items(5.0, "400k")
        results, _d = PACK.measure(t, scl, sda, 5.0, items)
        self.assertEqual(items["tHD;DAT"]["unit"], "ns")
        # Synth hold is us-scale; in ns it must be > 100.
        self.assertGreater(results["tHD;DAT"]["value"], 100)



class CoarseDtUncertaintyTest(unittest.TestCase):
    def test_dt_1us_flags_near_limit_items(self):
        # Maintainer Tek000_ref1/ref2 (dt = 1 us) worst margins:
        # fSMB period gap ~19 ns, tLOW -332 ns, tf -16 ns --
        # all inside 2*dt, so none can be confirmed; the
        # tSU;STA margin (-2.53 us) is beyond 2*dt and stays
        # a confirmed Fail (class question, not sampling).
        results = {
            "fSMB": {"value": 100.187, "margin": -0.187,
                     "min_lim": 10, "max_lim": 100},
            "tLOW": {"value": 4.368, "margin": -0.332,
                     "min_lim": 4.7, "max_lim": None},
            "tf": {"value": 316.06, "margin": -16.06,
                   "min_lim": None, "max_lim": 300},
            "tSU;STA": {"value": 2.167, "margin": -2.533,
                        "min_lim": 4.7, "max_lim": None},
            "tLOW:TEXT": {"value": 0.003, "margin": 24.997,
                          "min_lim": None, "max_lim": 25},
        }
        unc = sampling_uncertainty(1000.0, results)
        for item in ("fSMB", "tLOW", "tf"):
            self.assertEqual(
                unc["items"][item]["status"], "inconclusive",
                item)
        self.assertNotIn("tSU;STA", unc["items"])
        self.assertNotIn("tLOW:TEXT", unc["items"])

    def test_fine_dt_no_new_flags(self):
        results = {
            "tLOW": {"value": 4.368, "margin": -0.332,
                     "min_lim": 4.7, "max_lim": None},
            "fSMB": {"value": 100.187, "margin": -0.187,
                     "min_lim": 10, "max_lim": 100},
        }
        unc = sampling_uncertainty(0.64, results)
        self.assertEqual(unc["items"], {})



if __name__ == "__main__":
    unittest.main()


class DecodeVsScopeTest(unittest.TestCase):
    """Scope SMBus decode cross-check (2026-12-29).

    Maintainer supplied the scope's own SMBus decode export
    (Tek000.csv, TekScope 2.30.14, bus1(SMBus)) for the same
    capture as Tek000_ref1/ref2.wfm. Row-by-row comparison
    against our normalized decode: 311 rows both sides;
    310 complete rows match exactly on address, direction,
    every data byte (incl. SMBus command/count/PEC and the
    ARP/UDID semantic fields, where the scope prints e.g.
    Targeted Slave Address:76 for wire byte EC = 0x76<<1)
    and every ACK/NACK bit; scope Error column is empty on
    all rows and so is ours except the final capture-end
    fragment, which the scope prints as an empty row and we
    flag 'Framing Error; No STOP'. Start-time definitions
    differ (scope median +7.8 us vs our START-condition
    anchor; stop +1.1 us) -- presentation, not decode error.
    This test locks the byte/ACK/fragment behaviour on a
    synth ARP-shaped message so it cannot regress silently.
    """

    def test_arp_shaped_bytes_and_acks(self):
        from decode_table import build_decode_table
        # Prepare To ARP on the wire: 61:Write 01 C0(PEC),
        # then a read response ending in NACK.
        msgs = [[[(0xC2, True), (0x01, True), (0xC0, True)]],
                [[(0xC3, True), (0x11, True), (0x53, False)]]]
        t, scl, sda = PACK.synth_waveform(
            {"dt_us": 0.05, "messages": msgs})
        items = PACK.load_items(5.0, "400k")
        results, detail = PACK.measure(t, scl, sda, 5.0, items)
        packets = PACK.build_packets(detail)["packets"]
        tr = PACK.build_traceability(results, detail, packets)
        rows = build_decode_table(
            packets, tr, results, PACK.decode_declaration())
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["address_hex"], "61")
        self.assertEqual(rows[0]["rw"], "WRITE")
        self.assertEqual(rows[0]["data_hex"], "C2 01 C0")
        self.assertEqual(rows[0]["ack_flags"], "ACK ACK ACK")
        self.assertEqual(rows[0]["error"], "")
        self.assertEqual(rows[1]["rw"], "READ")
        self.assertEqual(rows[1]["data_hex"], "C3 11 53")
        self.assertEqual(rows[1]["ack_flags"], "ACK ACK NACK")
        self.assertEqual(rows[1]["error"], "")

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
