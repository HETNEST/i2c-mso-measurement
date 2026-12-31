"""v37.11 (Maintainer 2026-12-30): GUI clean layout batch 1 --
settings page three steps. Layout move only: measurement,
judgement and decode semantics unchanged. Headless tests for
the summary/geometry helpers, settings persistence, and the
control inventory (every pre-v37.11 settings control still
constructed in gui_app.py)."""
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
import i18n  # noqa: E402
import settings as settings_mod  # noqa: E402


class WindowGeometry(unittest.TestCase):
    def test_first_run_1920_baseline_near_fullscreen(self):
        w, h, x, y = gui_model.initial_window_geometry(
            1920, 1080, {})
        self.assertEqual((w, h), (1880, 1000))
        self.assertTrue(0 <= x and 0 <= y)

    def test_small_screen_fits_but_not_below_minimum(self):
        w, h, _x, _y = gui_model.initial_window_geometry(
            1366, 768, {})
        self.assertLessEqual(w, 1366)
        self.assertGreaterEqual(w, 1100)
        self.assertGreaterEqual(h, 700)

    def test_remembered_geometry_wins_and_clamps(self):
        got = gui_model.initial_window_geometry(
            1920, 1080, {"window_width": 1500,
                         "window_height": 900,
                         "window_x": 50, "window_y": 40})
        self.assertEqual(got, (1500, 900, 50, 40))
        w, h, x, y = gui_model.initial_window_geometry(
            1366, 768, {"window_width": 3000,
                        "window_height": 2000,
                        "window_x": 5000, "window_y": 5000})
        self.assertLessEqual((w, h), (1366, 768))
        self.assertLess(x, 1366)
        self.assertLess(y, 768)

    def test_settings_roundtrip_and_invalid(self):
        clean = settings_mod._clean(
            {"window_width": 1880, "window_height": 1000,
             "window_x": 20, "window_y": 40})
        self.assertEqual(
            (clean["window_width"], clean["window_height"],
             clean["window_x"], clean["window_y"]),
            (1880, 1000, 20, 40))
        clean = settings_mod._clean({"window_width": "wide",
                                     "window_x": True})
        self.assertEqual(clean["window_width"], 0)
        self.assertEqual(clean["window_x"], 0)


class SettingsSummary(unittest.TestCase):
    def setUp(self):
        i18n.set_language("zh")

    def tearDown(self):
        i18n.set_language("zh")

    def test_i2c_live_not_connected_missing(self):
        summary, missing = gui_model.build_settings_summary(
            "live", "i2c", "Fm", "5.0", "400k", "current",
            "START", 400, False, spec_label="UM10204 原版")
        for part in ("即時擷取", "I2C Fm", "VDD 5.0 V",
                     "UM10204", "START", "400 µs", "未連線"):
            self.assertIn(part, summary)
        self.assertIn("步驟 1 連線", missing)

    def test_smbus_offline_ready(self):
        summary, missing = gui_model.build_settings_summary(
            "offline", "smbus", "Fm", "5.0", "400k", "legacy",
            "Missing ACK", 50000, False,
            file_name="a.wfm + b.wfm",
            spec_label="SMBus Specification 3.3.1 原版")
        for part in ("匯入檔案", "SMBus 400 kHz", "VIH 2.10 V",
                     "Missing ACK", "50 ms", "a.wfm"):
            self.assertIn(part, summary)
        self.assertNotIn("Table", summary)
        self.assertEqual(missing, "")

    def test_missing_file_and_trigger_error(self):
        _s, missing = gui_model.build_settings_summary(
            "offline", "i2c", "Sm", "3.3", "100k", "current",
            "START", 1000, False)
        self.assertIn("選擇波形檔", missing)
        _s, missing = gui_model.build_settings_summary(
            "live", "i2c", "Fm", "5.0", "400k", "current",
            "", 400, True, model="MSO46B",
            trigger_error="bad address")
        self.assertIn("bad address", missing)

    def test_summary_english(self):
        i18n.set_language("en")
        summary, missing = gui_model.build_settings_summary(
            "live", "i2c", "Fm+", "3.3", "400k", "current",
            "STOP", 2000, True, model="MSO24")
        self.assertIn("Live capture", summary)
        self.assertIn("MSO24", summary)
        self.assertEqual(missing, "")


class ControlInventory(unittest.TestCase):
    """Every settings control from v37.10 is still constructed
    (reparented, not dropped) and the three-step skeleton,
    advanced folds, summary bar and F5 exist."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(_PHASE2, "gui_app.py"),
                  encoding="utf-8") as f:
            cls.src = f.read()

    def test_three_steps_and_folds(self):
        for key in ("gui_app.step1_title", "gui_app.step2_title",
                    "gui_app.step3_title",
                    "gui_app.adv_conn_title",
                    "gui_app.adv_spec_title",
                    "gui_app.adv_acq_title"):
            self.assertIn(key, self.src)
        self.assertIn('root.bind("<F5>"', self.src)
        self.assertIn("summary_bar", self.src)
        self.assertNotIn('root.geometry("1440x900")', self.src)

    def test_no_control_dropped(self):
        for token in (
                # step 1
                "source_var", "inst_box", "search_btn",
                "connect_btn", "disconnect_btn", "manual_entry",
                "manual_btn", "hislip_var", "file_entry",
                "file_btn", "channels_label",
                # step 2
                "protocol_var", "mode_var", "vdd_var",
                "smbus_speed_var", "smbus_vih_var",
                "spec_box_settings", "edit_limits_var",
                "spec_copy_btn_settings",
                "spec_delete_btn_settings",
                "spec_restore_btn_settings", "include_rw_var",
                # step 3
                "cond_var", "addr_entry", "data_entry",
                "window_var", "custom_window_entry",
                "bandwidth_var", "save_csv_var",
                "probe_reminder_var", "normalize_var",
                # summary/start
                "summary_label", "missing_label", "start_btn"):
            self.assertIn(token, self.src, token)

    def test_spec_labels_have_no_table_wording(self):
        for key in ("gui_app.spec",
                    "gui_app.smbus_spec_original_label",
                    "gui_app.smbus_speed_class_hint"):
            for lang in ("zh", "en"):
                self.assertNotIn(
                    "Table", i18n.STRINGS[key][lang], key)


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
