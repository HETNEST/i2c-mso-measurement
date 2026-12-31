#!/usr/bin/env python3
"""i18n key regression (v37.1, 2026-12-28; scan widened
v37.11, 2026-12-30, Echo five-step rule 1).

Maintainer live launch of v37 crashed with KeyError
'gui_app.vih_version': gui_app.py referenced three keys
(vih_version / vih_current / vih_legacy) while STRINGS defines
them with the smbus_ prefix. The v37 tests never constructed
the GUI settings page (headless), so the bad keys were never
looked up.

v37.11 widens the scan to the whole project recursively
(phase1 + phase2, including tests/tools) and marks orphans
in both directions:
  * referenced-but-missing: hard failure (the v37 crash class);
  * defined-but-unreferenced (orphan): counted and capped at
    the v37.11 baseline -- most are translate_text data
    entries (registry/HTML copy carried as text, not key
    literals), so they are marked, not deleted; the count
    must never grow, and every v37.11 key must be referenced.
"""
import ast
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from i18n import STRINGS  # noqa: E402

PROJECT = os.path.join(os.path.dirname(__file__), "..", "..")
NAMESPACES = sorted({k.split(".")[0] for k in STRINGS})
KEY_RE = re.compile(
    r"^(" + "|".join(NAMESPACES) + r")\.[a-z0-9_]+$")
FILE_SUFFIXES = (".py", ".json", ".csv", ".html", ".txt", ".md")
# Attribute-path string literals in tests (module.function),
# not i18n keys.
NOT_KEYS = {"gui_model.pan_view", "gui_model.decode_jump_window",
            "run_live.finish_live_run",
            "html_report.series_verified_on_real_hardware_"
            "representative_models"}
# Defined-but-unreferenced baseline at v37.11 (translate_text
# data entries); layout moves must not add orphans.
ORPHAN_BASELINE = 147
V3711_KEYS = (
    "gui_app.step1_title", "gui_app.step2_title",
    "gui_app.step3_title", "gui_app.adv_conn_title",
    "gui_app.adv_spec_title", "gui_app.adv_acq_title",
    "gui_app.step1_conn_hint", "gui_app.probe_reminder_setting",
    "gui_app.summary_missing_connect",
    "gui_app.summary_missing_file",
    "gui_app.summary_missing_fix", "gui_app.summary_ready",
    "gui_app.summary_spec_s")


def referenced_keys():
    keys = {}
    for dirpath, dirs, files in os.walk(PROJECT):
        dirs[:] = [d for d in dirs
                   if d not in ("__pycache__", "output")]
        for name in sorted(files):
            if not name.endswith(".py") or name == "i18n.py":
                continue
            path = os.path.join(dirpath, name)
            tree = ast.parse(
                open(path, encoding="utf-8",
                     errors="replace").read())
            for node in ast.walk(tree):
                if (isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and KEY_RE.match(node.value)
                        and not node.value.endswith(FILE_SUFFIXES)
                        and node.value not in NOT_KEYS):
                    keys.setdefault(node.value, []).append(
                        "%s:%d" % (os.path.relpath(path, PROJECT),
                                   node.lineno))
    return keys


class TestI18nKeys(unittest.TestCase):
    def test_all_referenced_keys_exist(self):
        missing = {k: v for k, v in referenced_keys().items()
                   if k not in STRINGS}
        self.assertEqual(missing, {},
                         "i18n keys referenced but not in STRINGS")

    def test_all_strings_bilingual(self):
        bad = {k: v for k, v in STRINGS.items()
               if set(v) != {"zh", "en"} or not all(v.values())}
        self.assertEqual(bad, {}, "STRINGS entries not zh+en complete")

    def test_smbus_vih_keys(self):
        for key in ("gui_app.smbus_vih_version",
                    "gui_app.smbus_vih_current",
                    "gui_app.smbus_vih_legacy"):
            self.assertIn(key, STRINGS)

    def test_orphans_marked_and_not_growing(self):
        refs = referenced_keys()
        orphans = sorted(k for k in STRINGS if k not in refs)
        self.assertLessEqual(
            len(orphans), ORPHAN_BASELINE,
            "new orphan i18n keys (defined, never referenced): "
            + ", ".join(orphans[:20]))
        for key in V3711_KEYS:
            self.assertIn(key, STRINGS)
            self.assertIn(key, refs,
                          "v37.11 key not referenced: " + key)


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
