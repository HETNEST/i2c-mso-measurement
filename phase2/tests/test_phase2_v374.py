#!/usr/bin/env python3
"""v37.4 tests (2026-12-29): SMBus semantic decode +
waveform-unmeasurable items ignored.

Maintainer rulings: (1) SMBus decode presents the Tektronix SMBus
columns with a single Protocol Type even for shape-ambiguous
traffic (priority tuned to reproduce his scope export
Tek000.csv: 311/311 rows, every field, verified offline
against the real WFM pair -- the files are not shipped, so
these tests lock the classifier on synthetic wire shapes);
(2) items that cannot be measured from an oscilloscope
waveform are ignored: the v37.3 HTML DC appendix and the
Low/High Power setting are removed, one judgement-scope
line remains; old settings files carrying smbus_power load
without crashing. I2C presentation/judgement unchanged.
"""
import json
import os
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import gui_model  # noqa: E402
import html_report  # noqa: E402
import i18n  # noqa: E402
import smbus_decode  # noqa: E402
from settings import default_settings, load_settings  # noqa: E402
from smbus_pack import SMBusProtocolPack  # noqa: E402

PACK = SMBusProtocolPack()


def seg(addr_byte, payload, last_nack=False):
    values = [addr_byte] + list(payload)
    acks = [True] * len(values)
    if last_nack and acks:
        acks[-1] = False
    return values, acks


def classify(*segments):
    return smbus_decode.classify_packet(list(segments))


class PecTest(unittest.TestCase):
    def test_crc_known_vectors_from_scope_export(self):
        # Tek000.csv: Prepare To ARP C2 01 -> PEC C0;
        # Reset general C2 02 -> C9; directed C2 EC -> 4D.
        self.assertEqual(smbus_decode.pec_crc([0xC2, 0x01]),
                         0xC0)
        self.assertEqual(smbus_decode.pec_crc([0xC2, 0x02]),
                         0xC9)
        self.assertEqual(smbus_decode.pec_crc([0xC2, 0xEC]),
                         0x4D)

    def test_arp_pec_error_and_missing(self):
        row = classify(seg(0xC2, [0x01, 0x00]))[0]
        self.assertEqual(row["protocol_type"], "Prepare To ARP")
        self.assertEqual(row["pec"], "00")  # blank != PEC 00
        self.assertEqual(row["error"], "PEC Error")
        row = classify(seg(0xC2, [0x01]))[0]
        self.assertEqual(row["pec"], "")
        self.assertEqual(row["error"], "Missing PEC")

    def test_general_no_pec_is_not_error(self):
        row = classify(seg(0x92, [0x27, 0xC2]))[0]
        self.assertEqual(row["protocol_type"], "Write Byte")
        self.assertEqual(row["pec"], "")
        self.assertEqual(row["error"], "")


class ClassificationTest(unittest.TestCase):
    def test_fixed_shapes_single_type_priority(self):
        cases = [
            (seg(0xDE, []), "Quick Command"),
            (seg(0xA8, [0x41]), "Send Byte"),
            (seg(0x75, [0xC4], True), "Receive Byte"),
            (seg(0x92, [0x27, 0xC2]), "Write Byte"),
            (seg(0x70, [0x43, 0x6E, 0xAB]), "Write Word"),
            # Block Write N=3 shape: fixed shape wins (scope).
            (seg(0x6E, [0xE4, 0x03, 0x9E, 0xA4, 0xF7]),
             "Write 32"),
            (seg(0xEE, [0xD7] + list(range(8))), "Write 64"),
        ]
        for segment, name in cases:
            self.assertEqual(
                classify(segment)[0]["protocol_type"], name)

    def test_block_shapes(self):
        row = classify(seg(0x96, [0xC7, 0x04, 1, 2, 3, 4]))[0]
        self.assertEqual(row["protocol_type"], "Block Write")
        self.assertEqual(row["byte_count"], "04")
        self.assertEqual(row["data"], "01 02 03 04")

    def test_combined_shapes(self):
        pairs = [
            ((seg(0x02, [0x78]),
              seg(0x03, [0x82], True)), "Read Byte"),
            ((seg(0xB4, [0x83]),
              seg(0xB5, [0xC4, 0xCF], True)), "Read Word"),
            ((seg(0x4E, [0x16]),
              seg(0x4F, [1, 2, 3, 4], True)), "Read 32"),
            ((seg(0x7A, [0x9E]),
              seg(0x7B, list(range(8)), True)), "Read 64"),
            ((seg(0x58, [0x82, 0x7D, 0xF3]),
              seg(0x59, [0x37, 0xF8], True)), "Process Call"),
            ((seg(0x22, [0x0A]),
              seg(0x23, [0x05, 1, 2, 3, 4, 5], True)), "Block Read"),
            ((seg(0x06, [0xAD, 0x02, 0xAA, 0xBB]),
              seg(0x07, [0x01, 0xCC], True)),
             "BlockWrite BlockRead Process Call"),
        ]
        for (w, r), name in pairs:
            rows = classify(w, r)
            self.assertEqual(rows[0]["protocol_type"],
                             name + " Command", name)
            self.assertEqual(rows[1]["protocol_type"],
                             name + " Response", name)

    def test_host_notify_and_notify_arp(self):
        row = classify(seg(0x10, [0xBC, 0xA4, 0x6B]))[0]
        self.assertEqual(row["protocol_type"],
                         "Host Notify Protocol")
        self.assertEqual(row["address"], "Host Address:08")
        self.assertEqual(row["command"],
                         "Device Address:5E Bit:0")
        row = classify(seg(0x10, [0xC2, 0x00, 0x00]))[0]
        self.assertEqual(row["protocol_type"],
                         "Notify ARP Master")
        self.assertEqual(row["address"], "Slave Address:08")

    def test_arp_commands(self):
        row = classify(seg(0xC2, [0xEC, 0x4D]))[0]
        self.assertEqual(row["protocol_type"],
                         "Reset Device (directed)")
        self.assertEqual(row["command"],
                         "Targeted Slave Address:76 Bit:0")
        self.assertEqual(row["address"], "Slave Address:61")
        row = classify(seg(0xC2, [0x05, 0x00]))[0]
        self.assertEqual(row["error"], "Reserved ARP Command")

    def test_udid_format_matches_scope(self):
        udid = [0x81, 0x0E, 0x07, 0xBB, 0xE9, 0x9C, 0x1C, 0xAB,
                0x80, 0x71, 0xC2, 0xA2, 0xAA, 0xCB, 0x4F, 0x9D,
                0x99]
        text = smbus_decode.format_udid(udid)
        self.assertEqual(
            text,
            "Device Capabilities:Dynamic and volatile "
            "address device Version/Revision:UDID version 1 "
            "Vendor ID:07BB Device ID:E99C "
            "Interface:Reserved Subsystem Vendor ID:8071 "
            "Subsystem Device ID:C2A2 "
            "Vendor Specific ID:AACB4F9D "
            "Device Slave Address:99")
        rows = classify(seg(0xC2, [0x03]),
                        seg(0xC3, [0x11] + udid + [0x53], True))
        self.assertEqual(rows[0]["protocol_type"],
                         "Get UDID (general) Command")
        self.assertEqual(rows[1]["protocol_type"],
                         "Get UDID (general) Response")
        self.assertEqual(rows[1]["byte_count"], "11")
        self.assertEqual(rows[1]["data"], text)
        self.assertEqual(rows[1]["pec"], "53")
        self.assertEqual(rows[1]["error"], "")

    def test_fragment_empty_row(self):
        rows = classify(([], []))
        self.assertEqual(rows[0]["protocol_type"], "")


class DecodeTableIntegrationTest(unittest.TestCase):
    def _rows(self, protocol):
        msgs = [[[(0xC2, True), (0x01, True), (0xC0, True)]],
                [[(0x92, True), (0x27, True), (0xC2, True)]]]
        t, scl, sda = PACK.synth_waveform(
            {"dt_us": 0.05, "messages": msgs})
        items = PACK.load_items(5.0, "400k")
        results, detail = PACK.measure(t, scl, sda, 5.0, items)
        packets = PACK.build_packets(detail)["packets"]
        tr = PACK.build_traceability(results, detail, packets)
        from decode_table import build_decode_table, search
        rows = build_decode_table(
            packets, tr, results, PACK.decode_declaration(),
            protocol=protocol)
        return rows, search

    def test_smbus_rows_carry_semantics_and_search(self):
        rows, search = self._rows("smbus")
        self.assertEqual(rows[0]["smbus"]["protocol_type"],
                         "Prepare To ARP")
        self.assertEqual(rows[1]["smbus"]["protocol_type"],
                         "Write Byte")
        cells = gui_model.format_smbus_decode_row(rows[0])
        self.assertEqual(len(cells),
                         len(gui_model.SMBUS_DECODE_COLUMNS))
        self.assertEqual(cells[1], "Prepare To ARP")
        self.assertEqual(cells[8], "C0")
        # Search hits protocol type and command.
        self.assertEqual(len(search(rows, "prepare")), 1)
        self.assertEqual(len(search(rows, "write byte")), 1)
        self.assertEqual(len(search(rows, "27")), 1)

    def test_i2c_rows_unchanged_no_smbus_key(self):
        rows, _search = self._rows("i2c")
        self.assertTrue(all("smbus" not in r for r in rows))
        cells = gui_model.format_decode_row(rows[0])
        self.assertEqual(len(cells), 6)


class DcIgnoredTest(unittest.TestCase):
    def test_no_power_setting_old_file_compatible(self):
        self.assertNotIn("smbus_power", default_settings())
        self.assertFalse(hasattr(gui_model, "SMBUS_POWERS"))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"smbus_power": "low",
                           "protocol": "smbus"}, f)
            loaded, _w = load_settings(path)
        self.assertEqual(loaded["protocol"], "smbus")
        self.assertNotIn("smbus_power", loaded)

    def test_summary_line_has_no_power(self):
        s = gui_model.MeasurementSettings()
        s.protocol = "smbus"
        line = s.summary_lines()[1]
        self.assertNotIn("Power", line)
        meta = {"protocol": "smbus", "source": "offline",
                "smbus_speed": "400k", "smbus_power": "low"}
        line = gui_model.result_summary_lines(meta)[1]
        self.assertNotIn("Power", line)

    def _report(self, lang="zh"):
        t, scl, sda = PACK.synth_waveform({"dt_us": 0.05})
        items = PACK.load_items(5.0, "400k")
        results, detail = PACK.measure(t, scl, sda, 5.0, items)
        packets = PACK.build_packets(detail)["packets"]
        tr = PACK.build_traceability(results, detail, packets)
        from decode_table import build_decode_table
        rows = build_decode_table(
            packets, tr, results, PACK.decode_declaration(),
            protocol="smbus")
        i18n.set_language(lang)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = os.path.join(tmp, "r.html")
                html_report.generate_html_report(
                    out, "smbus_v374", results, detail, items,
                    "400k", 5.0,
                    {"source": "OFFLINE TEST DOUBLE",
                     "protocol": "smbus",
                     "smbus_power": "low", "dt_ns": 50.0},
                    tr, packets, rows, {},
                    protocol="smbus", registry=PACK.registry(),
                    vih_v=1.35)
                with open(out, encoding="utf-8") as f:
                    return f.read()
        finally:
            i18n.set_language("zh")

    def test_html_scope_line_no_dc_appendix_smbus_columns(self):
        html = self._report("zh")
        self.assertIn(
            "本報告依 SMBus 3.3.1 Table 2 AC 項目判定；"
            "Table 3/4 DC 項目需專用測試條件，"
            "不在本工具量測範圍。", html)
        self.assertNotIn("Low Power", html)
        self.assertNotIn("High Power", html)
        self.assertNotIn("VHYS", html)
        self.assertNotIn("不量測（需 DC", html)
        for col in ("Protocol Type", "Command Code(h)",
                    "Byte Count(h)", "Data_LSB_MSB(h)",
                    "Acknowledgement(h)", "PEC(h)",
                    "Unframed(h)", "Stop Time"):
            self.assertIn(col, html)
        html_en = self._report("en")
        self.assertIn("Table 3/4 DC items need dedicated",
                      html_en)
        self.assertNotIn("Low Power", html_en)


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
