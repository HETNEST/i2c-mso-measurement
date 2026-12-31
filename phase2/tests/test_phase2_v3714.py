"""v37.14 (Maintainer 2026-12-30): global decode radix switch.
Hex/Decimal/Binary/Octal convert Address numeric part,
Command, Data per byte, PEC; ASCII adds a Data segment;
Byte Count fixed Decimal; CSV/HTML fixed Hex; search A-F
and 0x always Hex, pure digits read in the current radix.
Attribution: radix concept PGY developer-site claim level,
ASCII "." Acute screenshot, rest project design; no PGY
consistency claimed."""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_PHASE1 = os.path.join(os.path.dirname(_PHASE2), "phase1")
for _p in (_PHASE2, _PHASE1):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import decode_colors  # noqa: E402
import decode_radix as rx  # noqa: E402
import decode_table  # noqa: E402
import gui_model  # noqa: E402
import i18n  # noqa: E402


def _i2c_row(data="A0 41 42 00 7E 7F", addr=0x50, rw="WRITE"):
    return {"packet_id": 0, "index": 1, "t_start_us": 10.0,
            "address": addr, "address_bits": 7,
            "address_hex": "%02X" % addr,
            "address_7bit": addr, "address_byte": "A0",
            "rw": rw, "data_hex": data,
            "ack_flags": " ".join(["ACK"] * len(data.split())),
            "error": "", "fail_items": [],
            "search_text": "pkt 0 index 1 50 50h 80 a0 a0h "
                           "50:write " + data.lower() + " ack"}


def _smbus_row():
    return {"packet_id": 0, "index": 1, "t_start_us": 1000.0,
            "t_stop_us": 2000.0, "address": 0x50,
            "address_bits": 7, "address_hex": "50",
            "address_7bit": 0x50, "address_byte": "A0",
            "rw": "WRITE", "data_hex": "A0 17 11 41 42 3C",
            "ack_flags": "ACK ACK ACK ACK ACK ACK",
            "error": "", "fail_items": [],
            "search_text": "pkt 0 50 a0 block write 50 wr:0 17 "
                           "11 41 42 3c",
            "smbus": {"protocol_type": "Block Write",
                      "address": "50", "rdwr": "WR:0",
                      "command": "17", "byte_count": "11",
                      "data": "41 42", "ack": "0 0 0 0 0 0",
                      "pec": "3C", "unframed": "",
                      "error": ""}}


class FormatValue(unittest.TestCase):
    def test_widths(self):
        self.assertEqual(rx.format_value(0x50, "hex"), "50")
        self.assertEqual(rx.format_value(0x152, "hex", 3), "152")
        self.assertEqual(rx.format_value(0x50, "dec"), "80")
        self.assertEqual(rx.format_value(0x50, "bin"),
                         "01010000")
        self.assertEqual(rx.format_value(0x50, "oct"), "120")
        self.assertEqual(rx.format_value(0x50, "ascii"), "50")
        self.assertEqual(rx.format_value(0, "dec"), "0")

    def test_ascii_dot_rule(self):
        self.assertEqual(
            rx.ascii_text([0x41, 0x20, 0x7E, 0x7F, 0x00, 0x1F]),
            "A ~...")
        self.assertEqual(rx.format_bytes([0x41, 0x42], "ascii"),
                         "41 42 [AB]")


class I2cPresentation(unittest.TestCase):
    def test_hex_identical_to_legacy(self):
        row = _i2c_row()
        self.assertEqual(
            gui_model.format_decode_row(row, radix="hex"),
            gui_model.format_decode_row(row))

    def test_global_conversion(self):
        row = _i2c_row()
        dec = gui_model.format_decode_row(row, radix="dec")
        self.assertEqual(dec[2], "80:Write")
        self.assertEqual(dec[3], "65 66 0 126 127")
        self.assertEqual(dec[4], "--")          # Ack fixed
        binr = gui_model.format_decode_row(row, radix="bin")
        self.assertEqual(binr[2], "01010000:Write")
        self.assertTrue(binr[3].startswith("01000001 "))
        octr = gui_model.format_decode_row(row, radix="oct")
        self.assertEqual(octr[2], "120:Write")
        asc = gui_model.format_decode_row(row, radix="ascii")
        self.assertEqual(asc[2], "50:Write")    # addr stays Hex
        self.assertEqual(asc[3], "41 42 00 7E 7F [AB.~.]")

    def test_include_rw_bytes_convert(self):
        row = _i2c_row()
        cells = gui_model.format_decode_row(
            row, include_rw=True, radix="dec")
        self.assertEqual(cells[2], "160")

    def test_ascii_segment_one_color_segment(self):
        cells = gui_model.format_decode_row(
            _i2c_row(), radix="ascii")
        segs = decode_colors.segment_cells(
            cells, [c for c, _h in
                    gui_model.DECODE_DRAWER_COLUMNS])
        texts = [s["text"] for s in segs[3]]
        self.assertEqual(texts[-1], "[AB.~.]")
        self.assertTrue(all(s["field"] == "data"
                            for s in segs[3]))


class SmbusPresentation(unittest.TestCase):
    def test_legacy_hex_unchanged_without_radix(self):
        cells = gui_model.format_smbus_decode_row(_smbus_row())
        self.assertEqual(cells[5], "11")        # scope Hex form
        self.assertEqual(cells[2], "50")

    def test_global_and_byte_count_decimal(self):
        row = _smbus_row()
        for radix, addr, cmd, data, pec in (
                ("hex", "50", "17", "41 42", "3C"),
                ("dec", "80", "23", "65 66", "60"),
                ("bin", "01010000", "00010111",
                 "01000001 01000010", "00111100"),
                ("oct", "120", "027", "101 102", "074"),
                ("ascii", "50", "17", "41 42 [AB]", "3C")):
            cells = gui_model.format_smbus_decode_row(
                row, radix=radix)
            self.assertEqual(cells[2], addr, radix)
            self.assertEqual(cells[4], cmd, radix)
            self.assertEqual(cells[5], "17", radix)  # dec fixed
            self.assertEqual(cells[6], data, radix)
            self.assertEqual(cells[8], pec, radix)
            self.assertEqual(cells[1], "Block Write")
            self.assertEqual(cells[3], "WR:0")
            self.assertEqual(cells[7], "0 0 0 0 0 0")


class SearchRadix(unittest.TestCase):
    def setUp(self):
        self.rows = [_i2c_row(),
                     _i2c_row(data="A1 10", rw="READ"),
                     _i2c_row(data="F2 52 10")]
        self.rows[1].update(packet_id=1, index=2)
        self.rows[2].update(packet_id=2, index=3)

    def test_af_and_0x_same_all_modes(self):
        for q in ("A0", "A1", "F2", "0x50"):
            want = [r["index"] for r in
                    decode_table.search(self.rows, q, "hex")]
            for radix in rx.RADIXES:
                got = [r["index"] for r in
                       decode_table.search(self.rows, q, radix)]
                self.assertEqual(got, want, (q, radix))

    def test_pure_digits_read_in_radix_same_value_same_rows(self):
        # 0x50 = 80 dec = 01010000 bin = 120 oct.
        base = [r["index"] for r in
                decode_table.search(self.rows, "50", "hex")]
        for q, radix in (("80", "dec"), ("01010000", "bin"),
                         ("120", "oct")):
            got = [r["index"] for r in
                   decode_table.search(self.rows, q, radix)]
            self.assertEqual(got, base, (q, radix))

    def test_invalid_digits_no_hit(self):
        self.assertEqual(
            decode_table.search(self.rows, "129", "oct"), [])
        self.assertEqual(
            decode_table.search(self.rows, "102", "bin"), [])

    def test_ascii_text_search(self):
        got = decode_table.search(self.rows, "AB", "ascii")
        self.assertEqual([r["index"] for r in got], [1])
        got = decode_table.search(self.rows, "B.", "ascii")
        self.assertEqual([r["index"] for r in got], [1])

    def test_smbus_command_pec_values_searchable(self):
        rows = [_smbus_row()]
        self.assertEqual(len(decode_table.search(
            rows, "23", "dec")), 1)      # command 0x17
        self.assertEqual(len(decode_table.search(
            rows, "60", "dec")), 1)      # PEC 0x3C


class FixedHexSurfaces(unittest.TestCase):
    def test_html_note_and_i18n(self):
        for lang in ("zh", "en"):
            i18n.set_language(lang)
            self.assertIn("Hex",
                          i18n.t("html_report.decode_radix_note"))
            self.assertTrue(i18n.t("gui_app.decode_radix"))
            self.assertIn("Hex",
                          i18n.t("gui_app.decode_radix_note")
                          % "Hex")
        i18n.set_language("zh")

    def test_gui_source_wiring(self):
        with open(os.path.join(_PHASE2, "gui_app.py"),
                  encoding="utf-8") as f:
            src = f.read()
        self.assertIn('"decode_radix": "hex"', src)
        self.assertIn("radix=state[\"decode_radix\"]", src)
        # CSV export carries no radix (always Hex).
        csv_part = src.split("def export_decode_csv")[1] \
            .split("def render_results")[0]
        self.assertNotIn("radix=", csv_part)
        # Radix never persisted into settings.
        with open(os.path.join(_PHASE2, "settings.py"),
                  encoding="utf-8") as f:
            self.assertNotIn("radix", f.read())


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
