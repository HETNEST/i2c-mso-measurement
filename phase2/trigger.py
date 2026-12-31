#!/usr/bin/env python3
"""
Phase 2 trigger — Stage 2 (design §5.3; plan §2.2 W0').

Two pieces, both about the G2 functional question:

  1. verify_bus_trigger_functional(session, capability): the W0'
     functional verification. It TRIES the Bus trigger setup on the
     instrument (a known address + data) and reads the instrument's
     error queue afterwards. Success means "Bus trigger works on
     THIS instrument" — it does NOT prove SUP4-SREMBD itself
     contains the trigger (that attribution is Phase 3, P3-2). The
     result is recorded in the capability profile as bus_trigger
     True/False plus trigger_license_source, with the DEMO-LICENCE
     caveat when the source is the demo licence.

  2. Degraded-path decision (used by Stage2Flow): when the
     capability says bus_trigger is False, Address/Data trigger is
     NOT attempted; the flow falls back to EDGE trigger (CH1 rising
     edge) and finds transactions in Python. EDGE, not BUS START:
     START trigger is itself a Bus trigger type (TRIGger:A:TYPe
     BUS), so an instrument without Bus trigger rejects it too.
     The GUI must show the Address/Data option as unavailable —
     never pretend the target was triggered.
     When bus_trigger is "unknown" (W0' not run yet), the flow
     refuses to configure any trigger and tells the caller to run
     W0' first. This is the G2 gate (design §5.3, Verifier §0).
"""
from instrument import cmd_setup_i2c_trigger
from live_session import split_event_messages


def verify_bus_trigger_functional(session, capability, address7=0x50,
                                  data=(0x17,), direction="NOCARE"):
    """W0': try a Bus trigger setup and see whether the instrument
    accepts it. Returns a report dict and updates the capability
    profile (bus_trigger + trigger_license_source).

    The trial writes the full Address/Data trigger command set for a
    known transaction (default 0x50 + data 0x17, the golden first
    transaction) and then drains EVMsg? and checks the *ESR? error
    bits (0x3C; an OPC-only ESR is benign). Any error means the
    trigger is not available on this instrument.
    """
    cmds = cmd_setup_i2c_trigger(
        address7=address7, data=list(data),
        direction=direction,
        model=getattr(capability, "model", None) or "MSO46B")
    for c in cmds:
        session.write(c)
    # Informational system events (401 Power on etc., see
    # live_session.INFO_EVENT_CODES) are not a rejection; every
    # error code / ESR error bit still fails W0'.
    info, errs = split_event_messages(session.drain_errors())
    esr = session.check_esr()
    licenses = list(capability.licenses or [])
    if errs or esr:
        capability.set_bus_trigger(False)
        return {"w0prime": "failed",
                "bus_trigger": False,
                "trigger_license_source": None,
                "commands": cmds,
                "errors": errs, "info_events": info,
                "esr": esr,
                "note": ("Bus trigger setup was rejected by the "
                         "instrument (EVMsg?=%r ESR error bits=%s). "
                         "Address/Data trigger is not available; the "
                         "flow must use the EDGE degraded path (CH1 "
                         "rising edge + Python transaction search). "
                         "This is NOT a Stage 2 failure (design §5.3)."
                         % (errs, esr))}
    # Licence is not queried (Maintainer 2026-12-23): with no supplied
    # list the source is honestly "unknown", never a guessed
    # licence name.
    source = _license_source(licenses) or "unknown"
    capability.set_bus_trigger(True, source=source)
    note = ("Bus trigger setup accepted on this instrument "
            "(address 0x%02X, data %s)."
            % (address7, " ".join("%02X" % b for b in data)))
    if source == "unknown":
        note += (" Licence was not queried (ignored by ruling); "
                 "trigger licence source is unknown/unconfirmed.")
    if source == "DEMO-LICENCE":
        note += (" Trigger capability here comes from the DEMO licence "
                 "DEMO-LICENCE; it does NOT prove SUP4-SREMBD itself "
                 "contains the trigger (Phase 3, P3-2).")
    return {"w0prime": "passed",
            "bus_trigger": True,
            "trigger_license_source": source,
            "commands": cmds,
            "errors": errs, "info_events": info,
            "esr": esr,
            "note": note}


def _license_source(licenses):
    """Derive the trigger licence source from the licence list.

    A licence name containing SREMBD is the trigger's home; if the
    list has no SREMBD entry but has DEMO-LICENCE, the demo licence is
    the only possible source and must be named as such.
    """
    for lic in licenses:
        if "SREMBD" in lic:
            return lic
    for lic in licenses:
        if lic == "DEMO-LICENCE":
            return "DEMO-LICENCE"
    return None


def degraded_trigger_plan(capability):
    """Decide the trigger path from the capability state.

    Returns ("bus", None) / ("degraded", reason) / ("blocked",
    reason). "blocked" means W0' has not run yet — the caller must
    run verify_bus_trigger_functional() first, not guess.
    """
    mode = capability.trigger_mode()
    if mode == "bus":
        return "bus", None
    if mode == "degraded":
        return ("degraded",
                "Bus trigger is not available on this instrument "
                "(bus_trigger=false). Using EDGE trigger (CH1 rising "
                "edge) + Python transaction search — BUS START is not "
                "a fallback here, it needs the Bus trigger type too; "
                "the GUI must show Address/Data trigger as "
                "unavailable.")
    return ("blocked",
            "Bus trigger availability is unknown (bus_trigger="
            "\"unknown\"). Run W0' functional verification first; "
            "do not configure any trigger before that.")
