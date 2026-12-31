#!/usr/bin/env python3
"""GUI wiring tests (Developer, 2026-12-14): gui_model logic, trigger
conditions STOP/REPEATstart/ACKMISS through the fake flow, result
rows, offline runner. Headless — no tkinter, no instrument."""
import os
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import i2c_phase1 as p1
import gui_model
from gui_model import MeasurementSettings, resolve_trigger
from acquisition import Stage1Flow
from capability import CapabilityProfile
from fake_session import FakeSession
from instrument import (cmd_setup_i2c_condition_trigger,
                        I2C_TRIGGER_CONDITIONS)
from live_measure import measure_live

I2C_ALL = os.path.join(_GOAL, "files", "example_waveforms",
                       "i2c_ALL.csv")


class TestTriggerResolve(unittest.TestCase):
    def test_blank_fields_not_written(self):
        r = resolve_trigger("位址＋資料 Address+Data", "", "")
        self.assertEqual(r["condition"], "STARt")
        r = resolve_trigger("位址＋資料 Address+Data", "50", "")
        self.assertEqual((r["condition"], r["address7"], r["data"]),
                         ("ADDRess", 0x50, None))
        r = resolve_trigger("位址＋資料 Address+Data", "", "17 3E")
        self.assertEqual((r["condition"], r["data"]),
                         ("DATa", [0x17, 0x3E]))
        r = resolve_trigger("位址 Address", "", "17")
        self.assertEqual(r["condition"], "STARt")
        r = resolve_trigger("停止條件 STOP", "50", "17")
        self.assertEqual((r["condition"], r["address7"], r["data"]),
                         ("STOP", None, None))

    def test_hex_validation(self):
        with self.assertRaises(ValueError):
            resolve_trigger("位址 Address", "ZZ", "")
        # >0x7F is a 10-bit address now (Maintainer 2026-12-14).
        r = resolve_trigger("位址 Address", "80", "")
        self.assertEqual((r["address7"], r["address10"]),
                         (None, 0x80))
        with self.assertRaises(ValueError):
            resolve_trigger("位址 Address", "400", "")
        with self.assertRaises(ValueError):
            resolve_trigger("資料 Data", "", "1FF")
        self.assertEqual(
            resolve_trigger("資料 Data", "", "173E")["data"],
            [0x17, 0x3E])


class TestSettingsModel(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))),
        "files", "example_waveforms", "i2c_ALL.csv")),
        "i2c_ALL.csv not in public copy")
    def test_defaults_and_validation(self):
        s = MeasurementSettings()
        self.assertEqual((s.window_us, s.mode, s.vdd), (400, "Fm", 5.0))
        self.assertAlmostEqual(s.vil, 1.5)
        self.assertAlmostEqual(s.vih, 3.5)
        self.assertTrue(s.validate())  # no instrument yet
        s.resource = "USB0::x::INSTR"
        # Selected but 連線 not pressed: live capture blocked
        # (Maintainer ruling 2026-12-14 16:10).
        self.assertTrue(any("連線" in e for e in s.validate()))
        s.connected = True
        self.assertEqual(s.validate(), [])
        s.mode = "Hs"
        self.assertTrue(any("Hs" in e for e in s.validate()))
        s.mode = "Fm"
        s.source = "offline"
        self.assertFalse(s.trigger_enabled)
        self.assertTrue(s.validate())  # no file
        s.file_path = I2C_ALL
        self.assertEqual(s.validate(), [])


class TestConnectionMachine(unittest.TestCase):
    """Maintainer ruling 2026-12-14 16:10: dropdown selects only;
    連線 connects; 中斷 forces disconnect (even mid-measure);
    offline unaffected."""

    def test_state_machine(self):
        m = gui_model.ConnectionMachine()
        self.assertFalse(m.can_measure("live"))
        self.assertTrue(m.can_measure("offline"))
        with self.assertRaises(ValueError):
            m.begin_measure("live")
        m.select("USB0::x::INSTR")
        self.assertFalse(m.can_measure("live"))  # not connected yet
        m.connect("USB0::x::INSTR", "MSO46B")
        self.assertTrue(m.can_measure("live"))
        with self.assertRaises(ValueError):
            m.select("TCPIP0::y::INSTR")  # locked while connected
        m.begin_measure("live")
        self.assertEqual(m.state, "measuring")
        self.assertTrue(m.disconnect())  # forced abort
        self.assertEqual(m.state, "disconnected")
        self.assertFalse(m.can_measure("live"))
        # Reconnect, measure, finish, plain disconnect.
        m.connect("USB0::x::INSTR", "MSO46B")
        m.begin_measure("live")
        m.end_measure()
        self.assertEqual(m.state, "connected")
        self.assertFalse(m.disconnect())
        self.assertTrue(m.can_measure("offline"))


class TestConditionTriggerFlow(unittest.TestCase):
    def test_condition_commands(self):
        for cond in I2C_TRIGGER_CONDITIONS:
            cmds = cmd_setup_i2c_condition_trigger(cond)
            self.assertIn("TRIGger:A:BUS:B1:I2C:CONDition %s" % cond,
                          cmds)
        with self.assertRaises(ValueError):
            cmd_setup_i2c_condition_trigger("BOGUS")

    def test_each_condition_runs_on_fake(self):
        t, ch = p1.load_tek_merged(I2C_ALL)
        cases = [("STARt", None, None), ("STOP", None, None),
                 ("REPEATstart", None, None),
                 ("ACKMISS", None, None),
                 ("ADDRess", 0x50, None), ("DATa", None, (0x17,)),
                 ("ADDRANDDATA", 0x50, (0x17,))]
        for cond, addr, data in cases:
            fake = FakeSession(t, ch[1], ch[2])
            flow = Stage1Flow(fake, CapabilityProfile(),
                              trigger_condition=cond,
                              bus_address7=addr, bus_data=data,
                              window_us=400)
            t_out, ch_out = flow.run()
            flow.step13_disconnect()
            self.assertEqual(len(t_out), len(t), cond)
            written = [c for d, c in fake.log if d == ">"]
            self.assertIn(
                "TRIGger:A:BUS:B1:I2C:CONDition %s" % cond, written)
            self.assertEqual(flow.live_meta["trigger"]["condition"],
                             cond)
            if cond in ("STOP", "REPEATstart", "ACKMISS", "STARt"):
                # plain conditions write no address/data values
                # (W0' trial writes its own known pair first, so
                # check the LAST condition write has no value
                # writes after it)
                idx = max(i for i, c in enumerate(written)
                          if c.endswith("CONDition %s" % cond))
                tail = written[idx:]
                self.assertFalse(
                    any("ADDRess:VALue" in c or "DATa:VALue" in c
                        for c in tail), (cond, tail))


@unittest.skipUnless(os.path.isfile(I2C_ALL), "example capture absent")
class TestResultRows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t, ch = p1.load_tek_merged(I2C_ALL)
        cls.items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        results, _detail = measure_live(t, ch[1], ch[2], 5.0, "Fm",
                                        cls.items)
        cls.rows = gui_model.result_rows(results, cls.items, "Fm")

    def test_thirteen_core_rows_nested_tr_tf(self):
        self.assertEqual([r["label"] for r in self.rows],
                         p1.TABLE11_ORDER)
        by_label = {r["label"]: r for r in self.rows}
        self.assertEqual([c["label"] for c in by_label["tr"]
                          ["children"]], ["tr(SCL)", "tr(SDA)"])
        self.assertEqual([c["label"] for c in by_label["tf"]
                          ["children"]], ["tf(SCL)", "tf(SDA)"])
        self.assertEqual(gui_model.counts(self.rows), (10, 2, 1))

    def test_no_internal_labels_fail_reason_na_prompt(self):
        text = repr(self.rows)
        self.assertNotIn("排除", text)
        self.assertNotIn("(ACK)", text)
        by_label = {r["label"]: r for r in self.rows}
        self.assertIn("FAIL 原因", "FAIL 原因："
                      + (by_label["tf"]["fail_reason"] or ""))
        self.assertIn("低於下限", by_label["tf"]["fail_reason"])
        self.assertEqual(by_label["tBUF"]["pass_text"], "n/a")
        self.assertIn("STOP", by_label["tBUF"]["na_prompt"])
        self.assertEqual(by_label["tBUF"]["value"], "n/a")

    def test_instances_navigable_worst_flagged(self):
        by_label = {r["label"]: r for r in self.rows}
        inst = by_label["tVD;DAT"]["instances"]
        self.assertTrue(inst)
        self.assertEqual([i["t_us"] for i in inst],
                         sorted(i["t_us"] for i in inst))
        self.assertTrue(any(i.get("worst") for i in inst))

    def test_instances_carry_anchors_and_zoom_window(self):
        """Maintainer GUI feedback 2026-12-14: anchors missing, zoom
        missing. Instances carry Figure 38 anchor times; the
        zoom window centres on the instance (tr/tf +-0.6 us,
        others interval + padding, clamped to the capture)."""
        by_label = {r["label"]: r for r in self.rows}
        inst = next(i for i in by_label["tVD;DAT"]["instances"]
                    if i.get("worst"))
        self.assertIsNotNone(inst["t0_us"])
        self.assertIsNotNone(inst["t1_us"])
        self.assertLess(inst["t0_us"], inst["t1_us"])
        lo, hi = gui_model.zoom_window("tVD;DAT", inst,
                                       -100.0, 400.0)
        self.assertLessEqual(lo, inst["t0_us"])
        self.assertGreaterEqual(hi, inst["t1_us"])
        self.assertLess(hi - lo, 400.0)
        tr_inst = {"t_us": 100.0, "t0_us": 99.9, "t1_us": 100.1}
        self.assertEqual(
            gui_model.zoom_window("tr", tr_inst, 0.0, 400.0),
            (99.4, 100.6))
        # Clamped at capture edges.
        edge = {"t_us": 0.2, "t0_us": 0.1, "t1_us": 0.3}
        self.assertEqual(
            gui_model.zoom_window("tf", edge, 0.0, 400.0)[0], 0.0)


@unittest.skipUnless(os.path.isfile(I2C_ALL), "example capture absent")
class TestOfflineRunner(unittest.TestCase):
    def test_offline_measurement_outputs(self):
        import gui_app
        s = MeasurementSettings()
        s.source = "offline"
        s.file_path = I2C_ALL
        with tempfile.TemporaryDirectory() as tmp:
            out = gui_app.run_offline_measurement(s, outdir=tmp)
            self.assertTrue(os.path.isfile(out["csv"]))
            rows = gui_model.result_rows(out["results"],
                                         out["items"], "Fm")
            self.assertEqual(gui_model.counts(rows), (10, 2, 1))
            preview = gui_model.decimate_preview(
                out["t"], out["scl"], out["sda"], max_points=500)
            self.assertLessEqual(len(preview), 500)
            self.assertTrue(preview)


class TestAnchorsScaleDecode(unittest.TestCase):
    """Maintainer 2026-12-14 16:41 vs web GUI: anchors ON VIH/VIL,
    horizontal-scale control, protocol decode overlay."""

    def test_anchor_points_on_thresholds(self):
        a = gui_model.anchor_points(
            "fSCL", {"t0_us": 10.0, "t1_us": 14.8})
        self.assertEqual(
            [(x["line"], x["frac"], x["label"]) for x in a],
            [("SCL", 0.3, "SCL ↑ 0.3×VDD")] * 2)
        a = gui_model.anchor_points(
            "tHD;STA", {"t0_us": 1.0, "t1_us": 3.5})
        self.assertEqual([(x["line"], x["frac"]) for x in a],
                         [("SDA", 0.3), ("SCL", 0.7)])
        # tf: engine stores t0=@0.3 time, t1=@0.7 time; markers
        # come out in time order @0.7 -> @0.3 on the own line.
        a = gui_model.anchor_points(
            "tf", {"t0_us": 2.0, "t1_us": 1.99, "line": "SDA"})
        self.assertEqual([(x["t_us"], x["frac"]) for x in a],
                         [(1.99, 0.7), (2.0, 0.3)])
        # tVD end anchor threshold resolved by sampling.
        a = gui_model.anchor_points(
            "tVD;ACK", {"t0_us": 1.0, "t1_us": 1.1})
        self.assertIsNone(a[1]["frac"])
        self.assertEqual(gui_model.snap_threshold(1.4, 5.0), 0.3)
        self.assertEqual(gui_model.snap_threshold(3.6, 5.0), 0.7)

    def test_horizontal_scale_steps_and_window(self):
        steps = gui_model.scale_steps_us_per_div()
        self.assertIn(2.0, steps)
        self.assertEqual(gui_model.scale_label(2.0), "2 µs/div")
        self.assertEqual(gui_model.scale_label(0.5), "500 ns/div")
        self.assertEqual(gui_model.fit_us_per_div(400.0), 50.0)
        self.assertEqual(
            gui_model.view_window(100.0, 2.0, 0.0, 400.0),
            (90.0, 110.0))
        # Clamped at edges; wider than capture -> full capture.
        self.assertEqual(
            gui_model.view_window(5.0, 2.0, 0.0, 400.0),
            (0.0, 20.0))
        self.assertEqual(
            gui_model.view_window(100.0, 100.0, 0.0, 400.0),
            (0.0, 400.0))

    @unittest.skipUnless(os.path.isfile(I2C_ALL),
                         "example capture absent")
    def test_decode_marks_events_bytes_density(self):
        import gui_app
        s = MeasurementSettings()
        s.source = "offline"
        s.file_path = I2C_ALL
        with tempfile.TemporaryDirectory() as tmp:
            out = gui_app.run_offline_measurement(s, outdir=tmp)
        t = out["t"]
        full = (float(t[0]) * 1e6, float(t[-1]) * 1e6)
        # Zoomed on the first transaction: full decode visible —
        # START, address byte 0x50 W, data bytes, ACK flags, Sr,
        # STOP (i2c_ALL: A0 17 Sr A1 3E NACK STOP).
        marks = gui_model.decode_marks(
            out["detail"], -100.0, 130.0, 900)
        kinds = [m["kind"] for m in marks]
        self.assertIn("start", kinds)
        self.assertIn("sr", kinds)
        self.assertIn("stop", kinds)
        labels = [m["label"] for m in marks]
        self.assertIn("50:Write", labels)
        self.assertIn("50:Read", labels)
        self.assertIn("17", labels)
        self.assertIn("ack", kinds)
        self.assertIn("nack", kinds)
        addr = next(m for m in marks if m["label"] == "50:Write")
        self.assertTrue(addr["show_label"])
        # Full-capture density: byte labels suppressed, marks
        # still bounded (no smear).
        dense = gui_model.decode_marks(
            out["detail"], full[0], full[1], 200)
        self.assertTrue(all(
            not m.get("show_label") for m in dense
            if m["kind"] in ("addr", "data")))
        self.assertLess(len(dense), len(marks) + 40)


def _synth_i2c(segments):
    """Bit-banged synthetic capture. segments: list of
    (bytes_with_ack, sr_before) — each byte (value, ack_bool);
    STOP at the end. Returns (t, scl, sda) numpy arrays, 5 V,
    ~200 kHz, clean edges (2 ns ramps via linear interp)."""
    import numpy as np
    dt = 2e-9
    half = 1.25e-6  # SCL half period
    events = []  # (t, scl, sda) breakpoints
    tcur, scl, sda = 0.0, 1, 1

    def push(dur, nscl=None, nsda=None):
        nonlocal tcur, scl, sda
        events.append((tcur, scl, sda))
        tcur += dur
        if nscl is not None:
            scl = nscl
        if nsda is not None:
            sda = nsda
        events.append((tcur, scl, sda))

    push(5e-6)
    for si, (byte_list, sr_before) in enumerate(segments):
        if si == 0:
            push(half, nsda=0)          # START
            push(half, nscl=0)
        elif sr_before:
            push(half, nsda=1)
            push(half, nscl=1)
            push(half, nsda=0)          # Sr
            push(half, nscl=0)
        for value, ack in byte_list:
            bits = [(value >> (7 - i)) & 1 for i in range(8)]
            bits.append(0 if ack else 1)
            for bit in bits:
                push(half * 0.6, nsda=bit)
                push(half, nscl=1)
                push(half, nscl=0)
    push(half, nsda=0)
    push(half, nscl=1)
    push(half, nsda=1)                  # STOP
    push(5e-6)
    tt = np.arange(0, tcur, dt)
    et = np.array([e[0] for e in events])
    scl_v = np.interp(tt, et, [e[1] * 5.0 for e in events])
    sda_v = np.interp(tt, et, [e[2] * 5.0 for e in events])
    return tt, scl_v, sda_v


class Test10Bit(unittest.TestCase):
    """Maintainer 2026-12-14 16:43: 10-bit support. No 10-bit DUT —
    synthetic offline verification (write / read / Sr-read);
    live pending a 10-bit device."""

    def _packets(self, segments):
        from packetizer import build_packets
        t, scl, sda = _synth_i2c(segments)
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        _res, detail = measure_live(t, scl, sda, 5.0, "Fm", items)
        return build_packets(detail), detail

    def test_trigger_addr10_commands(self):
        from instrument import cmd_setup_i2c_trigger
        cmds = cmd_setup_i2c_trigger(address10=0x1A5,
                                     data=[0x17])
        self.assertIn(
            "TRIGger:A:BUS:B1:I2C:ADDRess:MODe ADDR10", cmds)
        self.assertIn(
            'TRIGger:A:BUS:B1:I2C:ADDRess:VALue "0110100101"',
            cmds)
        with self.assertRaises(ValueError):
            cmd_setup_i2c_trigger(address10=0x400)
        with self.assertRaises(ValueError):
            cmd_setup_i2c_trigger(address7=0x50, address10=0x1A5)

    def test_10bit_write_synthetic(self):
        # Header 11110 01 0 = 0xF2 ACK, low 0xA5 ACK, data 17.
        built, detail = self._packets(
            [([(0xF2, True), (0xA5, True), (0x17, True)], False)])
        pkt = built["packets"][0]
        self.assertEqual(pkt["address"], 0x1A5)
        self.assertEqual(pkt["address_bits"], 10)
        self.assertIsNone(pkt["address_7bit"])
        marks = gui_model.decode_marks(detail, -10, 400, 1200)
        labels = [m["label"] for m in marks]
        self.assertIn("1A5:Write", labels)
        self.assertIn("17", labels)

    def test_10bit_sr_read_synthetic(self):
        # Write header+low, Sr, read header 0xF3, data 3E NACK.
        built, detail = self._packets([
            ([(0xF2, True), (0xA5, True)], False),
            ([(0xF3, True), (0x3E, False)], True)])
        pkt = built["packets"][0]
        segs = pkt["segments"]
        self.assertEqual(
            [(s["address"], s["address_bits"], s["direction"])
             for s in segs],
            [(0x1A5, 10, "WRITE"), (0x1A5, 10, "READ")])
        marks = gui_model.decode_marks(detail, -10, 500, 1400)
        labels = [m["label"] for m in marks]
        self.assertIn("1A5:Write", labels)
        # v36 scope presentation: Sr Read header shows
        # 79:Read (backend segment stays 0x1A5/10-bit above).
        self.assertIn("79:Read", labels)
        self.assertIn("Sr", labels)

    def test_reserved_0x79_nack_stays_7bit(self):
        # G6-2: 0xF2 NACK = 7-bit reserved 0x79 frame, NOT a
        # 10-bit header (header must ACK to continue).
        built, detail = self._packets(
            [([(0xF2, False)], False)])
        pkt = built["packets"][0]
        self.assertEqual(pkt["address"], 0x79)
        self.assertEqual(pkt["address_bits"], 7)
        self.assertEqual(pkt["address_7bit"], 0x79)
        marks = gui_model.decode_marks(detail, -10, 300, 1000)
        self.assertIn("79:Write", [m["label"] for m in marks])


if __name__ == "__main__":
    unittest.main()


class TestOfflinePairImport(unittest.TestCase):
    """Maintainer 2026-12-14 17:29: CSV merged or ch1/ch2 pair; WFM
    single-channel files must pair-import with the same UX."""

    def _touch(self, tmp, name, content=b""):
        path = os.path.join(tmp, name)
        with open(path, "wb") as f:
            f.write(content)
        return path

    def test_channel_from_filename(self):
        from wfm_isf import channel_from_filename
        for name, ch in (("ch1.wfm", 1), ("ch2.csv", 2),
                         ("Temp_ch1.WFM", 1), ("Temp_ch2.WFM", 2),
                         ("live_S1_20261214_ch1.WFM", 1),
                         ("CH2.isf", 2), ("scl.csv", 1),
                         ("sda.csv", 2), ("all_wfm.csv", None),
                         ("Tek001_ALL.csv", None),
                         ("waveform.wfm", None)):
            self.assertEqual(channel_from_filename(name), ch, name)

    def test_auto_pair_wfm_and_csv(self):
        from wfm_isf import resolve_offline_files
        with tempfile.TemporaryDirectory() as tmp:
            c1 = self._touch(tmp, "Temp_ch1.WFM", b"\x00\x00:WFM#003")
            c2 = self._touch(tmp, "Temp_ch2.WFM", b"\x00\x00:WFM#003")
            r = resolve_offline_files(c2)  # pick CH2 first
            self.assertEqual(r["status"], "pair")
            self.assertEqual(r["files"], [c1, c2])  # SCL first
            a = self._touch(tmp, "ch1.csv",
                            b"Labels,\n0,0\n")
            b = self._touch(tmp, "ch2.csv",
                            b"Labels,\n0,0\n")
            r = resolve_offline_files(a)
            self.assertEqual((r["status"], r["files"]),
                             ("pair", [a, b]))

    def test_needs_pair_and_channel_confirm(self):
        from wfm_isf import (resolve_offline_files,
                             confirm_offline_pair)
        with tempfile.TemporaryDirectory() as tmp:
            lone = self._touch(tmp, "ch1.wfm", b"\x00\x00:WFM#003")
            r = resolve_offline_files(lone)
            self.assertEqual(
                (r["status"], r["have_channel"],
                 r["missing_channel"]), ("needs_pair", 1, 2))
            anon = self._touch(tmp, "waveform.wfm", b"\x00\x00:WFM#003")
            r = resolve_offline_files(anon)
            self.assertEqual(r["status"],
                             "needs_channel_confirm")
            r = confirm_offline_pair(anon, 2)
            self.assertEqual(
                (r["status"], r["missing_channel"]),
                ("needs_pair", 1))

    def test_merged_csv_still_single_pick(self):
        from wfm_isf import resolve_offline_files
        with tempfile.TemporaryDirectory() as tmp:
            merged = self._touch(
                tmp, "all_wfm.csv",
                b"Model,MSO46B\nLabels,,\nTIME,CH1,CH2\n"
                b"0,0,0\n1e-6,5,5\n")
            r = resolve_offline_files(merged)
            self.assertEqual((r["status"], r["files"]),
                             ("merged", [merged]))

    def test_pair_alignment_errors_explicit(self):
        from wfm_isf import (load_offline_pair,
                             UnsupportedFormatError)
        with tempfile.TemporaryDirectory() as tmp:
            def single(name, rows):
                return self._touch(
                    tmp, name,
                    ("Labels,\n" + "".join(
                        "%g,%g\n" % r for r in rows)).encode())
            a = single("ch1.csv", [(0, 0), (1e-6, 5), (2e-6, 0)])
            ok = single("ch2.csv", [(0, 5), (1e-6, 0), (2e-6, 5)])
            t, ch = load_offline_pair(a, ok)
            self.assertEqual(len(t), 3)
            fewer = single("ch2b.csv", [(0, 5), (1e-6, 0)])
            with self.assertRaisesRegex(
                    UnsupportedFormatError, "點數不一致"):
                load_offline_pair(a, fewer)
            coarse = single("ch2c.csv",
                            [(0, 5), (2e-6, 0), (4e-6, 5)])
            with self.assertRaisesRegex(
                    UnsupportedFormatError, "取樣間隔不一致"):
                load_offline_pair(a, coarse)
            shifted = single("ch2d.csv", [(1e-6, 5), (2e-6, 0),
                                          (3e-6, 5)])
            with self.assertRaisesRegex(
                    UnsupportedFormatError, "起點不一致"):
                load_offline_pair(a, shifted)

    def test_wfm_pair_loads_when_parser_available(self):
        import glob as _glob
        _hits = _glob.glob(os.path.join(
            _GOAL, "files", "reference-repos", "*",
            "examples", "sample_waveforms", "test_sine.wfm"))
        sine = _hits[0] if _hits else os.path.join(
            _GOAL, "files", "reference-repos", "test_sine.wfm")
        if not os.path.isfile(sine):
            self.skipTest("sample wfm absent")
        import shutil
        from wfm_isf import (load_offline_any,
                             UnsupportedFormatError)
        with tempfile.TemporaryDirectory() as tmp:
            c1 = os.path.join(tmp, "Temp_ch1.WFM")
            c2 = os.path.join(tmp, "Temp_ch2.WFM")
            shutil.copy(sine, c1)
            shutil.copy(sine, c2)
            try:
                t, ch = load_offline_any(c2)  # auto-pair, ordered
            except UnsupportedFormatError as e:
                if "tm_data_types" in str(e):
                    self.skipTest("tm_data_types not installed")
                raise
            self.assertGreater(len(t), 0)
            self.assertEqual(len(ch[1]), len(ch[2]))

    def test_settings_pair_validation_and_summary(self):
        s = MeasurementSettings()
        s.source = "offline"
        with tempfile.TemporaryDirectory() as tmp:
            c1 = self._touch(tmp, "ch1.wfm", b"\x00\x00:WFM#003")
            s.file_path = c1
            s.file_path2 = os.path.join(tmp, "ch2.wfm")
            self.assertTrue(any("配對" in e
                                for e in s.validate()))
            self._touch(tmp, "ch2.wfm", b"x")
            self.assertEqual(s.validate(), [])
            self.assertIn("ch1.wfm + ch2.wfm",
                          s.summary_lines()[0])


class TestPanAndSplitter(unittest.TestCase):
    """Maintainer 2026-12-14 17:40: drag-pan the preview, draggable
    splitter between waveform and results table."""

    def test_pan_view_direction_and_clamp(self):
        # Drag right -> window moves earlier (content follows).
        self.assertEqual(
            gui_model.pan_view((100.0, 200.0), 50, 500, 0.0, 400.0),
            (90.0, 190.0))
        self.assertEqual(
            gui_model.pan_view((100.0, 200.0), -50, 500, 0.0, 400.0),
            (110.0, 210.0))
        # Clamped at both capture edges.
        self.assertEqual(
            gui_model.pan_view((10.0, 110.0), 500, 500, 0.0, 400.0),
            (0.0, 100.0))
        self.assertEqual(
            gui_model.pan_view((290.0, 390.0), -500, 500,
                               0.0, 400.0),
            (300.0, 400.0))
        # Full-capture / no view: no pan.
        self.assertEqual(
            gui_model.pan_view((0.0, 400.0), 50, 500, 0.0, 400.0),
            (0.0, 400.0))
        self.assertIsNone(
            gui_model.pan_view(None, 50, 500, 0.0, 400.0))

    def test_gui_has_pan_bindings_and_splitter(self):
        # Reskin batch replaced the draggable splitter with the
        # fixed proposal layout (banner/waveform/nav/tables);
        # drag-pan bindings must remain.
        src = open(os.path.join(_PHASE2, "gui_app.py"),
                   encoding="utf-8").read()
        self.assertIn("elec_card", src)
        self.assertIn("decode_card", src)
        self.assertIn('canvas.bind("<B1-Motion>"', src)
        self.assertIn("gui_model.pan_view", src)


class TestFigure38LaneOrder(unittest.TestCase):
    """Maintainer 2026-12-15: waveform preview follows UM10204
    Figure 38 — SDA lane on top, SCL below, decode band at the
    bottom (Maintainer 14:51); HTML/export PNGs align SDA over SCL."""

    def test_gui_lane_order_sda_over_scl(self):
        self.assertEqual(gui_model.LANE_ORDER, ("SDA", "SCL"))
        src = open(os.path.join(_PHASE2, "gui_app.py"),
                   encoding="utf-8").read()
        self.assertIn("gui_model.LANE_ORDER", src)

    def test_png_axes_sda_over_scl(self):
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        # Stage 1.7: axes are registry-lane-driven; assertions
        # (SDA over SCL) unchanged.
        lanes = p1._lane_config(p1.registry(), 5.0)
        fig, axes = p1._fig38_axes(plt, "t", lanes)
        ax_sda, ax_scl = axes
        try:
            self.assertEqual(ax_sda.get_ylabel(), "SDA (V)")
            self.assertEqual(ax_scl.get_ylabel(), "SCL (V)")
            # Top lane sits physically above the bottom lane.
            self.assertGreater(ax_sda.get_position().y0,
                               ax_scl.get_position().y0)
        finally:
            plt.close(fig)


TEK000 = os.path.join(_GOAL, "files", "example_waveforms",
                      "Tek000_ALL.csv")


class TestDecodeDrawerModel(unittest.TestCase):
    """Proposal A pure logic: row shaping, count text, jump
    window (Maintainer 2026-12-16; preflight 2026-12-17)."""

    ROW79 = {"packet_id": 1, "t_start_us": 415.245,
             "t_stop_us": 606.970, "address_7bit": 0x79,
             "address_hex": "79", "address_byte": "F2",
             "rw": "WRITE", "data_hex": "F2 02 F3 BE",
             "ack_flags": "NACK NACK NACK NACK",
             "scope_cross_check": "no_scope_decode"}

    def test_format_row_no_internal_labels_0x79_7bit(self):
        cells = gui_model.format_decode_row(self.ROW79)
        # v36 scope style (Maintainer 2026-12-23): 11110XX0 + second
        # byte compose the 10-bit address even when NACKed
        # (102:Write, second byte not in Data); Error carries
        # the scope Unexpected NACK wording. Backend row
        # (address_7bit 0x79, data_hex) is unchanged.
        self.assertEqual(
            cells, ("2", "415.24500µs", "102:Write",
                     "F3 BE", "NACK NACK NACK",
                     "Unexpected NACK on Addr(2); "
                     "Unexpected NACK on Data"))
        self.assertTrue(gui_model.decode_row_is_error(self.ROW79))
        text = " ".join(cells)
        self.assertNotIn("no_scope_decode", text)
        self.assertNotIn("scope_cross_check", text)
        self.assertNotIn("not_checked", text)

    def test_format_row_missing_fields(self):
        cells = gui_model.format_decode_row(
            {"packet_id": 0, "t_start_us": None,
             "address_hex": None, "rw": None, "data_hex": "",
             "ack_flags": ""})
        self.assertEqual(cells, ("1", "—", "—", "--", "--", "--"))

    def test_format_row_a0_a1_and_sr_strip(self):
        """v33 scope style (supersedes merged-row format):
        Address "50:Write"/"50:Read", Data = this
        transaction's data bytes only, Ack "--" when expected
        (incl. normal end-of-read NACK, not red)."""
        write = {"packet_id": 0, "index": 1, "t_start_us": 1.0,
                 "address_7bit": 0x50, "address_hex": "50",
                 "address_byte": "A0", "rw": "WRITE",
                 "data_hex": "A0 17", "ack_flags": "ACK ACK",
                 "address_byte_indexes": [0]}
        self.assertEqual(gui_model.format_decode_row(write),
                         ("1", "1.00000µs", "50:Write",
                          "17", "--", "--"))
        self.assertFalse(gui_model.decode_row_is_error(write))
        read = dict(write, index=2, rw="READ", address_byte="A1",
                    data_hex="A1 3E", ack_flags="ACK NACK")
        cells = gui_model.format_decode_row(read)
        self.assertEqual(cells[2], "50:Read")
        self.assertEqual(cells[3], "3E")
        self.assertEqual(cells[4], "--")  # end-of-read NACK
        self.assertFalse(gui_model.decode_row_is_error(read))
        # Unexpected NACKs are shown and red: write data NACK,
        # non-final read data NACK, address NACK.
        bad_write = dict(write, ack_flags="ACK NACK")
        self.assertEqual(
            gui_model.format_decode_row(bad_write)[4], "NACK")
        self.assertTrue(gui_model.decode_row_is_error(bad_write))
        bad_read = dict(read, data_hex="A1 3E 3F",
                        ack_flags="ACK NACK NACK")
        self.assertTrue(gui_model.decode_row_is_error(bad_read))
        # Address-only transaction: Data "--", never the
        # address byte masquerading as data.
        only = dict(write, data_hex="A0", ack_flags="ACK")
        self.assertEqual(gui_model.format_decode_row(only)[3:],
                         ("--", "--", "--"))

    def test_search_still_hits_a0_a1_f2(self):
        """Backend data_hex/address_byte untouched: A0/A1/F2
        search tokens keep hitting after the presentation fix."""
        import decode_table
        rows = []
        for pid, ab, dh in ((0, "A0", "A0 17 A1 3E"),
                            (1, "F2", "F2 02")):
            row = {"packet_id": pid, "t_start_us": float(pid),
                   "address_7bit": 0x50 if pid == 0 else 0x79,
                   "address_hex": "50" if pid == 0 else "79",
                   "address_byte": ab, "rw": "WRITE",
                   "data_hex": dh, "ack_flags": "ACK ACK",
                   "fail_items": [], "worst_items": []}
            row["search_text"] = decode_table._search_text(row)
            rows.append(row)
        for q, want in (("A0", [0]), ("A1", [0]), ("F2", [1])):
            self.assertEqual(
                [r["packet_id"]
                 for r in decode_table.search(rows, q)], want, q)

    def test_10bit_row_via_build_decode_rows_shows_0x1a5(self):
        """True path (Verifier finding, v24 fix): synthetic 10-bit
        packet -> gui_app._build_decode_rows -> row ->
        format_decode_row. build_decode_table alone leaves
        address_7bit/address_hex None for 10-bit, which showed
        「— W」 in the drawer; _build_decode_rows must carry the
        packet address/address_bits into the row."""
        import decode_table
        import gui_app
        t, scl, sda = _synth_i2c(
            [([(0xF2, True), (0xA5, True), (0x17, True)], False)])
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        results, detail = measure_live(t, scl, sda, 5.0, "Fm",
                                       items)
        rows = gui_app._build_decode_rows(results, detail,
                                          "no_scope_decode")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["address"], 0x1A5)
        self.assertEqual(row["address_bits"], 10)
        self.assertIsNone(row["address_7bit"])
        self.assertIsNone(row["address_hex"])
        self.assertEqual(row["data_hex"], "F2 A5 17")
        cells = gui_model.format_decode_row(row)
        self.assertEqual(cells[2], "1A5:Write")
        self.assertEqual(cells[3], "17")
        self.assertEqual(cells[4], "--")
        # Search (v36): header/low bytes hit, and the
        # presented combined 10-bit address hits too.
        self.assertEqual(len(decode_table.search(rows, "A5")), 1)
        self.assertEqual(len(decode_table.search(rows, "F2")), 1)
        self.assertEqual(len(decode_table.search(rows, "1A5")), 1)

    def test_count_text_empty_zero_hits(self):
        # v33: scope-style "N Packets Decoded" title count.
        self.assertEqual(gui_model.decode_count_text(2, 2, ""),
                         "2 Packets Decoded")
        self.assertEqual(gui_model.decode_count_text(1, 2, "79"),
                         "命中 1 / 共 2 筆（2 Packets Decoded）")
        zero = gui_model.decode_count_text(0, 2, "FF")
        self.assertIn("命中 0 / 共 2 筆", zero)
        self.assertIn("查無符合封包", zero)
        self.assertIn("0 Packets Decoded",
                      gui_model.decode_count_text(0, 0, ""))

    def test_jump_window_centres_packet_start(self):
        jump = gui_model.decode_jump_window(
            self.ROW79, -250.0, 750.0)
        self.assertAlmostEqual(jump["target_us"], 415.245)
        self.assertAlmostEqual(jump["center_us"], 415.245)
        # Long packet (191.7 us): window capped at 200 us
        # (20 us/div), not near-full-capture.
        self.assertEqual(jump["us_per_div"], 20.0)
        self.assertAlmostEqual(jump["view"][0], 315.245)
        self.assertAlmostEqual(jump["view"][1], 515.245)
        # Short packet: minimum 20 us window (2 us/div).
        short = dict(self.ROW79, t_start_us=100.0,
                     t_stop_us=105.0)
        jump = gui_model.decode_jump_window(short, 0.0, 400.0)
        self.assertEqual(jump["us_per_div"], 2.0)
        self.assertEqual(jump["view"], (90.0, 110.0))
        # Clamped at the capture edge; missing start is an error,
        # never a guessed jump.
        edge = dict(self.ROW79, t_start_us=2.0, t_stop_us=7.0)
        self.assertEqual(
            gui_model.decode_jump_window(edge, 0.0, 400.0)["view"],
            (0.0, 20.0))
        with self.assertRaises(ValueError):
            gui_model.decode_jump_window(
                {"packet_id": 0, "t_start_us": None}, 0.0, 400.0)

    def test_311_rows_format_and_search(self):
        """Tek001-sized table (311 rows): formatting + backend
        search over all rows, no paging needed."""
        import decode_table
        rows = []
        for i in range(311):
            addr = "79" if i < 84 else "50"
            row = {"packet_id": i, "t_start_us": float(i),
                   "t_stop_us": float(i) + 10.0,
                   "address_7bit": int(addr, 16),
                   "address_hex": addr, "address_byte": "F2",
                   "rw": "WRITE", "data_hex": "F2 02",
                   "ack_flags": "NACK NACK", "fail_items": [],
                   "worst_items": [],
                   "scope_cross_check": "no_scope_decode"}
            row["search_text"] = decode_table._search_text(row)
            rows.append(row)
        self.assertEqual(
            len([gui_model.format_decode_row(r) for r in rows]),
            311)
        self.assertEqual(len(decode_table.search(rows, "79")), 84)
        self.assertEqual(len(decode_table.search(rows, "")), 311)
        self.assertEqual(decode_table.search(rows, "FF"), [])

    def test_gui_drawer_wiring_source(self):
        with open(os.path.join(_PHASE2, "gui_app.py"),
                  encoding="utf-8") as f:
            src = f.read()
        # v34 i18n: labels live in i18n.py, gui_app uses keys.
        self.assertIn("gui_app.expand_decode", src)  # collapsed label
        self.assertIn('"decode_expanded": False', src)
        # Reskin batch: decode panel same-screen by default,
        # A0/A1 presentation, nav strip with worst jump.
        self.assertIn("set_decode_drawer(True)", src)
        self.assertIn("gui_app.go_to_worst", src)
        self.assertIn("apply_theme", src)
        self.assertIn("decode_table.search(rows, query,", src)
        self.assertIn("gui_model.decode_jump_window", src)
        # Jump/scale must not re-centre on the selected instance.
        self.assertIn("update_instance_nav(follow_instance=False)",
                      src)
        self.assertIn('"<<TreeviewSelect>>", on_decode_select', src)


@unittest.skipUnless(os.path.isfile(TEK000),
                     "example capture absent")
class TestDecodeDrawerWiring(unittest.TestCase):
    """Gap 1 (live passthrough) + gap 2 (offline build) with the
    preflight acceptance numbers (2026-12-17)."""

    @classmethod
    def setUpClass(cls):
        import gui_app
        cls.gui_app = gui_app
        s = MeasurementSettings()
        s.source = "offline"
        s.file_path = TEK000
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = gui_app.run_offline_measurement(
            s, outdir=cls._tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_offline_builds_decode_table_tek000(self):
        import decode_table
        rows = self.out["decode_table"]
        # v33: 2 packets -> 3 transactions (50 Write, 50
        # Read, 79 Write), Index 1..3.
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["index"] for r in rows], [1, 2, 3])
        self.assertEqual([r["packet_id"] for r in rows],
                         [0, 0, 1])
        for query, n in (("50", 2), ("79", 1), ("3E", 1),
                         ("nack", 2), ("50 nack", 1), ("FF", 0),
                         ("A0", 1), ("A1", 1), ("F2", 1),
                         ("", 3)):
            self.assertEqual(
                len(decode_table.search(rows, query)), n, query)
        hit = decode_table.search(rows, "79")[0]
        self.assertEqual(hit["packet_id"], 1)
        self.assertAlmostEqual(hit["t_start_us"], 415.25, places=2)
        self.assertEqual(hit["address_hex"], "79")  # 7-bit, G6-2
        self.assertTrue(all(
            r["scope_cross_check"] == "no_scope_decode"
            for r in rows))

    @unittest.skipUnless(os.path.isfile(I2C_ALL),
                         "example capture absent")
    def test_offline_builds_decode_table_i2c_all(self):
        import decode_table
        s = MeasurementSettings()
        s.source = "offline"
        s.file_path = I2C_ALL
        with tempfile.TemporaryDirectory() as tmp:
            out = self.gui_app.run_offline_measurement(
                s, outdir=tmp)
        rows = out["decode_table"]
        # v33: 1 packet (Write+Sr+Read) -> 2 transactions.
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(decode_table.search(rows, "50")), 2)
        self.assertEqual(len(decode_table.search(rows, "79")), 0)

    def test_offline_build_failure_surfaces_outputs_kept(self):
        """Chosen policy: no silent empty table — the error
        surfaces, but measurement CSV/JSON are already written.
        The error is a DecodeTableBuildError whose message says
        the outputs are saved (GUI title 「Decode 建表失敗」,
        not the misleading 「量測失敗」)."""
        from unittest import mock
        s = MeasurementSettings()
        s.source = "offline"
        s.file_path = TEK000
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch(
                    "packetizer.build_packets",
                    side_effect=RuntimeError("boom")):
                with self.assertRaises(
                        self.gui_app.DecodeTableBuildError) as cm:
                    self.gui_app.run_offline_measurement(
                        s, outdir=tmp)
            self.assertIn("已保存", str(cm.exception))
            self.assertIn("Decode 建表", str(cm.exception))
            self.assertIn("boom", str(cm.exception))
            self.assertTrue(os.listdir(tmp))  # csv/json saved
        with open(os.path.join(_PHASE2, "gui_app.py"),
                  encoding="utf-8") as f:
            # v34 i18n: title text is the zh value of this key.
            self.assertIn("gui_app.decode_table_build_failed",
                          f.read())

    def test_live_passthrough_and_fallback_build(self):
        # Passthrough: finish_live_run's rows pass through as-is.
        sentinel = [{"packet_id": 99}]
        self.assertIs(
            self.gui_app._live_decode_table(
                {"decode_table": sentinel}), sentinel)
        # Current finish_live_run builds no table: GUI builds it
        # from results/detail, stamped not_checked (live, no
        # scope event table fetched by the GUI flow).
        rows = self.gui_app._live_decode_table(
            {"results": self.out["results"],
             "detail": self.out["detail"]})
        self.assertEqual(len(rows), 3)  # v33 transactions
        self.assertTrue(all(
            r["scope_cross_check"] == "not_checked" for r in rows))

    def test_run_live_measurement_passes_decode_table(self):
        """End-to-end passthrough through run_live_measurement
        with a fake flow + fake finish_live_run (no instrument)."""
        from unittest import mock
        import numpy as np
        sentinel = [{"packet_id": 7, "t_start_us": 1.0}]
        t = np.array([0.0, 1e-6])
        ch = {1: np.zeros(2), 2: np.zeros(2)}

        class FakeFlow:
            def __init__(self, *a, **kw):
                pass

            def run(self):
                return t, ch

            def step13_disconnect(self):
                pass

        def fake_finish(flow, t_, ch_, vdd, mode, outdir,
                        source_label, cap=None, stem=None, **_kw):
            return {"results": {}, "detail": {},
                    "live_meta": {}, "csv": "c.csv",
                    "json": "c.json", "decode_table": sentinel}

        s = MeasurementSettings()
        s.source = "live"
        s.resource = "USB0::fake::INSTR"
        s.connected = True
        with mock.patch("acquisition.Stage1Flow", FakeFlow), \
                mock.patch("run_live.finish_live_run",
                           fake_finish), \
                mock.patch("settings.remember_resource"):
            out = self.gui_app.run_live_measurement(
                s, session=object())
        self.assertIs(out["decode_table"], sentinel)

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
