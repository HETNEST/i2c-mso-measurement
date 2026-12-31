#!/usr/bin/env python3
"""Coverage log for delivery judgement (Maintainer ruling 2026-12-30).

Runs the full test suite under coverage.py, collects ruff counts,
writes a JSON log, diffs against the previous log, and prints a
one-line verdict.  Assistant reports proactively only on REGRESSION;
a normal delivery carries the one line only.

Usage (from phase2/):
    python -X utf8 tools/coverage_log.py [--version v37.16]
        [--prev tools/coverage-log.json] [--out tools/coverage-log.json]
        [--skip-tests]   # reuse existing .coverage data

Dev-only dependencies: coverage, ruff  (pip install coverage ruff)
Not required to run the measurement tool itself.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

PHASE2 = Path(__file__).resolve().parent.parent
ROOT = PHASE2.parent
CORE_FILES = {  # measurement core (judgement path)
    "platform_core.py", "i2c_extractors.py", "smbus_extractors.py",
    "smbus_stretch.py", "twowire_structure.py", "twowire_packetizer.py",
    "twowire_traceability.py", "live_measure.py", "spec_profiles.py",
}
REGRESSION = {"overall_pp": -0.5, "core_pp": -0.5, "gui_app_pp": -2.0}


def pct(covered, total):
    return round(100.0 * covered / total, 1) if total else 0.0


def run_tests():
    cmd = [sys.executable, "-m", "coverage", "run",
           "--source=" + str(ROOT / "phase1") + "," + str(PHASE2),
           "--omit=*/tests/*,*/tools/*,*/__pycache__/*",
           "-m", "unittest", "discover", "-s", "tests"]
    p = subprocess.run(cmd, cwd=PHASE2, capture_output=True, text=True)
    tail = (p.stderr or "") + (p.stdout or "")
    m = re.search(r"Ran (\d+) tests", tail)
    skipped = re.search(r"skipped=(\d+)", tail)
    return {"tests": int(m.group(1)) if m else None,
            "skipped": int(skipped.group(1)) if skipped else 0,
            "ok": p.returncode == 0, "tail": tail.strip().splitlines()[-3:]}


def coverage_numbers():
    out = PHASE2 / ".coverage.json"
    subprocess.run([sys.executable, "-m", "coverage", "json",
                    "-o", str(out)], cwd=PHASE2, check=True,
                   capture_output=True)
    data = json.loads(out.read_text(encoding="utf-8"))
    out.unlink(missing_ok=True)
    tot_c = tot_n = core_c = core_n = 0
    gui = None
    for path, info in data["files"].items():
        s = info["summary"]
        tot_c += s["covered_lines"]; tot_n += s["num_statements"]
        name = Path(path).name
        if name in CORE_FILES:
            core_c += s["covered_lines"]; core_n += s["num_statements"]
        if name == "gui_app.py":
            gui = pct(s["covered_lines"], s["num_statements"])
    return {"overall_pct": pct(tot_c, tot_n), "core_pct": pct(core_c, core_n),
            "gui_app_pct": gui, "statements": tot_n}


def ruff_numbers():
    exe = shutil.which("ruff") or str(Path(sys.executable).parent / "ruff")
    if not Path(exe).exists():
        return {"undefined": None, "unused_imports": None,
                "note": "ruff not installed"}
    counts = {}
    for label, code in (("undefined", "F821"), ("unused_imports", "F401")):
        p = subprocess.run([exe, "check", "--select", code,
                            "--output-format", "json",
                            str(ROOT / "phase1"), str(PHASE2)],
                           capture_output=True, text=True)
        try:
            counts[label] = len(json.loads(p.stdout or "[]"))
        except json.JSONDecodeError:
            counts[label] = None
    return counts


def judge(cur, prev):
    """Return (verdict, reasons). REGRESSION -> report proactively."""
    reasons = []
    if not cur["tests_ok"]:
        reasons.append("tests not green")
    if cur["ruff"]["undefined"]:
        reasons.append("ruff undefined=%s" % cur["ruff"]["undefined"])
    if prev:
        for key, label in (("overall_pct", "overall_pp"),
                           ("core_pct", "core_pp"),
                           ("gui_app_pct", "gui_app_pp")):
            if cur.get(key) is not None and prev.get(key) is not None:
                d = round(cur[key] - prev[key], 1)
                cur["diff"][key] = d
                if d < REGRESSION[label]:
                    reasons.append("%s %+.1fpp" % (key, d))
        if prev.get("tests") and cur.get("tests") \
                and cur["tests"] < prev["tests"]:
            reasons.append("tests %s->%s" % (prev["tests"], cur["tests"]))
    return ("REGRESSION" if reasons else "OK"), reasons


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="")
    ap.add_argument("--prev", default=str(PHASE2 / "tools/coverage-log.json"))
    ap.add_argument("--out", default=str(PHASE2 / "tools/coverage-log.json"))
    ap.add_argument("--skip-tests", action="store_true")
    a = ap.parse_args()
    prev = None
    if Path(a.prev).exists() and os.path.abspath(a.prev) != \
            os.path.abspath(a.out):
        prev = json.loads(Path(a.prev).read_text(encoding="utf-8"))
    elif Path(a.prev).exists():
        prev = json.loads(Path(a.prev).read_text(encoding="utf-8"))
    t = {"tests": None, "skipped": 0, "ok": True} if a.skip_tests \
        else run_tests()
    cur = {"version": a.version,
           "generated_at": datetime.now(timezone.utc).isoformat(),
           "tests": t["tests"], "skipped": t["skipped"],
           "tests_ok": t["ok"], "diff": {}}
    cur.update(coverage_numbers())
    cur["ruff"] = ruff_numbers()
    cur["test_tail"] = t.get("tail", [])
    cur["prev_version"] = prev.get("version") if prev else None
    verdict, reasons = judge(cur, prev if prev and
                             prev.get("version") != a.version else None)
    cur["verdict"] = verdict
    cur["reasons"] = reasons
    Path(a.out).write_text(json.dumps(cur, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    print("coverage %s overall %.1f%% core %.1f%% gui_app %.1f%% "
          "ruff undef=%s unused=%s tests=%s skipped=%s verdict=%s%s"
          % (a.version, cur["overall_pct"], cur["core_pct"],
             cur["gui_app_pct"], cur["ruff"]["undefined"],
             cur["ruff"]["unused_imports"], cur["tests"], cur["skipped"],
             verdict, (" (" + "; ".join(reasons) + ")") if reasons else ""))
    return 0 if verdict == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())
