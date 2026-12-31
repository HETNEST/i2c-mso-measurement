#!/usr/bin/env python3
"""
Phase 2 built-in measurement cross-check — Stage 3, step 11
(design §2.2 step 11; optional in the design, implemented here).

The scope's built-in measurements (MEASUrement:MEAS<x>) are ONLY a
cross-check against the Python waveform measurement. They never
judge anything: the built-in SETUP/HOLD/DELAY types are never used
for I2C judgment (different anchor levels and event definitions,
Phase 1 decision). Only FREQUENCY / PERIOD / HIGHTIME / LOWTIME /
RISETIME / FALLTIME on CH1 (SCL) are compared, against the
like-for-like Python quantity:

  FREQUENCY (scope MEAN)  <-> Python fSCL report-pool MEDIAN
      (NOT the worst/fastest value — Verifier: a MEAN must not be
      compared directly with a worst value)
  PERIOD                  <-> 1 / fSCL median
  HIGHTIME                <-> tHIGH median
  LOWTIME                 <-> tLOW median
  RISETIME (CH1)          <-> tr SCL-line median
  FALLTIME (CH1)          <-> tf SCL-line median

Tolerance (design decision D5): a difference larger than 2x the
sampling uncertainty (2*dt) is flagged "flagged" (to be
investigated), otherwise "match". A measurement type the instrument
rejects is recorded as "error" and skipped — it never stops the
flow (design §1.4).

Command references (4-5-6 manual): ADDNew p.727; TYPe pp.919-920;
RESUlts:CURRentacq:MEAN? p.882; MEASUrement:DELETEALL p.745
(clears all active measurements before ADDNew; the old bare
"MEASUrement:DELete" here was the same CME defect as
cmd_clear_state — DELete requires <QString>, manual p.744;
fixed 2026-12-11, run-report §17).
"""

# (slot, scope type, python key) — slot order is fixed so the fake
# session and the real instrument use the same mapping.
SLOTS = [
    (1, "FREQUENCY", "frequency_hz"),
    (2, "PERIOD", "period_s"),
    (3, "HIGHTIME", "hightime_s"),
    (4, "LOWTIME", "lowtime_s"),
    (5, "RISETIME", "risetime_s"),
    (6, "FALLTIME", "falltime_s"),
]

TYPE_TO_PYTHON = {
    "FREQUENCY": "frequency_hz",
    "PERIOD": "period_s",
    "HIGHTIME": "hightime_s",
    "LOWTIME": "lowtime_s",
    "RISETIME": "risetime_s",
    "FALLTIME": "falltime_s",
}


# MDO3 fixed slots (manual pp.426-433): TYPe slots 1-4 only,
# types FREQuency/PERIod/RISe/FALL; no HIGHTIME/LOWTIME, no
# ADDNew/DELETEALL. Those two cross-checks are unavailable on
# MDO3 and are omitted explicitly, never sent MSO strings.
MDO_SLOTS = [
    (1, "FREQUENCY", "frequency_hz"),
    (2, "PERIOD", "period_s"),
    (3, "RISETIME", "risetime_s"),
    (4, "FALLTIME", "falltime_s"),
]
_MDO_TYPE = {"FREQUENCY": "FREQuency", "PERIOD": "PERIod",
             "RISETIME": "RISe", "FALLTIME": "FALL"}


def _is_mdo3(model):
    return model in ("MDO32", "MDO34", "MDO3")


def setup_commands(model="MSO46B"):
    """Commands creating the built-in measurements on CH1 (SCL).
    Returns (commands, slot_map {slot: type}). MDO3: four
    fixed slots (see MDO_SLOTS)."""
    if _is_mdo3(model):
        cmds = []
        slot_map = {}
        for slot, mtype, _key in MDO_SLOTS:
            cmds.append("MEASUrement:MEAS%d:SOUrce1 CH1" % slot)
            cmds.append("MEASUrement:MEAS%d:TYPe %s"
                        % (slot, _MDO_TYPE[mtype]))
            cmds.append("MEASUrement:MEAS%d:STATE ON" % slot)
            slot_map[slot] = mtype
        return cmds, slot_map
    cmds = ['MEASUrement:DELETEALL']
    slot_map = {}
    for slot, mtype, _key in SLOTS:
        cmds.append('MEASUrement:ADDNew "Meas%d"' % slot)
        cmds.append("MEASUrement:MEAS%d:TYPe %s" % (slot, mtype))
        cmds.append("MEASUrement:MEAS%d:SOUrce CH1" % slot)
        slot_map[slot] = mtype
    return cmds, slot_map


def read_query(slot, model="MSO46B"):
    """One slot's value query. MDO3: MEAS<x>:VALue? (manual
    p.433); MSO: RESUlts:CURRentacq:MEAN?."""
    if _is_mdo3(model):
        return "MEASUrement:MEAS%d:VALue?" % slot
    return ("MEASUrement:MEAS%d:RESUlts:CURRentacq:MEAN?"
            % slot)


def python_values(results):
    """Like-for-like Python quantities (medians, in scope units).

    Returns {key: value|None}. fSCL median is the report-pool median
    (post-stretching exclusion). tr/tf use the SCL-line median only,
    because the scope measurement is on CH1 (SCL).
    """
    def _med(item, per_line=None):
        r = results.get(item)
        if r is None:
            return None
        if per_line is not None:
            pl = (r.get("per_line") or {}).get(per_line) or {}
            return pl.get("median")
        return r.get("median")

    fscl_med_khz = _med("fSCL")
    return {
        "frequency_hz": (fscl_med_khz * 1e3
                         if fscl_med_khz is not None else None),
        "period_s": (1.0 / (fscl_med_khz * 1e3)
                     if fscl_med_khz else None),
        "hightime_s": ((_med("tHIGH") or 0) * 1e-6
                       if _med("tHIGH") is not None else None),
        "lowtime_s": ((_med("tLOW") or 0) * 1e-6
                      if _med("tLOW") is not None else None),
        "risetime_s": ((_med("tr", "SCL") or 0) * 1e-9
                       if _med("tr", "SCL") is not None else None),
        "falltime_s": ((_med("tf", "SCL") or 0) * 1e-9
                       if _med("tf", "SCL") is not None else None),
    }


def compare(scope_values, py_values, dt_ns, slots=None):
    """Compare scope built-in values with Python medians.

    scope_values: {key: float|None} in scope units (Hz / s).
    dt_ns: sampling interval in ns; tolerance = 2*dt in the time
    domain. FREQUENCY is compared in the period domain (its
    tolerance converts as df = f^2 * 2*dt).
    Returns {"comparisons": [...], "n_match": int, "n_flagged": int,
             "n_error": int}.
    """
    tol_s = 2.0 * dt_ns * 1e-9
    out = {"comparisons": [], "n_match": 0, "n_flagged": 0, "n_error": 0}
    for _slot, mtype, key in (slots if slots is not None
                              else SLOTS):
        scope_v = scope_values.get(key)
        py_v = py_values.get(key)
        rec = {"type": mtype, "scope": scope_v, "python": py_v,
               "tolerance": None, "diff": None, "status": "error"}
        if scope_v is None or py_v is None:
            rec["note"] = ("missing value (scope or python); skipped, "
                           "does not stop the flow")
            out["n_error"] += 1
            out["comparisons"].append(rec)
            continue
        if key == "frequency_hz":
            # Compare in the period domain.
            scope_p = 1.0 / scope_v if scope_v else None
            py_p = 1.0 / py_v if py_v else None
            if scope_p is None or py_p is None:
                rec["note"] = "frequency is zero; cannot compare"
                out["n_error"] += 1
            else:
                diff = abs(scope_p - py_p)
                rec["diff"] = diff
                rec["tolerance"] = tol_s
                rec["status"] = ("match" if diff <= tol_s
                                 else "flagged")
                rec["note"] = ("period-domain comparison (scope "
                               "FREQUENCY is a MEAN, Python is the "
                               "report-pool median)")
        else:
            diff = abs(float(scope_v) - float(py_v))
            rec["diff"] = diff
            rec["tolerance"] = tol_s
            rec["status"] = "match" if diff <= tol_s else "flagged"
        if rec["status"] == "match":
            out["n_match"] += 1
        elif rec["status"] == "flagged":
            out["n_flagged"] += 1
        else:
            out["n_error"] += 1
        out["comparisons"].append(rec)
    return out
