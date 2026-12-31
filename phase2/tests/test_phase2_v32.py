#!/usr/bin/env python3
"""v32 tests (Developer, 2026-12-23): model-support judgement fix.

Maintainer ruling: same-manual-family models (2/4/5 Series MSO
incl. non-B, plus MDO32/MDO34 on the MDO3 path) must not be
hard-blocked before measurement for being unverified -- they
run and are labelled 尚未實機驗證 (GUI / HTML / live_meta).
Hard refusal only for non-Tektronix and unknown-family models
(e.g. DPO1), with reason + next step. Verified: MSO46B/MSO24.
v33 update (Maintainer 2026-12-23): MSO58B also live-verified;
2/4/5 Series MSO count as series-verified via representatives
MSO24/MSO46B/MSO58B (no unverified label on same-series
models); MDO32/MDO34 stay unverified.
v34 update (Maintainer 2026-12-23): MDO34 live-verified as the
3 Series MDO representative, so MDO32/MDO34 are now verified
and carry no unverified label; expectations below updated.
"""
import os
import sys
import tempfile
import unittest


_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import i2c_phase1 as p1  # noqa: E402
import gui_model  # noqa: E402
import html_report  # noqa: E402
import instrument  # noqa: E402
from acquisition import Stage1Flow, FlowError  # noqa: E402
from capability import (CapabilityProfile, MODEL_TABLE,  # noqa: E402
                        SUPPORTED_MODELS, UnknownModelError,
                        unsupported_model_message,
                        unverified_notice, verification_status)
from fake_session import FakeSession, fake_idn  # noqa: E402

I2C_ALL = os.path.join(_GOAL, "files", "example_waveforms",
                       "i2c_ALL.csv")
ALL_MODELS = ("MSO22", "MSO24", "MSO44", "MSO44B", "MSO46",
              "MSO46B", "MSO54", "MSO54B", "MSO56", "MSO56B",
              "MSO58", "MSO58B", "MDO32", "MDO34")


def _load(scale=0.2):
    t, ch = p1.load_tek_merged(I2C_ALL)
    return t * scale, ch


def _run_flow(model, scale=0.2, **kw):
    t, ch = _load(scale)
    fake = FakeSession(t, ch[1], ch[2], idn=fake_idn(model),
                       record_length_cap=10000000, **kw)
    flow = Stage1Flow(fake, CapabilityProfile(), trigger="bus",
                      window_us=400)
    try:
        t_live, ch_live = flow.run()
    finally:
        flow.step13_disconnect()
    return flow, fake, t_live, ch_live


class TestCapabilityTable(unittest.TestCase):
    def test_all_14_models_supported(self):
        self.assertEqual(set(SUPPORTED_MODELS), set(ALL_MODELS))
        for model in ALL_MODELS:
            cap = CapabilityProfile().identify(fake_idn(model))
            self.assertEqual(cap.model, model)
            self.assertIsNone(unsupported_model_message(model))

    def test_verification_status_single_source(self):
        # v34 series-level: four representatives verified_live
        # (MSO24/MSO46B/MSO58B/MDO34); every supported model is
        # series-verified for labelling, MDO32 via MDO34.
        for model in ("MSO24", "MSO46B", "MSO58B", "MDO34"):
            self.assertTrue(MODEL_TABLE[model]["verified_live"],
                            model)
        for model in ALL_MODELS:
            self.assertEqual(verification_status(model),
                             "verified", model)
            self.assertIsNone(unverified_notice(model), model)

    def test_hislip_claims(self):
        hislip = {m for m in ALL_MODELS
                  if MODEL_TABLE[m]["hislip"]}
        self.assertEqual(
            hislip,
            {"MSO22", "MSO24", "MSO44B", "MSO46B", "MSO54B",
             "MSO56B", "MSO58B"})

    def test_dpo1_hard_blocked_with_reason(self):
        msg = unsupported_model_message("DPO1")
        self.assertIn("尚未支援", msg)
        self.assertIn("指令手冊家族不明", msg)
        self.assertIn("Programmer", msg)
        with self.assertRaises(UnknownModelError):
            CapabilityProfile().identify(
                "TEKTRONIX,DPO1,C1,CF:91.1CT FV:1.0")

    def test_non_tektronix_hard_blocked(self):
        with self.assertRaises(UnknownModelError) as cm:
            CapabilityProfile().identify(
                "KEYSIGHT,DSOX1204G,CN1,1.0")
        self.assertIn("不是 Tektronix", str(cm.exception))

    def test_gui_rows_unverified_runnable_not_blocked(self):
        # v34: representatives and same-series models (incl.
        # MDO32/MDO34 via MDO34) carry no unverified label.
        for model in ("MSO58B", "MSO22", "MSO44", "MSO54B",
                      "MDO32", "MDO34"):
            rows = gui_model.instrument_rows([{
                "model": model, "vendor": "TEKTRONIX",
                "interface": "USB", "resource": "USB0::x::INSTR",
                "reachable": True, "primary": True}])
            self.assertTrue(rows[0]["supported"], model)
            self.assertNotIn("尚未實機驗證", rows[0]["label"],
                             model)
        rows = gui_model.instrument_rows([{
            "model": "DPO1", "vendor": "TEKTRONIX",
            "interface": "USB", "resource": "USB0::y::INSTR",
            "reachable": True, "primary": True}])
        self.assertFalse(rows[0]["supported"])
        self.assertIn("尚未支援", rows[0]["label"])


class TestMdo3Translation(unittest.TestCase):
    def test_decode_trigger_bandwidth_horizontal(self):
        decode = instrument.cmd_setup_i2c_decode(model="MDO34")
        self.assertIn("BUS:THReshold:CH1 2.5", decode)
        self.assertIn("BUS:B1:STATE ON", decode)
        self.assertFalse(any("ADDNew" in c or "RWINADDR" in c
                             or "WAVEView" in c for c in decode))
        trig = instrument.cmd_setup_i2c_trigger(
            address7=0x50, data=[0x17], model="MDO34")
        self.assertIn(
            "TRIGger:A:BUS:B1:I2C:ADDRess:TYPe USER", trig)
        cond = instrument.cmd_setup_i2c_condition_trigger(
            "DATa", model="MDO34")
        self.assertTrue(any(c.endswith("CONDition DATA")
                            for c in cond))
        self.assertEqual(
            instrument.cmd_channel_bandwidth(
                1, "20mhz", model="MDO34"),
            "CH1:BANdwidth 20E6")
        horiz = instrument.cmd_setup_horizontal(
            625000, 40e-6, model="MDO34")
        self.assertIn("HORizontal:RECOrdlength 1000000", horiz)
        self.assertFalse(any("HORizontal:MODe" in c for c in horiz))
        self.assertEqual(instrument.cmd_clear_state("MDO34"),
                         ["*CLS"])
        self.assertEqual(
            instrument.cmd_save_event_table(model="MDO34"),
            ['SAVe:EVENTtable:BUS1 "TEK000.CSV"'])

    def test_mdo_wfmoutpre_bare_parse(self):
        reply = ('2;16;BINARY;RI;LSB;"Ch1, DC coupling, '
                 '100.0mV/div, 10000 points, Sample mode";'
                 '10000;Y;LINEAR;"s";4.0000E-9;-20.0000E-6;0;'
                 '"V";4.0000E-3;0.0E+0;0.0E+0')
        pre = instrument.parse_wfmoutpre(reply)
        self.assertEqual(pre["NR_PT"], 10000)
        self.assertEqual(pre["BYT_OR"], "LSB")


class TestFullFlows(unittest.TestCase):
    def test_mso58b_runs_and_report_labelled_verified(self):
        flow, fake, t_live, ch_live = _run_flow("MSO58B")
        self.assertEqual(flow.live_meta["model"], "MSO58B")
        self.assertEqual(
            flow.live_meta["verification_status"], "verified")
        self.assertFalse(
            [s for s in flow.log.steps
             if s["status"] == "failed"])
        from run_live import finish_live_run
        with tempfile.TemporaryDirectory() as tmp:
            out = finish_live_run(
                flow, t_live, ch_live, 5.0, "Fm", tmp,
                source_label="LIVE (FakeSession MSO58B)",
                cap=flow.cap, stem="live_mso58b")
            meta = out["live_meta"]
            self.assertEqual(meta["verification_status"],
                             "verified")
            html_path = os.path.join(tmp, "r.html")
            items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
            html_report.generate_html_report(
                html_path, "r", out["results"], out["detail"],
                items, "Fm", 5.0, meta, {}, [], [], {})
            with open(html_path, encoding="utf-8") as f:
                text = f.read()
        self.assertIn("MSO58B", text)
        self.assertNotIn("此型號尚未實機驗證", text)
        self.assertIsNone(
            gui_model.result_unverified_notice(meta))

    def test_verified_models_have_no_unverified_label(self):
        # Representatives + same-series models (v33).
        for model in ("MSO46B", "MSO24", "MSO58B", "MSO22",
                      "MSO44B", "MSO56"):
            flow, _fake, _t, _ch = _run_flow(model)
            self.assertEqual(
                flow.live_meta["verification_status"],
                "verified", model)
            self.assertIsNone(
                gui_model.result_unverified_notice(
                    flow.live_meta))

    def test_mdo34_runs_full_round_mdo_path_only(self):
        # dt 3.2ns * 0.125 = 0.4ns matches 1M pts / 400us.
        flow, fake, _t, _ch = _run_flow(
            "MDO34", scale=0.125)
        self.assertEqual(flow.live_meta["model"], "MDO34")
        # v34: MDO34 is the verified 3 Series representative.
        self.assertEqual(
            flow.live_meta["verification_status"], "verified")
        self.assertFalse(
            [s for s in flow.log.steps
             if s["status"] == "failed"],
            flow.log.steps)
        written = [c for d, c in fake.log if d == ">"]
        for needle in ("SELect:CH1 ON", "BUS:B1:STATE ON",
                       "BUS:THReshold:CH1 2.5",
                       "HORizontal:RECOrdlength 1000000",
                       "TRIGger:A:BUS:B1:I2C:ADDRess:TYPe USER"):
            self.assertIn(needle, written)
        for banned in ("LICense:LIST?", "MEASUrement:DELETEALL",
                       "BUS:ADDNew", "DISPlay:GLOBal",
                       "HORizontal:MODe"):
            self.assertFalse(
                any(banned in c for c in written), banned)
        self.assertNotIn("DATa:SOUrce:AVAILable?",
                         [c for c in written])

    def test_mdo34_bandwidth_20mhz_uses_hz(self):
        t, ch = _load(0.125)
        fake = FakeSession(t, ch[1], ch[2],
                           idn=fake_idn("MDO34"),
                           record_length_cap=10000000)
        flow = Stage1Flow(fake, CapabilityProfile(),
                          trigger="bus", window_us=400,
                          channel_bandwidth="20mhz")
        try:
            flow.run()
        finally:
            flow.step13_disconnect()
        written = [c for d, c in fake.log if d == ">"]
        self.assertIn("CH1:BANdwidth 20E6", written)
        self.assertNotIn("CH1:BANdwidth 20", written)

    def test_dpo1_flow_refused_before_rst(self):
        t, ch = _load()
        fake = FakeSession(
            t, ch[1], ch[2],
            idn="TEKTRONIX,DPO1,C1,CF:91.1CT FV:1.0")
        flow = Stage1Flow(fake, CapabilityProfile(),
                          trigger="bus", window_us=400)
        with self.assertRaises(FlowError) as cm:
            flow.run()
        self.assertIn("尚未支援", str(cm.exception))
        written = [c for d, c in fake.log if d == ">"]
        self.assertNotIn("*RST", written)

    def test_mdo34_stage2_run_full(self):
        from acquisition import Stage2Flow
        t, ch = _load(0.125)
        fake = FakeSession(
            t, ch[1], ch[2], idn=fake_idn("MDO34"),
            record_length_cap=10000000,
            builtin_values={"FREQUENCY": 400000.0,
                            "PERIOD": 2.5e-6,
                            "RISETIME": 50e-9,
                            "FALLTIME": 50e-9})
        flow = Stage2Flow(fake, CapabilityProfile(),
                          trigger="bus", window_us=400)
        with tempfile.TemporaryDirectory() as tmp:
            try:
                res = flow.run_full(tmp, "mdo34")
            finally:
                flow.step13_disconnect()
            self.assertTrue(os.path.exists(res["html"]))
            with open(res["html"], encoding="utf-8") as f:
                # v34: no unverified label for MDO34 any more.
                self.assertNotIn("此型號尚未實機驗證", f.read())
        written = [c for d, c in fake.log if d == ">"]
        self.assertTrue(any("SAVe:EVENTtable:BUS1" in c
                            for c in written))
        self.assertTrue(any("MEASUrement:MEAS1:TYPe FREQuency"
                            == c for c in written))
        self.assertFalse(any("DELETEALL" in c or "ADDNew" in c
                             for c in written))
        self.assertFalse(
            [s for s in flow.log.steps
             if s["status"] == "failed"])

    def test_all_models_fake_identify_and_setup(self):
        # Every supported model: identify + channel/decode/
        # trigger setup command sets build without refusal.
        for model in ALL_MODELS:
            cap = CapabilityProfile().identify(fake_idn(model))
            self.assertTrue(instrument.cmd_setup_channel(
                1, 5.0, model=model))
            self.assertTrue(instrument.cmd_setup_i2c_decode(
                model=model))
            self.assertTrue(instrument.cmd_setup_i2c_trigger(
                address7=0x50, data=[0x17], model=model))
            self.assertEqual(cap.model, model)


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
