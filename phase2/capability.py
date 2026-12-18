#!/usr/bin/env python3
"""
Phase 2 capability layer — Capability Profile (design §1.3).

Second settings file next to the frozen Table 11 profile. It records
what ONE instrument can do, learned at connect time by *IDN? /
LICense:LIST? / ACQuire:MAXSamplerate? / probe queries — never guessed
from the model number (design §1.3: channel count etc. must come from
the datasheet / live readback, not from the model digits).

Licence rules (the project owner 2026-12-10 16:09, 16:15; plan §2.4):
  * DEMO-LICENCE and SUP4-SREMBD are TWO DIFFERENT licences and must be
    recorded separately. The verbatim LICense:LIST? reply is stored in
    full (licenses_raw); never store only "has/doesn't have".
  * bus_trigger is tri-state: True / False / "unknown". "unknown" means
    the GUI must show the Address/Data trigger option as "pending
    verification" and must not let the user configure a trigger that
    cannot run.
  * bus_trigger=True must carry trigger_license_source
    ("SUP4-SREMBD" / "SUP4-SRAERO"-like / "DEMO-LICENCE"). If the source is
    DEMO-LICENCE, the execution record and GUI must say so — trigger
    availability on this demo unit does NOT prove SUP4-SREMBD alone
    includes Bus trigger (Phase 3 attribution, P3-2).
  * The capability check is re-run on EVERY connection (DEMO-LICENCE may
    expire or be removed); a previous result is never reused.
"""
import json
import os

# --- static model -> capability table (first version) ----------------
# Values here are the *known* command-tree differences from the
# three-manual SCPI report (files/scpi-command-set-cross-series-2026-12-10.md).
# Anything marked "query at runtime" is deliberately NOT filled in
# here: the live value comes from the instrument (design §1.3, risk R-3).
MODEL_TABLE = {
    "MSO46B": {
        "series": "4 Series MSO",
        "channels": 4,
        "bus_slots": ["B1", "B2", "B3", "B4", "B5"],
        "command_tree": "new",          # 4/5/6 new-generation tree
        "decode_option": "SUP4-SREMBD",  # SREMBD family (I2C+SPI)
        "probe_query": True,            # CH<x>:PRObe:ID? exists
        "has_hs_interface": True,       # HSInterface exists (not used)
        "has_trigger_b": True,
        "max_samplerate": "query at runtime",   # ACQuire:MAXSamplerate?
        "max_record_length": "query at runtime",
    },
    "MSO24": {
        # 2 Series MSO. D-6 (the project owner 2026-12-10 16:49): included, but only
        # after ALL MSO46B verification is complete — run directly, debug
        # only if it fails. This table is the *static* side; the live
        # smoke test is a Stage 4 item, NOT run in Stage 0/1.
        "series": "2 Series MSO",
        "channels": 4,
        "bus_slots": ["B1", "B2"],
        "command_tree": "new",
        "decode_option": "2-SERIAL",    # or 2-ULTIMATE (bundle)
        "probe_query": False,           # NO CH<x>:PRObe* on MSO 2
        "has_hs_interface": False,
        "has_trigger_b": False,
        "max_samplerate": "query at runtime",
        "max_record_length": "query at runtime",
    },
}

# Licence names that (per the PM's decode-options report) carry I2C Bus
# trigger. Kept as data, not hard-coded logic: the G2 attribution
# (whether SUP4-SREMBD alone includes it) is a Phase 3 decision.
BUS_TRIGGER_LICENCES = ("SREMBD", "SRAERO")
DEMO_LICENCE = "DEMO-LICENCE"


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

    Real format (the project owner, MSO46B, 2026-12-10 17:19):
      "BW-OPTION:License; 1.5 GHz bandwidth on 4 Series
       oscilloscope; Node Locked,DEMO-LICENCE:License; Tektronix
       demo unit software license; ..."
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
        self.licenses_raw = None      # verbatim LICense:LIST? reply
        self.licenses = []            # parsed licence names
        self.max_samplerate = None
        self.max_record_length = None
        self.probe_ch1 = None
        self.probe_ch2 = None
        # Tri-state: True / False / "unknown" (design §0.3).
        self.bus_trigger = "unknown"
        # "SUP4-SREMBD" | "SUP4-SRAERO"-like | "DEMO-LICENCE" | None
        self.trigger_license_source = None
        self.notes = []

    # -- identification ------------------------------------------------
    def identify(self, idn_reply, license_raw, max_samplerate=None):
        """Fill from live queries. Raises UnknownModelError for an
        unlisted model: the software REFUSES to run, it does not guess
        (design §1.3, §1.4)."""
        ident = parse_idn(idn_reply)
        model = ident["model"]
        if model not in MODEL_TABLE:
            raise UnknownModelError(
                "model %s is not verified yet — provide that series' "
                "Programmer Manual before supporting it" % model)
        self.model = model
        self.serial = ident["serial"]
        self.firmware = ident["firmware"]
        self.licenses_raw = license_raw
        self.licenses = parse_license_list(license_raw)
        self.max_samplerate = max_samplerate
        entry = MODEL_TABLE[model]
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
        """True if a licence carrying I2C decode is present.

        For 4 Series: any licence containing 'SREMBD'. For MSO 2:
        '2-SERIAL' or '2-ULTIMATE'. DEMO-LICENCE alone also enables decode
        on the demo unit — that is recorded, not hidden.
        """
        names = " ".join(self.licenses)
        if self.model == "MSO24":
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

    def hsi_supported(self):
        """True when this instrument may use the TekHSI high-speed
        fetch path (hsi_fetch.py).

        Decision is the static model table ("has_hs_interface"):
        MSO46B True, MSO24 False. TekHSI 1.3.0 supports 4 Series B /
        5 / 5B / 5 LP / 6 / 6B / 6 LPD MSO; DPO1 / MSO2 / MDO3 are
        NOT supported (the project owner 2026-12-10 22:51) and must always use
        VISA CURVe?. DPO1 / MDO3 are not in MODEL_TABLE at all, so
        they are refused earlier by identify().
        """
        try:
            return bool(self.model_entry()["has_hs_interface"])
        except Exception:
            return False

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
            "max_samplerate": self.max_samplerate,
            "max_record_length": self.max_record_length,
            "probe_ch1": self.probe_ch1, "probe_ch2": self.probe_ch2,
            "bus_trigger": self.bus_trigger,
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
