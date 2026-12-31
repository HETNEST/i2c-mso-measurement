#!/usr/bin/env python3
"""v28 tests (Developer, 2026-12-23): spec editing batch.

Maintainer rulings covered:
  * Results-page Min/Max editing behind an 編輯限值 switch
    (read-only normally); edits re-judge the existing capture
    instantly (Pass/Fail, margin, overall verdict), modified
    cells marked; Min<=Max validation, blank = no limit,
    tf formula Min shown as formula value and overridable.
  * Spec management: UM10204 original read-only, copy to
    custom to edit; multiple named profiles, switch, delete,
    one-click restore original; custom profiles are schema v2
    JSON. (Export/import deliberately not in v28.)
  * VIL/VIH ratios (0.3/0.7xVDD) not editable.
  * Export item selection: 13 default all checked, unchecked
    leave HTML/CSV, verdict counts checked only, report states
    本次報告包含 X/13 項 + unchecked names; GUI table always 13.
  * Guardrails: custom spec bannered 自訂規格：<名稱> on the
    results page and HTML, modified limits marked per item in
    HTML and CSV (CSV keeps its column/row structure),
    original-spec golden values unchanged, measurement core
    (phase1) untouched -- re-judgment recomputes worst/margin/
    Pass from the existing instance pools only.

Headless: no tkinter window, no instrument.
"""
import csv
import json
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
import html_report
import spec_profiles as sp
from settings import load_settings, update_settings

I2C_ALL = os.path.join(_GOAL, "files", "example_waveforms",
                       "i2c_ALL.csv")
MODE, VDD = "Fm", 5.0


def measure_real():
    t, ch = p1.load_tek_merged(I2C_ALL)
    items = p1.load_profile(p1.REGISTRY_PATH, VDD, MODE)
    results, detail = p1.measure(t, ch[1], ch[2], VDD, items)
    return results, detail, items


def synthetic_results():
    """All-pass synthetic record with instance pools, judged
    under the original Fm limits (tf passes via a 50 ns pool,
    unlike the real DUT)."""
    reg = sp.original_registry()
    results = {}
    values = {"fSCL": [380.0, 390.0], "tHD;STA": [1.0],
              "tLOW": [1.4, 2.0], "tHIGH": [1.0],
              "tSU;STA": [1.0], "tHD;DAT": [0.1],
              "tSU;DAT": [200.0], "tr": [100.0], "tf": [50.0],
              "tSU;STO": [1.0], "tBUF": [2.0],
              "tVD;DAT": [0.5], "tVD;ACK": [0.5]}
    for item in p1.item_order():
        lo, hi = sp.judge_limits(reg, item, MODE, VDD)
        pool = [{"value": v, "t0_us": 10.0 + i,
                 "t1_us": 10.1 + i,
                 "line": "SCL" if item in ("tr", "tf") else "SDA"}
                for i, v in enumerate(values[item])]
        scored = sorted(
            ((p1.judge(d["value"], lo, hi)[1], d["value"], d)
             for d in pool), key=lambda s: (s[0], s[1]))
        margin, value, worst_d = scored[0]
        results[item] = {
            "value": value, "margin": margin,
            "pass": margin >= 0, "n": len(pool),
            "median": value, "instances": sorted(values[item]),
            "instance_detail": pool, "per_line": None,
            "min_lim": lo, "max_lim": hi,
            "worst": {"line": worst_d["line"],
                      "instance_time_us": 10.05,
                      "instance_value": value,
                      "instance_t_lo_us": worst_d["t0_us"],
                      "instance_t_hi_us": worst_d["t1_us"]},
            "status_reason": None}
    detail = {"worst_cases": {}}
    return results, detail


class TestRejudge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results, cls.detail, cls.items = measure_real()

    def test_original_rejudge_identical_golden(self):
        new, new_detail = sp.rejudge(
            self.results, self.detail, sp.original_registry(),
            MODE, VDD)
        for item in p1.item_order():
            old, got = self.results[item], new[item]
            self.assertEqual(got["value"], old["value"], item)
            self.assertEqual(got["margin"], old["margin"], item)
            self.assertEqual(got["pass"], old["pass"], item)
            self.assertEqual(got["min_lim"], old["min_lim"], item)
            self.assertEqual(got["max_lim"], old["max_lim"], item)
            self.assertEqual(
                (got["worst"] or {}).get("instance_time_us"),
                (old["worst"] or {}).get("instance_time_us"),
                item)
        # Input record untouched.
        self.assertEqual(self.results["tLOW"]["min_lim"], 1.3)

    def test_edit_rejudges_worst_margin_verdict(self):
        results, detail = synthetic_results()
        reg = sp.apply_limit_edit(sp.original_registry(),
                                  "tLOW", MODE, 1.5, None, VDD)
        new, _ = sp.rejudge(results, detail, reg, MODE, VDD)
        # Pool [1.4, 2.0]: worst is now 1.4 (margin -0.1, Fail);
        # instance values themselves unchanged.
        self.assertEqual(new["tLOW"]["value"], 1.4)
        self.assertAlmostEqual(new["tLOW"]["margin"], -0.1)
        self.assertFalse(new["tLOW"]["pass"])
        self.assertEqual(new["tLOW"]["instances"], [1.4, 2.0])
        rows = gui_model.result_rows(
            new, sp.items_for(reg, VDD, MODE), MODE,
            modified=sp.modified_map(reg, MODE, VDD))
        self.assertEqual(gui_model.counts(rows), (12, 1, 0))
        tlow = [r for r in rows if r["item"] == "tLOW"][0]
        self.assertTrue(tlow["min_modified"])
        self.assertTrue(tlow["min"].endswith("＊"))

    def test_fscl_max_only_blank_and_added_min(self):
        results, detail = synthetic_results()
        reg = sp.original_registry()
        self.assertEqual(sp.judge_limits(reg, "fSCL", MODE, VDD),
                         (None, 400.0))
        # Blank Max = no limit: margin from Min side only.
        reg2 = sp.apply_limit_edit(reg, "fSCL", MODE,
                                   385.0, None, VDD)
        new, _ = sp.rejudge(results, detail, reg2, MODE, VDD)
        # Pool [380, 390]: worst margin = 380-385 = -5 Fail.
        self.assertEqual(new["fSCL"]["value"], 380.0)
        self.assertAlmostEqual(new["fSCL"]["margin"], -5.0)
        self.assertFalse(new["fSCL"]["pass"])
        # Both blank: no limit, Pass with margin None.
        reg3 = sp.apply_limit_edit(reg, "fSCL", MODE,
                                   None, None, VDD)
        new3, _ = sp.rejudge(results, detail, reg3, MODE, VDD)
        self.assertTrue(new3["fSCL"]["pass"])
        self.assertIsNone(new3["fSCL"]["margin"])

    def test_excluded_instances_not_resurrected(self):
        results, detail = synthetic_results()
        # fSCL full pool carries an excluded slow cycle; a new
        # Min must judge the report pool only.
        results["fSCL"]["instance_detail"] = [
            {"value": 100.0, "t0_us": 1.0, "t1_us": 11.0,
             "line": "SCL", "suspected_stretch": True,
             "excluded_from_fscl_report": True},
            {"value": 390.0, "t0_us": 20.0, "t1_us": 22.6,
             "line": "SCL"}]
        reg = sp.apply_limit_edit(sp.original_registry(),
                                  "fSCL", MODE, 300.0, 400.0, VDD)
        new, _ = sp.rejudge(results, detail, reg, MODE, VDD)
        self.assertEqual(new["fSCL"]["value"], 390.0)
        self.assertTrue(new["fSCL"]["pass"])

    def test_tf_formula_override_and_restore(self):
        reg = sp.original_registry()
        formula = sp.limit_formula(reg, "tf", MODE, "min")
        self.assertEqual(formula, "20*(VDD/5.5)")
        lo, _hi = sp.judge_limits(reg, "tf", MODE, VDD)
        self.assertAlmostEqual(lo, 20 * (5.0 / 5.5))
        reg2 = sp.apply_limit_edit(reg, "tf", MODE, 5.0, 300.0,
                                   VDD)
        mods = sp.modified_map(reg2, MODE, VDD)
        self.assertTrue(mods["tf"]["min_modified"])
        self.assertFalse(mods["tf"]["max_modified"])
        self.assertIsNone(sp.limit_formula(reg2, "tf", MODE,
                                           "min"))
        # Exact formula value back = original cells verbatim.
        reg3 = sp.apply_limit_edit(reg2, "tf", MODE, lo, 300.0,
                                   VDD)
        self.assertEqual(sp.modified_map(reg3, MODE, VDD), {})
        self.assertEqual(sp.limit_formula(reg3, "tf", MODE,
                                          "min"), formula)


class TestValidation(unittest.TestCase):
    def test_parse_blank_and_reject(self):
        self.assertIsNone(sp.parse_limit_text("", "tLOW", "Min",
                                              "us"))
        self.assertIsNone(sp.parse_limit_text("  ", "tLOW",
                                              "Min", "us"))
        self.assertEqual(sp.parse_limit_text("1.5", "tLOW",
                                             "Min", "us"), 1.5)
        for bad in ("abc", "nan", "inf", "1,5"):
            with self.assertRaises(ValueError):
                sp.parse_limit_text(bad, "tLOW", "Min", "us")

    def test_min_gt_max_rejected_unchanged(self):
        reg = sp.original_registry()
        with self.assertRaises(ValueError) as ctx:
            sp.apply_limit_edit(reg, "tr", MODE, 400.0, 300.0,
                                VDD)
        self.assertIn("不可大於", str(ctx.exception))
        self.assertEqual(sp.judge_limits(reg, "tr", MODE, VDD),
                         (20.0, 300.0))

    def test_edit_does_not_mutate_input(self):
        reg = sp.original_registry()
        sp.apply_limit_edit(reg, "tLOW", MODE, 9.9, None, VDD)
        self.assertEqual(sp.judge_limits(reg, "tLOW", MODE, VDD),
                         (1.3, None))


class TestProfileStore(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.store = sp.ProfileStore(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_create_switch_delete_restore(self):
        self.assertEqual([p.label for p in self.store.list_all()],
                         ["UM10204 原版"])
        a = self.store.create_custom("客戶A")
        b = self.store.create_custom("客戶B")
        self.assertEqual([p.name for p in self.store.list_custom()],
                         ["客戶A", "客戶B"])
        # Edit A, save, reload: schema v2 JSON on disk.
        a.registry = sp.apply_limit_edit(a.registry, "tLOW",
                                         MODE, 2.0, None, VDD)
        self.store.save(a)
        with open(a.path, encoding="utf-8") as f:
            raw = json.load(f)
        self.assertEqual(raw["schema_version"], 2)
        self.assertEqual(raw["custom_profile"]["name"], "客戶A")
        loaded = self.store.load("客戶A")
        self.assertEqual(
            sp.judge_limits(loaded.registry, "tLOW", MODE, VDD),
            (2.0, None))
        # B untouched; original restore is a switch, files kept.
        self.assertEqual(
            sp.judge_limits(self.store.load("客戶B").registry,
                            "tLOW", MODE, VDD), (1.3, None))
        self.assertFalse(self.store.load(None).is_custom)
        self.assertFalse(
            self.store.load(sp.ORIGINAL_LABEL).is_custom)
        # Delete + rename.
        self.store.rename("客戶B", "客戶B2")
        self.assertEqual(self.store.load("客戶B2").name, "客戶B2")
        self.assertEqual(self.store.delete("客戶A"), "客戶A")
        with self.assertRaises(ValueError):
            self.store.load("客戶A")

    def test_original_read_only_and_name_rules(self):
        with self.assertRaises(ValueError):
            self.store.delete(sp.ORIGINAL_LABEL)
        with self.assertRaises(ValueError):
            self.store.save(self.store.original())
        for bad in ("", "  ", sp.ORIGINAL_LABEL):
            with self.assertRaises(ValueError):
                self.store.create_custom(bad)
        self.store.create_custom("重複")
        with self.assertRaises(ValueError):
            self.store.create_custom("重複")

    def test_threshold_tamper_rejected(self):
        profile = self.store.create_custom("竄改")
        with open(profile.path, encoding="utf-8") as f:
            raw = json.load(f)
        raw["thresholds"]["low"]["fraction_of_vdd"] = 0.25
        with open(profile.path, "w", encoding="utf-8") as f:
            json.dump(raw, f)
        with self.assertRaises(ValueError) as ctx:
            self.store.load("竄改")
        self.assertIn("VIL/VIH", str(ctx.exception))
        # Listing skips the bad file instead of dying.
        self.assertEqual(self.store.list_custom(), [])


class TestExportCsv(unittest.TestCase):
    def _write(self, results, reg, included=None, spec=None):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        path = os.path.join(td.name, "out_result.csv")
        sp.write_result_csv(path, results,
                            sp.items_for(reg, VDD, MODE), MODE,
                            "out", included=included, spec=spec)
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.reader(f))

    def test_original_13_rows_no_marks(self):
        results, detail = synthetic_results()
        rows = self._write(results, sp.original_registry())
        self.assertEqual(len(rows), 14)  # header + 13
        self.assertEqual(rows[0], p1.RESULT_COLUMNS)
        self.assertNotIn("自訂規格", str(rows))

    def test_subset_custom_marks_structure_kept(self):
        results, detail = synthetic_results()
        reg = sp.apply_limit_edit(sp.original_registry(),
                                  "tLOW", MODE, 1.5, None, VDD)
        new, _ = sp.rejudge(results, detail, reg, MODE, VDD)
        info = sp.spec_info("客戶A", True, reg, MODE, VDD)
        chosen = [i for i in p1.item_order()
                  if i not in ("tBUF", "tf")]
        rows = self._write(new, reg, included=chosen, spec=info)
        self.assertEqual(len(rows), 1 + 11)
        self.assertEqual(rows[0], p1.RESULT_COLUMNS)
        items = [r[0] for r in rows[1:]]
        self.assertNotIn("tBUF", items)
        self.assertNotIn("tf", items)
        tlow = [r for r in rows if r[0] == "tLOW"][0]
        self.assertIn("自訂規格：客戶A", tlow[1])
        self.assertIn("Min 已修改，原版 1.300 µs", tlow[1])
        self.assertEqual(tlow[3], "1.500")   # Min column
        self.assertEqual(tlow[8], "Fail")    # re-judged verdict

    def test_empty_or_unknown_selection_rejected(self):
        results, _detail = synthetic_results()
        with self.assertRaises(ValueError):
            self._write(results, sp.original_registry(),
                        included=[])
        with self.assertRaises(ValueError):
            self._write(results, sp.original_registry(),
                        included=["nope"])


class TestExportHtml(unittest.TestCase):
    def _render(self, results, reg, included=None, spec=None):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        out = os.path.join(td.name, "r.html")
        meta = {"source": "OFFLINE TEST DOUBLE (test)",
                "channel_bandwidth": {"requested": "offline"}}
        html_report.generate_html_report(
            out, "r", results, {}, sp.items_for(reg, VDD, MODE),
            MODE, VDD, meta, {}, [], [], {},
            spec_info=spec, included_items=included)
        with open(out, encoding="utf-8") as f:
            return f.read()

    def test_custom_subset_banner_marks_verdict(self):
        results, detail = synthetic_results()
        # tLOW fails under custom Min 1.5; tf unchecked.
        reg = sp.apply_limit_edit(sp.original_registry(),
                                  "tLOW", MODE, 1.5, None, VDD)
        new, _ = sp.rejudge(results, detail, reg, MODE, VDD)
        info = sp.spec_info("客戶A", True, reg, MODE, VDD)
        chosen = [i for i in p1.item_order() if i != "tf"]
        text = self._render(new, reg, included=chosen, spec=info)
        self.assertIn("自訂規格：客戶A", text)
        self.assertIn("本次報告包含 12/13 項", text)
        self.assertIn("未包含：tf", text)
        self.assertIn("OFFLINE TEST DOUBLE", text)
        self.assertIn("1.500＊", text)          # modified cell
        self.assertIn("tLOW Min 已修改（原版 1.300 µs", text)
        self.assertNotIn('id="detail-tf"', text)  # unchecked out
        self.assertIn("FAIL", text)              # tLOW counted
        # Uncheck the failing item too: verdict counts checked
        # only -> PASS, still states the selection.
        chosen2 = [i for i in chosen if i != "tLOW"]
        text2 = self._render(new, reg, included=chosen2,
                             spec=info)
        self.assertIn("本次報告包含 11/13 項", text2)
        self.assertIn("未包含：tLOW、tf", text2)
        self.assertIn('<div class="verdict">PASS</div>', text2)
        self.assertIn("本次報告包含 11/13 項", text2)

    def test_original_default_unchanged_shape(self):
        results, _detail = synthetic_results()
        text = self._render(results, sp.original_registry())
        self.assertNotIn("自訂規格", text)
        # v35: included X/13 always stated in the banner.
        self.assertIn("本次報告包含 13/13 項", text)
        self.assertIn("13 項全部通過", text)
        self.assertIn("限值來源：UM10204 Table 11 official 限值",
                      text)


class TestAttachmentClaimF1(unittest.TestCase):
    """Verifier F1 (2026-12-23): the HTML attachment list claimed
    the measure-time CSV was the selected-items result table
    '與本報告逐值一致', but that file is the original-spec
    13-row table and is not regenerated on HTML export.
    Fix (b): describe it truthfully (量測當下原版結果表，與本
    報告可能不一致); a consistent CSV is the separate CSV
    export. No companion file is written beside the HTML
    (could silently overwrite a user's file)."""

    @classmethod
    def setUpClass(cls):
        import gui_app
        cls.gui_app = gui_app
        cls.tmp = tempfile.TemporaryDirectory()
        settings = gui_model.MeasurementSettings()
        settings.source = "offline"
        settings.file_path = I2C_ALL
        cls.settings = settings
        cls.result = gui_app.run_offline_measurement(
            settings, outdir=cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _export(self, reg, included, spec, dirname):
        result = dict(self.result)
        results, detail = sp.rejudge(
            self.result["results"], self.result["detail"],
            reg, MODE, VDD)
        result["results"] = results
        result["detail"] = detail
        result["items"] = sp.items_for(reg, VDD, MODE)
        outdir = os.path.join(self.tmp.name, dirname)
        os.makedirs(outdir)
        out = os.path.join(outdir, "report.html")
        self.gui_app.export_html_report(
            result, self.settings, out,
            included=included, spec=spec)
        with open(out, encoding="utf-8") as f:
            return f.read(), sorted(os.listdir(outdir))

    def test_edited_subset_describes_measure_time_csv(self):
        reg = sp.apply_limit_edit(sp.original_registry(),
                                  "tLOW", MODE, 2.5, None, VDD)
        info = sp.spec_info("客戶A", True, reg, MODE, VDD)
        chosen = [i for i in p1.item_order() if i != "tBUF"]
        text, beside = self._export(reg, chosen, info, "edited")
        # Attachment + result-table note: truthful, no claim.
        self.assertIn("量測當下原版結果表（13 核心項）", text)
        self.assertIn("與本報告可能不一致", text)
        self.assertNotIn("逐值一致", text)
        self.assertNotIn("12 核心項，與本報告", text)
        # The actual measure-time CSV matches the description:
        # 13 rows, original tLOW Min, no custom marks.
        with open(self.result["csv"], newline="",
                  encoding="utf-8") as f:
            rows = list(csv.reader(f))
        self.assertEqual(len(rows), 14)  # header + 13
        tlow = [r for r in rows if r[0] == "tLOW"][0]
        self.assertEqual(tlow[3], "1.300")
        self.assertNotIn("自訂規格", str(rows))
        # No companion file silently written beside the HTML.
        self.assertEqual(beside, ["report.html"])

    def test_original_all_items_keeps_consistency_claim(self):
        text, _beside = self._export(
            sp.original_registry(), None, None, "original")
        # v35 footer lists attached names only; no
        # consistency claim and no may-differ note when the
        # report is the original spec, all 13 items.
        self.assertIn("隨附檔案：", text)
        self.assertNotIn("逐值一致", text)
        self.assertNotIn("可能不一致", text)

    def test_default_attached_list_may_differ(self):
        # generate_html_report without explicit attached_files
        # (acquisition-style call) must not claim consistency
        # for a subset / modified-spec report either.
        results, detail = synthetic_results()
        reg = sp.apply_limit_edit(sp.original_registry(),
                                  "tLOW", MODE, 1.5, None, VDD)
        new, _ = sp.rejudge(results, detail, reg, MODE, VDD)
        info = sp.spec_info("客戶A", True, reg, MODE, VDD)
        chosen = [i for i in p1.item_order() if i != "tf"]
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "r.html")
            html_report.generate_html_report(
                out, "r", new, {},
                sp.items_for(reg, VDD, MODE), MODE, VDD,
                {"source": "OFFLINE TEST DOUBLE (test)"},
                {}, [], [], {},
                spec_info=info, included_items=chosen)
            with open(out, encoding="utf-8") as f:
                text = f.read()
        self.assertIn("量測當下原版結果表（13 核心項）", text)
        self.assertNotIn("逐值一致", text)


class TestGuiModelAndSettings(unittest.TestCase):
    def test_counts_included_and_rows_always_13(self):
        results, detail = synthetic_results()
        reg = sp.apply_limit_edit(sp.original_registry(),
                                  "tLOW", MODE, 1.5, None, VDD)
        new, _ = sp.rejudge(results, detail, reg, MODE, VDD)
        rows = gui_model.result_rows(
            new, sp.items_for(reg, VDD, MODE), MODE,
            modified=sp.modified_map(reg, MODE, VDD))
        self.assertEqual(len(rows), 13)  # GUI always 13
        chosen = [i for i in p1.item_order() if i != "tLOW"]
        self.assertEqual(gui_model.counts(rows, chosen),
                         (12, 0, 0))
        self.assertEqual(gui_model.counts(rows), (12, 1, 0))

    def test_spec_profile_persisted(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "settings.json")
            update_settings(path, spec_profile="客戶A")
            loaded, _ = load_settings(path)
            self.assertEqual(loaded["spec_profile"], "客戶A")
            update_settings(path, spec_profile=None)
            loaded, _ = load_settings(path)
            self.assertIsNone(loaded["spec_profile"])
            # Other persisted choices survive.
            self.assertEqual(loaded["theme"], "dark")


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
