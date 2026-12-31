#!/usr/bin/env python3
"""
Phase 2 live-run / GUI settings backing store.

GUI choices are kept in a plain JSON file next to run_live.py
(phase2/settings.json on the Windows PC) so they survive
restarts; run_live.py reads it with --settings and CLI flags
override it. Unknown keys (including keys removed in later
versions) are ignored on load and dropped on save, so an old
settings.json never blocks a run.

Schema (defaults in DEFAULT_SETTINGS below):
    {"last_resource": "<VISA resource>" | null,
                                           # last successfully
                                           # connected resource
     "channel_bandwidth": "full" | "20mhz",
                                           # default "full"
                                           # (Maintainer 2026-12-23)
     "theme": "dark" | "light",            # default "dark"
                                           # (Maintainer 2026-12-23)
     "spec_profile": "<custom name>" | null,
                                           # active custom spec
                                           # (v28); null = UM10204
                                           # original
     "language": "zh" | "en",              # GUI/HTML language
                                           # (v34); default "zh"
                                           # (existing users)
     "probe_reminder_dismissed": bool,     # v34 probe-check
                                           # reminder opt-out
     ...}                                  # plus protocol /
                                           # SMBus / window keys
                                           # (see DEFAULT_SETTINGS)

last_resource (2026-12-14, run-report §33): VISA enumeration
only returns configured resources — Maintainer' S1 LAN address was
absent from enumeration — so discovery probes the remembered
last-connected resource as an extra candidate, and run_live
rewrites it after every successful live run. It is a hint for
discovery, never an auto-connect: the GUI still shows it only
when the probe answers, model first, like every other row.

The live default fetch route is CURVe? (Maintainer 2026-12-11
16:53, efficiency first; run-report §26/§28); the WFM file
route is selected per run with --fetch wfm, never from this
file. No credentials live here.
"""
import json
import os

DEFAULT_SETTINGS = {
    "last_resource": None,
    "channel_bandwidth": "full",
    "theme": "dark",
    "spec_profile": None,
    "language": "zh",
    "probe_reminder_dismissed": False,
    "protocol": "i2c",
    "smbus_speed": "400k",
    "smbus_vih": "current",
    "offline_normalize_levels": False,
    # v37.6: waveform CSV retention opt-in (default off --
    # writing 12.5M rows cost ~18 s of a 29.6 s live run);
    # HiSLIP 2.0 (LAN) opt-in (default off -- LAN stays
    # VXI-11, no HiSLIP probing until the user enables it);
    # capture window us (fixed choice or custom value).
    "save_waveform_csv": False,
    "hislip2_enabled": False,
    "capture_window_us": 400,
    # v37.8: legacy Treeview decode table (no field segment
    # backgrounds -- presentation downgrade). Default False =
    # canvas color-code table. Removal condition: one release
    # with canvas table accepted live by Maintainer, then delete
    # flag + Treeview path.
    "decode_tree_legacy": False,
    # v37.10: Include R/W bit in decode address display
    # (app note 55W-61091-2 p.4; Maintainer 2026-12-30). Default
    # False = 7-bit+R/W standard form "50:Write"; True =
    # 8-bit address-byte form "A0"/"A1".
    "include_rw_bit": False,
    # v37.11: remembered main-window geometry (0 = unset ->
    # near-fullscreen 1920x1080 baseline on first run).
    "window_width": 0,
    "window_height": 0,
    "window_x": 0,
    "window_y": 0,
}

_CHOICES = {"channel_bandwidth": ("full", "20mhz"),
            "theme": ("dark", "light"),
            "language": ("zh", "en"),
            "protocol": ("i2c", "smbus"),
            "smbus_speed": ("100k", "400k", "1M"),
            "smbus_vih": ("current", "legacy")}
_STRINGS = ("last_resource", "spec_profile")
_BOOLS = ("probe_reminder_dismissed", "offline_normalize_levels",
          "save_waveform_csv", "hislip2_enabled", "decode_tree_legacy",
          "include_rw_bit")
_INTS = {"capture_window_us": (100, 200000),
         "window_width": (0, 7680),
         "window_height": (0, 4320),
         "window_x": (-7680, 7680),
         "window_y": (-4320, 4320)}


def _clean(raw):
    """Defaults overlaid with the valid values from raw (dict)."""
    clean = default_settings()
    if isinstance(raw, dict):
        for key, choices in _CHOICES.items():
            if raw.get(key) in choices:
                clean[key] = raw[key]
        for key in _STRINGS:
            if raw.get(key) is None or isinstance(raw.get(key), str):
                clean[key] = raw.get(key)
        for key in _BOOLS:
            if isinstance(raw.get(key), bool):
                clean[key] = raw[key]
        for key, (lo, hi) in _INTS.items():
            value = raw.get(key)
            if (isinstance(value, int)
                    and not isinstance(value, bool)
                    and lo <= value <= hi):
                clean[key] = value
    return clean

SETTINGS_FILENAME = "settings.json"


def default_settings():
    """A fresh copy of the defaults."""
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
            "settings file %s is unreadable (%s); using defaults"
            % (path, e)]
    return _clean(raw), []


def save_settings(path, settings):
    """Write settings as JSON (UTF-8). Unknown keys are dropped so
    a hand-edited file cannot smuggle options into the runner."""
    clean = _clean(settings)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(clean, f, indent=2, sort_keys=True)
        f.write("\n")
    return clean


def remember_resource(path, resource):
    """Record the last successfully connected resource.

    Best-effort by contract: returns True when written, False
    when there is no path/resource or the write fails — a
    settings hiccup must never fail a completed live run.
    Existing settings are preserved.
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


def update_settings(path, **changes):
    """Merge changes into the settings file, preserving the rest.

    Best-effort like remember_resource: True when written, False
    on any failure -- a settings hiccup must never block the GUI.
    Only known keys with valid values are stored (save_settings
    cleans), so a bad value falls back to its default."""
    if not path:
        return False
    try:
        settings, _warnings = load_settings(path)
        settings.update(changes)
        save_settings(path, settings)
        return True
    except OSError:
        return False
