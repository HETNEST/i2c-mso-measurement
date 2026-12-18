#!/usr/bin/env python3
"""
Phase 2 live-run settings (TekHSI GUI switch backing store).

The GUI lets the user decide whether the TekHSI high-speed fetch
path is enabled (the project owner 2026-12-10 23:11). The switch state is kept
in a plain JSON file next to run_live.py (phase2/settings.json on
the Windows PC) so the choice survives restarts; run_live.py reads
it with --settings and CLI flags (--hsi / --hsi-host) override it.

Schema:
    {"waveform_source": "curve" | "hsi",   # default "curve"
     "hsi_host": "<host:port>" | null,     # default null (= parse
                                           # from the VISA resource)
     "last_resource": "<VISA resource>" | null}
                                           # last successfully
                                           # connected resource

last_resource (2026-12-14, run-report §33): VISA enumeration
only returns configured resources — the project owner's S1 LAN address was
absent from enumeration — so discovery probes the remembered
last-connected resource as an extra candidate, and run_live
rewrites it after every successful live run. It is a hint for
discovery, never an auto-connect: the GUI still shows it only
when the probe answers, model first, like every other row.

The live default fetch route is CURVe? (the project owner 2026-12-11
16:53, efficiency first; run-report §26/§28); only
waveform_source "hsi" is
read from this file (the TekHSI opt-in). A legacy "curve" value
agrees with that default and never overrides an explicit
--fetch wfm.

Rules enforced elsewhere, not here:
  * waveform_source "hsi" is only OFFERED by the GUI when the
    capability check passes (supported model + FW >= v2.10 + HSI
    server enabled — see run-report §13). This module stores the
    choice; it does not decide eligibility.
  * An "hsi" choice on an unsupported model is a hard FlowError in
    Stage1Flow.step10_fetch, never a silent downgrade; a runtime
    HSI failure degrades to CURVe? with a log entry.
  * No credentials live here. TekHSI's TLS trust-on-first-use store
    is managed by TekHSI itself (%APPDATA%\\tektronix\\
    credentials.ini on Windows).
"""
import json
import os

DEFAULT_SETTINGS = {
    "waveform_source": "curve",
    "hsi_host": None,
    "last_resource": None,
}

SETTINGS_FILENAME = "settings.json"


def default_settings():
    """A fresh copy of the defaults (default OFF: CURVe?)."""
    return dict(DEFAULT_SETTINGS)


def load_settings(path):
    """Read a settings JSON file.

    Returns (settings, warnings). A missing file returns the
    defaults with no warning (first run); an unreadable or invalid
    file returns the defaults with one warning — a corrupt settings
    file must never block a live run.
    """
    if not path or not os.path.exists(path):
        return default_settings(), []
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        return default_settings(), [
            "settings file %s is unreadable (%s); using defaults "
            "(waveform_source=curve)" % (path, e)]
    settings = default_settings()
    if isinstance(raw, dict):
        if raw.get("waveform_source") in ("curve", "hsi"):
            settings["waveform_source"] = raw["waveform_source"]
        if raw.get("hsi_host") is None or isinstance(
                raw.get("hsi_host"), str):
            settings["hsi_host"] = raw.get("hsi_host")
        if raw.get("last_resource") is None or isinstance(
                raw.get("last_resource"), str):
            settings["last_resource"] = raw.get("last_resource")
    return settings, []


def save_settings(path, settings):
    """Write settings as JSON (UTF-8). Unknown keys are dropped so
    a hand-edited file cannot smuggle options into the runner."""
    clean = default_settings()
    if settings.get("waveform_source") in ("curve", "hsi"):
        clean["waveform_source"] = settings["waveform_source"]
    if settings.get("hsi_host") is None or isinstance(
            settings.get("hsi_host"), str):
        clean["hsi_host"] = settings.get("hsi_host")
    if settings.get("last_resource") is None or isinstance(
            settings.get("last_resource"), str):
        clean["last_resource"] = settings.get("last_resource")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(clean, f, indent=2, sort_keys=True)
        f.write("\n")
    return clean


def remember_resource(path, resource):
    """Record the last successfully connected resource.

    Best-effort by contract: returns True when written, False
    when there is no path/resource or the write fails — a
    settings hiccup must never fail a completed live run.
    Existing settings (TekHSI switch etc.) are preserved.
    """
    if not path or not resource:
        return False
    try:
        settings, _warnings = load_settings(path)
        settings["last_resource"] = resource
        save_settings(path, settings)
        return True
    except OSError:
        return False
