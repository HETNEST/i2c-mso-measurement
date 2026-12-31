"""v37.10 (Maintainer 2026-12-30, app note 55W-61091-2):
Include R/W bit address display (p.4) + wildcard address
trigger (demo guide p.5). Presentation/trigger only --
measurement core and judgement unchanged."""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_PHASE1 = os.path.join(os.path.dirname(_PHASE2), "phase1")
for _p in (_PHASE2, _PHASE1):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import gui_model  # noqa: E402
import instrument  # noqa: E402
import settings as settings_mod  # noqa: E402
from decode_table import search  # noqa: E402


def _row(data_hex="A0 17", rw="WRITE", address=0x50):
    return {"index": 1, "packet_id": 0, "t_start_us": 0.0,
            "data_hex": data_hex, "ack_flags": "ACK ACK",
            "rw": rw, "address": address, "address_bits": 7,
            "address_7bit": address,
            "address_hex": "%02X" % address,
            "address_byte": data_hex.split()[0],
            "error": "", "fail_items": []}


class IncludeRwDisplay(unittest.TestCase):
    def test_default_unchanged(self):
        self.assertEqual(
            gui_model.format_decode_row(_row())[2], "50:Write")
        self.assertEqual(gui_model.format_decode_row(
            _row("A1 10", "READ"))[2], "50:Read")

    def test_include_rw_8bit_form(self):
        self.assertEqual(gui_model.format_decode_row(
            _row(), include_rw=True)[2], "A0")
        self.assertEqual(gui_model.format_decode_row(
            _row("A1 10", "READ"), include_rw=True)[2], "A1")

    def test_include_rw_10bit_raw_bytes(self):
        row = _row("F2 52 00", "WRITE", 0x152)
        row["ack_flags"] = "ACK ACK ACK"
        self.assertEqual(
            gui_model.format_decode_row(row)[2], "152:Write")
        self.assertEqual(gui_model.format_decode_row(
            row, include_rw=True)[2], "F2 52")

    def test_smbus_include_rw(self):
        row = {"t_start_us": 0.0, "t_stop_us": 100.0,
               "error": "",
               "smbus": {"protocol_type": "Write Byte",
                         "address": "50", "rdwr": "RW:0",
                         "command": "01", "byte_count": "",
                         "data": "17", "ack": "0 0 0",
                         "pec": "", "unframed": ""}}
        self.assertEqual(
            gui_model.format_smbus_decode_row(row)[2], "50")
        self.assertEqual(gui_model.format_smbus_decode_row(
            row, include_rw=True)[2], "A0")
        row["smbus"]["rdwr"] = "RW:1"
        self.assertEqual(gui_model.format_smbus_decode_row(
            row, include_rw=True)[2], "A1")

    def test_search_both_forms(self):
        from decode_table import _search_text
        row = _row()
        row["search_text"] = _search_text(row)
        self.assertEqual(len(search([row], "A0")), 1)
        self.assertEqual(len(search([row], "50:Write")), 1)
        self.assertEqual(len(search([row], "50")), 1)

    def test_settings_persist_roundtrip(self):
        self.assertFalse(
            settings_mod.default_settings()["include_rw_bit"])
        clean = settings_mod._clean({"include_rw_bit": True})
        self.assertTrue(clean["include_rw_bit"])
        clean = settings_mod._clean({"include_rw_bit": "yes"})
        self.assertFalse(clean["include_rw_bit"])

    def test_decode_setup_command(self):
        cmds = instrument.cmd_setup_i2c_decode(include_rw=True)
        self.assertIn("BUS:B1:I2C:RWINADDR 1", cmds)
        cmds = instrument.cmd_setup_i2c_decode()
        self.assertIn("BUS:B1:I2C:RWINADDR 0", cmds)
        cmds = instrument.cmd_setup_i2c_decode(
            model="MDO34", include_rw=True)
        self.assertIn("BUS:B1:I2C:ADDRess:RWINClude 1", cmds)


class WildcardTrigger(unittest.TestCase):
    def test_parse_7bit(self):
        p = gui_model.parse_address_pattern("5X")
        self.assertEqual(p, {"bits": 7, "pattern": "101XXXX",
                             "display": "5X"})
        p = gui_model.parse_address_pattern("1x")
        self.assertEqual(p["pattern"], "001XXXX")
        p = gui_model.parse_address_pattern("0x5X")
        self.assertEqual(p["pattern"], "101XXXX")
        self.assertIsNone(gui_model.parse_address_pattern("50"))
        self.assertIsNone(gui_model.parse_address_pattern(""))

    def test_parse_10bit(self):
        p = gui_model.parse_address_pattern("15X")
        self.assertEqual(p["bits"], 10)
        self.assertEqual(p["pattern"], "010101XXXX")

    def test_illegal_blocked(self):
        for bad in ("9X", "5XX", "X5X5", "123X"):
            with self.assertRaises(ValueError):
                gui_model.parse_address_pattern(bad)
        # No X: exact-address path rejects non-hex too.
        with self.assertRaises(ValueError):
            gui_model.resolve_trigger("ADDRess", "5Y", "")

    def test_resolve_trigger_wildcard(self):
        trig = gui_model.resolve_trigger("ADDRess", "5X", "")
        self.assertEqual(trig["condition"], "ADDRess")
        self.assertEqual(trig["address_pattern"], "101XXXX")
        self.assertIsNone(trig["address7"])
        trig = gui_model.resolve_trigger(
            "ADDRANDDATA", "1X", "17")
        self.assertEqual(trig["condition"], "ADDRANDDATA")
        self.assertEqual(trig["data"], [0x17])
        # Blank still not written -> START.
        trig = gui_model.resolve_trigger("ADDRess", "", "")
        self.assertEqual(trig["condition"], "STARt")
        self.assertIsNone(trig["address_pattern"])

    def test_instrument_pattern_command(self):
        cmds = instrument.cmd_setup_i2c_trigger(
            address_pattern="101XXXX")
        self.assertIn(
            "TRIGger:A:BUS:B1:I2C:ADDRess:MODe ADDR7", cmds)
        self.assertIn(
            'TRIGger:A:BUS:B1:I2C:ADDRess:VALue "101XXXX"',
            cmds)
        cmds = instrument.cmd_setup_i2c_trigger(
            address_pattern="010101XXXX", data=[0x17])
        self.assertIn(
            "TRIGger:A:BUS:B1:I2C:CONDition ADDRANDDATA", cmds)
        self.assertIn(
            "TRIGger:A:BUS:B1:I2C:ADDRess:MODe ADDR10", cmds)
        with self.assertRaises(ValueError):
            instrument.cmd_setup_i2c_trigger(
                address_pattern="101XX")
        with self.assertRaises(ValueError):
            instrument.cmd_setup_i2c_trigger(
                address7=0x50, address_pattern="101XXXX")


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
