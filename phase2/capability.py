#!/usr/bin/env python3
"""
Phase 2 capability layer — Capability Profile (design §1.3).

Second settings file next to the frozen Table 11 profile. It records
what ONE instrument can do, learned at connect time by *IDN? /
ACQuire:MAXSamplerate? / probe queries — never guessed
from the model number (design §1.3: channel count etc. must come from
the datasheet / live readback, not from the model digits).

Licence rules (Maintainer 2026-12-23, superseding the 2026-12-10
LICense:LIST? check): licence confirmation is IGNORED. The live
flow never queries LICense:LIST? on any model (the 3 Series MDO
has no such header -- MDO34 acceptance 2026-12-23 queued 113
Undefined header + 420 Query UNTERMINATED and failed step
0.5-default-setup on the stale queue). Capability is decided by
the W0' functional Bus-trigger trial alone. The licence state is
therefore "unknown" (licence_status) and must be recorded as
unknown / unconfirmed, never as a confirmed licence; the legacy
licenses/licenses_raw fields stay empty on the live path and are
only filled when a caller explicitly supplies a list (offline
unit tests). bus_trigger stays tri-state True / False /
"unknown", re-verified on EVERY connection; trigger_license_
source is "unknown" when W0' passes without licence information
-- availability on one unit still does NOT prove SUP4-SREMBD
alone includes Bus trigger (Phase 3 attribution, P3-2).
"""
import json

from i18n import t, translate_text

# --- static model -> capability table (v32, Maintainer 2026-12-23) ------
# Supported families (Maintainer ruling): 2/4/5 Series MSO share the
# new-generation command tree (2 Series manual 077177608; 4/5/6
# manual 077189805 -- its cover lists the B models, the non-B
# 4/5 models use the same command family per Maintainer), and
# MDO32/MDO34 use the separate 3 Series MDO manual (077149806)
# with its own translation path in instrument.py. A model in a
# known manual family is NEVER hard-blocked for being unverified:
# it runs and is labelled 尚未實機驗證 (GUI / HTML / live_meta)
# until Maintainer reports a live pass and verified_live flips here --
# this table is the single place verification status is kept.
# v33 (Maintainer 2026-12-23): MSO24/MSO46B/MSO58B live-verified as
# representative models, so the whole same-manual 2/4/5 Series
# MSO families count as series-verified -- GUI/report no longer
# label MSO22, MSO44/46/44B, MSO54/56/58/54B/56B unverified.
# verified_live stays the per-model representative record;
# series_verified_live (derived below) drives the label.
# v34 (Maintainer 2026-12-23): MDO34 ran through on real hardware, so
# the 3 Series MDO family is series-verified via representative
# MDO34 as well -- no supported model carries the unverified
# label any more. The label mechanism stays for a future family
# with no live-verified representative.
# Hard refusal is only for non-Tektronix instruments and models
# whose manual family is unknown / has no path (e.g. DPO1).
# Values marked "query at runtime" are NOT guessed: manuals give
# syntax, not per-model spec tables (cross-series report G4), so
# record-length / samplerate actuals come from readbacks and the
# flow already degrades explicitly on a cap. Known caps are only
# the live-observed ones (MSO24 500000, MSO46B 2500000) and the
# MDO3 discrete record lengths stated in its manual (p.339:
# 1000/10000/100000/1M/5M/10M).
# HiSLIP: firmware v2.30.14 covers
# 2/4B/5B(/6B) only -- non-B 4/5 and MDO3 have no HiSLIP claim;
# discovery still probes/falls back explicitly, never silently.
def _entry(series, channels, bus_slots, command_tree,
           decode_option, probe_query, has_trigger_b,
           hislip, bandwidth_arg, verified_live,
           max_record_length="query at runtime",
           record_length_values=None):
    return {
        "series": series, "channels": channels,
        "bus_slots": bus_slots, "command_tree": command_tree,
        "decode_option": decode_option,
        "probe_query": probe_query,
        "has_trigger_b": has_trigger_b,
        "hislip": hislip,
        "bandwidth_arg": bandwidth_arg,
        "verified_live": verified_live,
        "max_samplerate": "query at runtime",
        "max_record_length": max_record_length,
        "record_length_values": record_length_values,
    }


_MSO_BUS = ["B1", "B2", "B3", "B4", "B5"]
MODEL_TABLE = {
    # 2 Series MSO (manual 077177608): no probe SCPI, no
    # B trigger. MSO24 live-verified 2026-12-23
    # (record cap 500000 observed); MSO22 unverified.
    "MSO22": _entry("2 Series MSO", 2, ["B1", "B2"], "new",
                    "2-SERIAL", False, False,
                    True, "20", False),
    "MSO24": _entry("2 Series MSO", 4, ["B1", "B2"], "new",
                    "2-SERIAL", False, False,
                    True, "20", True, max_record_length=500000),
    # 4 Series MSO: B models in the 4-5-6 manual; non-B same
    # family (Maintainer), but no v2.30.14 HiSLIP claim.
    "MSO44": _entry("4 Series MSO", 4, _MSO_BUS, "new",
                    "SUP4-SREMBD", True, True,
                    False, "20", False),
    "MSO44B": _entry("4 Series B MSO", 4, _MSO_BUS, "new",
                     "SUP4-SREMBD", True, True,
                     True, "20", False),
    "MSO46": _entry("4 Series MSO", 6, _MSO_BUS, "new",
                    "SUP4-SREMBD", True, True,
                    False, "20", False),
    "MSO46B": _entry("4 Series B MSO", 6, _MSO_BUS, "new",
                     "SUP4-SREMBD", True, True,
                     True, "20", True, max_record_length=2500000),
    # 5 Series MSO: HiSLIP only 5B
    # (v2.30.14). MSO58B live-verified 2026-12-23 (Maintainer
    # report, v32 run) -- the 5 Series representative.
    "MSO54": _entry("5 Series MSO", 4, _MSO_BUS, "new",
                    "SUP5-SREMBD", True, True,
                    False, "20", False),
    "MSO54B": _entry("5 Series B MSO", 4, _MSO_BUS, "new",
                     "SUP5-SREMBD", True, True,
                     True, "20", False),
    "MSO56": _entry("5 Series MSO", 6, _MSO_BUS, "new",
                    "SUP5-SREMBD", True, True,
                    False, "20", False),
    "MSO56B": _entry("5 Series B MSO", 6, _MSO_BUS, "new",
                     "SUP5-SREMBD", True, True,
                     True, "20", False),
    "MSO58": _entry("5 Series MSO", 8, _MSO_BUS, "new",
                    "SUP5-SREMBD", True, True,
                    False, "20", False),
    "MSO58B": _entry("5 Series B MSO", 8, _MSO_BUS, "new",
                     "SUP5-SREMBD", True, True,
                     True, "20", True),
    # 3 Series MDO (manual 077149806): old-generation tree,
    # independent path. Probe SCPI exists; no HiSLIP,
    # bandwidth argument in Hz (20E6, manual p.221).
    # Bus count: trigger source lists B1-B4 (p.796) while
    # event-table/select list bus 1-2 (pp.574,701) -- the flow
    # only uses B1; B1/B2 recorded conservatively.
    "MDO32": _entry("3 Series MDO", 2, ["B1", "B2"], "mdo3",
                    "3-SREMBD", True, True,
                    False, "20E6", False,
                    max_record_length=10000000,
                    record_length_values=(1000, 10000, 100000,
                                          1000000, 5000000,
                                          10000000)),
    # MDO34 live-verified 2026-12-23 (Maintainer acceptance run) --
    # the 3 Series representative; MDO32 shares the family.
    "MDO34": _entry("3 Series MDO", 4, ["B1", "B2"], "mdo3",
                    "3-SREMBD", True, True,
                    False, "20E6", True,
                    max_record_length=10000000,
                    record_length_values=(1000, 10000, 100000,
                                          1000000, 5000000,
                                          10000000)),
}

# Series-level verification (v33/v34, Maintainer 2026-12-23): a
# command-tree family counts as series-verified for labelling
# once one representative model in it is live-verified
# (MSO24/MSO46B/MSO58B for the new tree, MDO34 for mdo3).
# Derived once here so the table above stays the single
# maintenance point: flipping verified_live on a representative
# is the only edit a future family verification needs.
_verified_trees = {e["command_tree"] for e in MODEL_TABLE.values()
                   if e["verified_live"]}
for _entry_rec in MODEL_TABLE.values():
    _entry_rec["series_verified_live"] = (
        _entry_rec["command_tree"] in _verified_trees)
del _entry_rec, _verified_trees

# Representative live-verified models, for documentation/labels.
VERIFIED_REPRESENTATIVES = tuple(
    m for m, e in MODEL_TABLE.items() if e["verified_live"])

# Licence names that (per PM's decode-options report) carry I2C Bus
# trigger. Kept as data, not hard-coded logic: the G2 attribution
# (whether SUP4-SREMBD alone includes it) is a Phase 3 decision.
BUS_TRIGGER_LICENCES = ("SREMBD", "SRAERO")
DEMO_LICENCE = "DEMO-LICENCE"


SUPPORTED_MODELS = tuple(MODEL_TABLE)
# zh identity value; display via supported_summary() so the
# active language applies (v34 i18n boundary, see i18n.py).
SUPPORTED_SUMMARY = ("MSO22／MSO24、MSO44／MSO46（含 B）、"
                     "MSO54／MSO56／MSO58（含 B）、MDO32／MDO34")


def supported_summary():
    return translate_text(SUPPORTED_SUMMARY)


def verification_status(model):
    """'verified' / 'unverified' for a supported model, None
    otherwise. Series-level since v33 (Maintainer 2026-12-23):
    2/4/5 Series MSO verified via representatives
    MSO24/MSO46B/MSO58B, 3 Series MDO via MDO34 (v34).
    Single source: MODEL_TABLE
    series_verified_live (verified_live = representative)."""
    entry = MODEL_TABLE.get(model)
    if entry is None:
        return None
    return ("verified" if entry["series_verified_live"]
            else "unverified")


def unverified_notice(model):
    """User-facing 未驗證 label, or None when verified/unknown.
    Unverified supported models still run (Maintainer 2026-12-23);
    this label is how GUI/HTML say so."""
    if verification_status(model) == "unverified":
        return t('gui_model.this_model_has_not_yet_been_verified')
    return None


def unsupported_model_message(model):
    """User-facing hard refusal, or None when supported.

    Only for models with no manual-family path (Maintainer
    2026-12-23): known-family unverified models return None
    here and run with the unverified label instead. The
    message states the reason and the next step."""
    if model in MODEL_TABLE:
        return None
    return (t('capability.model_s_is_not_supported_its_command')
            % (model, supported_summary()))


class UnknownModelError(Exception):
    """Raised when *IDN? reports a model with no capability entry."""


def parse_idn(idn_reply):
    """Parse '*IDN?' reply: 'TEKTRONIX,MSO46B,C012345,CF:91.1CT FV:v2.28.19'.

    Returns dict(model, serial, firmware). Raises ValueError if the
    reply cannot be parsed — never guess a model from a bad reply.
    """
    parts = [p.strip() for p in idn_reply.split(",")]
    if len(parts) < 3 or not parts[1]:
        raise ValueError("unparseable *IDN? reply: %r" % idn_reply)
    firmware = ""
    for p in parts[3:]:
        # Firmware appears as "FV:v2.28.19", usually inside the 4th
        # field after the calibration field ("CF:91.1CT FV:v2.28.19").
        idx = p.find("FV:")
        if idx >= 0:
            firmware = p[idx + 3:].split()[0]
    return {"vendor": parts[0], "model": parts[1],
            "serial": parts[2], "firmware": firmware}


def parse_license_list(raw):
    """Parse a LICense:LIST? reply into a list of licence names.

    The raw reply is kept verbatim by the caller (licenses_raw); this
    parser only extracts names for capability decisions. Unknown
    formats return the tokens split on ',' / ';' / whitespace, never
    an empty list from a non-empty reply.

    Real format (Maintainer, MSO46B, 2026-12-10 17:19):
      "BW-OPTION:License; 1.5 GHz bandwidth on 4 Series
       oscilloscope; Node Locked,DEMO-LICENCE:License; Tektronix
       internal demo unit software license; ..."
    Entries are comma-separated; each entry is
    "NAME:License; <description>; Node Locked". The name is the
    text before the first ":" — splitting on ";" would shred the
    descriptions into fake names, and keeping the ":License"
    suffix would break the exact-match checks for DEMO-LICENCE.
    A plain "SUP4-SREMBD,DEMO-LICENCE" list (no colons) parses the
    same way.
    """
    if not raw:
        return []
    names = []
    for chunk in raw.split(","):
        chunk = chunk.strip().strip('"').strip()
        if not chunk:
            continue
        name = chunk.split(":")[0].strip().strip('"').strip()
        if name:
            names.append(name)
    return names


class CapabilityProfile:
    """One instrument's capability record (design §1.3).

    Lifecycle: built empty -> identify() fills model/firmware/licences
    from live queries -> bus_trigger decided by G2 functional
    verification (Stage 0 / W0') or by an explicit degradation test.
    """

    def __init__(self, model=None):
        self.model = model
        self.firmware = None
        self.serial = None
        self.licenses_raw = None      # legacy, never queried live
        self.licenses = []            # legacy, empty on live path
        # "unknown" (live, Maintainer 2026-12-23) | "supplied" (a caller
        # explicitly handed a list in, offline only)
        self.licence_status = "unknown"
        self.max_samplerate = None
        self.max_record_length = None
        self.probe_ch1 = None
        self.probe_ch2 = None
        # Tri-state: True / False / "unknown" (design §0.3).
        self.bus_trigger = "unknown"
        self.verification_status = None
        # "unknown" after a passing W0' with no licence info;
        # a licence name only when one was explicitly supplied
        self.trigger_license_source = None
        self.notes = []

    # -- identification ------------------------------------------------
    def identify(self, idn_reply, license_raw=None,
                 max_samplerate=None):
        """Fill from live queries (*IDN? + samplerate; licence is
        NOT queried, Maintainer 2026-12-23). license_raw is a legacy
        offline-only parameter: the live flow never passes it, so
        licence_status stays "unknown". Raises UnknownModelError
        for an unlisted model: the software REFUSES to run, it
        does not guess (design §1.3, §1.4)."""
        ident = parse_idn(idn_reply)
        model = ident["model"]
        if not ident["vendor"].upper().startswith("TEKTRONIX"):
            raise UnknownModelError(
                t('capability.the_connected_instrument_is_not_a_tektronix') % (ident["vendor"], model))
        if model not in MODEL_TABLE:
            raise UnknownModelError(
                unsupported_model_message(model))
        self.model = model
        self.serial = ident["serial"]
        self.firmware = ident["firmware"]
        self.licenses_raw = license_raw
        self.licenses = parse_license_list(license_raw)
        self.licence_status = ("supplied" if license_raw
                               else "unknown")
        self.max_samplerate = max_samplerate
        entry = MODEL_TABLE[model]
        self.verification_status = verification_status(model)
        if self.verification_status == "unverified":
            self.notes.append(
                "model %s not yet live-verified; running with "
                "unverified label (Maintainer 2026-12-23)" % model)
        self.notes.append("series=%s command_tree=%s decode_option=%s"
                          % (entry["series"], entry["command_tree"],
                             entry["decode_option"]))
        if DEMO_LICENCE in self.licenses:
            self.notes.append(
                "demo licence %s is enabled (all functions on); "
                "trigger availability on this unit must NOT be "
                "attributed to %s without Tektronix confirmation"
                % (DEMO_LICENCE, entry["decode_option"]))
        return self

    # -- capability queries --------------------------------------------
    def model_entry(self):
        return MODEL_TABLE[self.model]

    def has_decode_option(self):
        """Legacy licence-list check, offline callers only.

        The live flow does not call this any more (licence ignored,
        Maintainer 2026-12-23; W0' decides). With no supplied list it
        returns False, which means "unknown", NOT "absent" --
        never present it as a confirmed missing licence.
        """
        names = " ".join(self.licenses)
        if (self.model or "").startswith("MSO2"):
            return ("2-SERIAL" in names or "2-ULTIMATE" in names
                    or DEMO_LICENCE in self.licenses)
        return ("SREMBD" in names or DEMO_LICENCE in self.licenses)

    def set_bus_trigger(self, available, source=None):
        """Record the G2 FUNCTIONAL verification outcome (Stage 0 W0').

        available: True/False from a real trial write + trial trigger.
        source: which licence the capability is attributed to. When the
        source is DEMO-LICENCE the record must say so (see module doc).
        Attribution of SUP4-SREMBD itself is a Phase 3 decision (P3-2)
        and is NOT settled by this call.
        """
        self.bus_trigger = bool(available)
        self.trigger_license_source = source
        return self

    def trigger_mode(self):
        """What the trigger step may do: 'bus', 'degraded', or 'blocked'.

        'bus'      — bus_trigger True: Address/Data trigger allowed.
        'degraded' — bus_trigger False: START/EDGE trigger + Python
                     transaction search (design §1.4), GUI must say so.
        'blocked'  — bus_trigger "unknown": Address/Data trigger option
                     shows 'pending verification', not configurable.
        """
        if self.bus_trigger is True:
            return "bus"
        if self.bus_trigger is False:
            return "degraded"
        return "blocked"

    def sampling_warning(self, dt_s, tr_ns=300.0, tf_ns=300.0):
        """Pre-acquisition sampling check (design §2.3): warn BEFORE
        measuring if dt leaves <2 samples on a tr/tf edge. Returns a
        warning string or None. The check uses the Fm max (300 ns) as
        the reference edge; it never changes a judgment.
        """
        edge_ns = min(tr_ns, tf_ns)
        samples = edge_ns * 1e-9 / dt_s if dt_s else 0
        if samples < 2:
            return ("sampling interval %.1f ns gives <2 samples on a "
                    "%.0f ns edge: tr/tf are resolution-limited, mark "
                    "'resolution insufficient, reference only'"
                    % (dt_s * 1e9, edge_ns))
        return None

    # -- persistence ----------------------------------------------------
    def to_dict(self):
        return {
            "model": self.model, "firmware": self.firmware,
            "serial": self.serial,
            "licenses_raw": self.licenses_raw,
            "licenses": self.licenses,
            "licence_status": self.licence_status,
            "max_samplerate": self.max_samplerate,
            "max_record_length": self.max_record_length,
            "probe_ch1": self.probe_ch1, "probe_ch2": self.probe_ch2,
            "bus_trigger": self.bus_trigger,
            "verification_status": self.verification_status,
            "trigger_license_source": self.trigger_license_source,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, d):
        p = cls(d.get("model"))
        for k, v in d.items():
            if hasattr(p, k):
                setattr(p, k, v)
        return p

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=1, default=str)

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(json.load(f))
