#!/usr/bin/env python3
"""SMBus clock-extension verdict grading (v37.15).

SMBus Specification 3.3.1 defines the two cumulative limits
against different devices in different windows:

  * tLOW:CEXT <= 10 ms -- the *controller's* cumulative clock
    low extension per byte (START-to-ACK / ACK-to-ACK /
    ACK-to-STOP, Table 2 Note 6), premised on the target
    being a full-speed device and the controller's only
    target;
  * tLOW:TEXT <= 25 ms -- the *target's* cumulative clock
    low extension per message (initial START to STOP, Table 2
    Note 5), premised on that target being the full-speed
    controller's only target.

The bus is wired-AND: one capture sees only the union of both
devices holding SMBCLK low, so an over-limit combined
extension cannot be attributed to either device from the
waveform alone (a target stretching one byte by 10-25 ms is
legal and must not fail tLOW:CEXT).  Grading therefore is:

  * PASS -- the combined extension estimate is below the
    limit by more than the critical band (in particular a
    combined total under the limit proves neither device
    exceeded it: the lenient Pass);
  * INDETERMINATE / unattributed -- the combined estimate is
    over the limit but the attribution premise (full-speed
    counterpart + sole target) was not declared by the user,
    or the estimate falls inside the critical band around
    the limit.  Never counted as a Pass, never a device Fail;
  * FAIL -- over the limit beyond the band *and* the user
    declared the attribution premise, so the corresponding
    device (controller for CEXT, target for TEXT) is judged;
  * TIMEOUT_EVENT -- a single clock low over 25 ms
    (tTIMEOUT,MIN): a bus-level event, not attributed to a
    device; over 35 ms every device should already have
    reset (tTIMEOUT,MAX is the reset-ready deadline);
  * NA -- no complete window in the capture (truncated
    segment not yet over its limit, or no message at all).

Dual values: every window reports the raw combined low total
(combined_ext_ms, sum of the clock-low durations in the
window) and the extension estimate ext_est_ms =
sum(max(0, tLOW - tLOW,MIN)) over the window's clock cycles.
The spec does not define the extension baseline formula;
both numbers are biased high (the raw total counts nominal
low time as extension, and deducting only tLOW,MIN counts
the nominal low time above the minimum as extension), so the
estimate is labelled an estimate and the critical band
absorbs the baseline ambiguity near a limit.

Critical band (fixed choice, v37.15): the per-byte
tLOW,MIN cumulative amount, i.e. band_ms = n_cycles *
tLOW,MIN for the window (9 cycles per byte; e.g. a 33-byte
message at the 100 kHz class has a ~1.40 ms band, a single
byte at 400 kHz ~0.012 ms).  An estimate within
[limit - band, limit + band] is INDETERMINATE.

Repeated START does not reset the TEXT window: the message
window runs initial START to STOP and accumulates across Sr
segments (inference from Table 2 Note 5 "one message from
the initial START to the STOP" and section 6.5 "second part
of the message"; the spec has no explicit sentence).
Per-Sr-segment values are reported for reference only.
"""

PASS = "PASS"
FAIL = "FAIL"
INDETERMINATE = "INDETERMINATE"
TIMEOUT_EVENT = "TIMEOUT_EVENT"
NA = "NA"
VERDICTS = (PASS, FAIL, INDETERMINATE, TIMEOUT_EVENT, NA)

# Item-verdict priority when several windows disagree: a
# proven device Fail dominates, then an unattributed /
# critical over-limit, then an unjudged (truncated) window,
# then Pass.  TIMEOUT_EVENT is a tTIMEOUT-only verdict and
# ranks with FAIL for overall purposes.
_PRIORITY = {FAIL: 4, TIMEOUT_EVENT: 4, INDETERMINATE: 3,
             NA: 2, PASS: 1}

# Attribution values carried in results / CSV (stable English).
ATTR_UNATTRIBUTED = "unattributed"
ATTR_CONTROLLER = "controller (declared premise)"
ATTR_TARGET = "target (declared premise)"
ATTR_BUS_TIMEOUT = "bus (timeout event)"
ATTR_BUS = "bus"
ATTR_NA = "n/a"


def verdict_of(result):
    """Verdict enum for one result record.  Records measured
    before v37.15 carry no "verdict" field and fall back to
    the legacy pass flag (True/False/None)."""
    verdict = (result or {}).get("verdict")
    if verdict in VERDICTS:
        return verdict
    passed = (result or {}).get("pass")
    if passed is True:
        return PASS
    if passed is False:
        return FAIL
    return NA


def pass_flag(verdict):
    """Legacy pass flag for a verdict: PASS True, FAIL and
    TIMEOUT_EVENT False (both fail the overall verdict),
    INDETERMINATE / NA None (neither pass nor device fail)."""
    if verdict == PASS:
        return True
    if verdict in (FAIL, TIMEOUT_EVENT):
        return False
    return None


def verdict_text(verdict):
    """Customer/CSV verdict text (English in both languages,
    like Pass/Fail)."""
    return {PASS: "Pass", FAIL: "Fail",
            INDETERMINATE: "Indeterminate",
            TIMEOUT_EVENT: "Timeout event",
            NA: "n/a"}[verdict]


def classify_extension(ext_est_ms, limit_ms, band_ms,
                       premise_declared, complete=True):
    """Verdict for one CEXT/TEXT window.

    Returns (verdict, reason) where reason is one of
    "combined_under_limit", "critical_band",
    "over_limit_unattributed", "over_limit_declared",
    "incomplete".  An incomplete (truncated) window can only
    grow: already over the limit it is proven
    over-limit/critical, at or under the limit it is NA
    until a longer capture completes it."""
    if ext_est_ms is None or limit_ms is None:
        return NA, "incomplete"
    band = max(0.0, float(band_ms or 0.0))
    if not complete and ext_est_ms <= limit_ms:
        return NA, "incomplete"
    if ext_est_ms < limit_ms - band:
        return PASS, "combined_under_limit"
    if ext_est_ms <= limit_ms + band:
        return INDETERMINATE, "critical_band"
    if premise_declared:
        return FAIL, "over_limit_declared"
    return INDETERMINATE, "over_limit_unattributed"


def classify_timeout(single_low_ms, limit_ms=25.0,
                     complete=True):
    """Verdict for the longest single clock low in a message.
    Over tTIMEOUT,MIN is a bus-level TIMEOUT_EVENT (never a
    device Fail); an ongoing low not yet over the limit is
    NA (truncated capture)."""
    if single_low_ms is None:
        return NA, "incomplete"
    if single_low_ms > limit_ms:
        return TIMEOUT_EVENT, "timeout_event"
    if not complete:
        return NA, "incomplete"
    return PASS, "combined_under_limit"


def worst_verdict(verdicts):
    """Highest-priority verdict of an item's windows."""
    verdicts = [v for v in verdicts if v in VERDICTS]
    if not verdicts:
        return NA
    return max(verdicts, key=lambda v: _PRIORITY[v])


def verdict_counts(verdicts):
    """{verdict: count} over core items (all five keys)."""
    counts = {v: 0 for v in VERDICTS}
    for verdict in verdicts:
        if verdict in counts:
            counts[verdict] += 1
    return counts


def overall_verdict(verdicts):
    """Overall verdict over the core (required) items.

    Any FAIL -> FAIL; no FAIL but a TIMEOUT_EVENT -> FAIL;
    otherwise any INDETERMINATE -> INDETERMINATE (never
    counted as Pass); NA items do not affect the overall
    verdict; all NA (or no items) -> NA; else PASS.
    Non-required observations are excluded by the caller and
    never reach this function."""
    counts = verdict_counts(verdicts)
    if counts[FAIL] or counts[TIMEOUT_EVENT]:
        return FAIL
    if counts[INDETERMINATE]:
        return INDETERMINATE
    if counts[PASS]:
        return PASS
    return NA


# Result-CSV extension columns (v37.15, SMBus rows only;
# the I2C 10-column structure is unchanged).  Non-stretch
# rows carry blanks in these columns.
CSV_COLUMNS = ["combined_ext_ms", "ext_est_ms", "window",
               "attribution"]
STRETCH_ITEMS = ("tLOW:TEXT", "tLOW:CEXT", "tTIMEOUT")


def csv_values(item, result):
    """[combined_ext_ms, ext_est_ms, window, attribution]
    CSV cells for one result row (blanks off the stretch /
    timeout items).  Numbers keep the result table's ms
    precision; the JSON record carries full precision."""
    if item not in STRETCH_ITEMS:
        return ["", "", "", ""]
    result = result or {}

    def _fmt(value):
        return "" if value is None else "%.3f" % float(value)

    return [_fmt(result.get("combined_ext_ms")),
            _fmt(result.get("ext_est_ms")),
            result.get("window") or "",
            result.get("attribution") or ""]
