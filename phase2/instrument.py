#!/usr/bin/env python3
"""
Phase 2 instrument layer — SCPI translation (design §3.4, §2.2).

ALL SCPI strings in the project are built here and nowhere else.
acquisition.py calls these builders; the GUI and the measurement
engine never see an SCPI string. Page numbers refer to the 4-5-6
Series MSO Programmer Manual (077-1898-05); MSO 2 / MDO 3 differences
come from the three-manual SCPI report and are selected by
capability.model_entry()["command_tree"] / model. v32 (Maintainer
2026-12-23): 2/4/5 Series MSO (incl. non-B) share the new tree;
MDO32/MDO34 take the independent MDO3 path below, translated
command-by-command from the 3 Series MDO manual (077149806;
PDF page numbers cited per builder). Anything the MDO manual
does not document is NOT silently sent the MSO string: it is
either translated, explicitly degraded, or refused (see the
v32 acceptance note's 待查證清單).

Two threshold systems, kept separate (design §0.1.3, risk R-8):
  * measurement reference levels: 0.3/0.7 x VDD (setup_ref_levels)
  * bus decode threshold: default 0.5 x VDD (setup_i2c_decode)
They are different functions with different parameters; the GUI shows
them in separate fields. The Bus trigger has NO independent level
command — its level comes from the decode threshold (gap G7).
"""
import csv

import numpy as np


def _is_mdo3(model):
    """MDO3 path selector: actual model (MDO32/MDO34) or the
    legacy "MDO3" token older callers/tests pass."""
    return model in ("MDO32", "MDO34", "MDO3")

# ------------------------------------------------------------------
# Step 2: state cleanup (manual pp.469, 607, 744)
# ------------------------------------------------------------------
def cmd_clear_state(model="MSO46B"):
    """Clear previous state before a run.

    BUGFIX 2026-12-11 (S1 live failure, Maintainer 2026-12-11 10:49,
    run-report §17): the old second command was bare
    "MEASUrement:DELete". The 4-5-6 manual p.744 defines
    MEASUrement:DELete <QString> — the measurement name
    ("MEAS<NR1>") is a REQUIRED argument; sent without it the scope
    rejects the command with CME (ESR 0x20) and step 2 fails.
    MEASUrement:DELETEALL (no argument, manual p.745) deletes all
    active measurement instances, which is exactly what step 2 wants;
    the MSO 2 manual (077-1776-08, p.2-422) defines the same
    command. MDO 3 has neither DELETEALL nor ADDNew (fixed
    MEAS<x>:STATE slots, manual p.426): its cleanup is *CLS
    only here; builtin_check's MDO path owns the slots.
    """
    if _is_mdo3(model):
        return ["*CLS"]
    return ["*CLS", "MEASUrement:DELETEALL"]


def cmd_read_errors():
    return "EVMsg?"


# ------------------------------------------------------------------
# Step 0.5: default setup (Maintainer 2026-12-11 14:14 — S1 new direction)
# ------------------------------------------------------------------
def cmd_default_setup():
    """*RST — reset the instrument to factory default settings
    (4-5-6 manual p.1166; cross-series doc §1: "重設為出廠預設值").
    The manual states *RST resets only the programmable-interface
    settings and does NOT change user-interface settings; that is
    exactly what the flow needs — every measurement-relevant
    setting (channels, horizontal, trigger, bus) is re-written by
    steps 3-7 afterwards. The front-panel Default Setup button is
    the UI equivalent; its SCPI twin RECAll:SETUp FACtory (manual
    p.1151) additionally recalls UI settings, which the flow does
    not need.

    REVERSAL (run-report §21): the flow previously never reset the
    instrument ("live 流程不重置儀器，避免清掉用戶設定",
    run-report §13.2) — Maintainer 2026-12-11 overruled this: S1 now
    starts from a known default state so a stale trigger, scale,
    or bus setup from a previous session cannot leak into the
    measurement. The caller waits for *OPC? after writing it.
    """
    return "*RST"


# ------------------------------------------------------------------
# Step 3: channel setup (manual pp.445-468)
# ------------------------------------------------------------------
# Channel bandwidth choices (Maintainer 2026-12-23): "full" = no limit
# (the historical behaviour), "20mhz" = limit both channels to
# 20 MHz. Manual basis, re-verified 2026-12-23 against the goal
# files reference PDFs: 4-5-6 Series Programmer Manual p.445 and
# 2 Series MSO Programmer Manual pp.2-185~2-186 both define
# CH<x>:BANdwidth {<NR3>|FULl} / CH<x>:BANdwidth?, example
# "CH1:BANDWIDTH 20 sets the bandwidth of Channel 1 to 20 MHz",
# query returns the approximate realized bandwidth in Hz
# (example 500.0000E+06), <NR3> is geometrically rounded to an
# available bandwidth, FULl disables limiting. NOTE the 3 Series
# MDO manual (p.2-199) example writes 20E6 instead -- a different
# unit convention, so the MDO3 path writes 20E6 (v32). Either
# way the flow's readback verification rejects any realized
# value that is not ~20 MHz instead of silently accepting a
# wrong-unit write.
CHANNEL_BANDWIDTHS = ("full", "20mhz")
BANDWIDTH_20MHZ_HZ = 20.0e6


def cmd_channel_bandwidth(ch, bandwidth="full", model="MSO46B"):
    """CH<x>:BANdwidth FULl | 20 (MSO) | 20E6 (MDO3, p.221)."""
    if bandwidth == "full":
        return "CH%d:BANdwidth FULl" % ch
    if bandwidth == "20mhz":
        arg = "20E6" if _is_mdo3(model) else "20"
        return "CH%d:BANdwidth %s" % (ch, arg)
    raise ValueError("unknown channel bandwidth %r (expected %s)"
                     % (bandwidth, "/".join(CHANNEL_BANDWIDTHS)))


def cmd_channel_bandwidth_query(ch):
    """CH<x>:BANdwidth? — approximate realized bandwidth, Hz."""
    return "CH%d:BANdwidth?" % ch


def cmd_setup_channel(ch, vdd, scale_v_per_div=1.0, offset_v=2.5,
                      bandwidth="full", model="MSO46B"):
    """CH<x>: DC coupling, 1 MOhm termination (TPP1000 passive probe —
    never 50 Ohm), channel bandwidth (full / 20 MHz limit,
    Maintainer 2026-12-23), scale/offset.

    VDD 5 V: 1 V/div puts the ~5 V waveform over ~5 divisions.

    NOTE (run-report §20): the TERmination write is always emitted
    here; the FLOW decides what a rejection means. With a probe
    attached the scope rejects this write with error 241 "Hardware
    missing" (manual p.468: available arguments depend on the
    attached accessories) and acquisition._write_termination
    tolerates exactly that error, reads TERmination? back and
    continues. The decision is deliberately probe-independent:
    MSO 2 has the TERmination command but NO probe SCPI at all, so
    no PRObe:ID? branch may gate the write (Maintainer 2026-12-11 11:48).
    """
    return [
        "CH%d:COUPling DC" % ch,
        "CH%d:TERmination 1.0E6" % ch,
        cmd_channel_bandwidth(ch, bandwidth, model=model),
        "CH%d:SCAle %g" % (ch, scale_v_per_div),
        "CH%d:OFFSet %g" % (ch, offset_v),
    ]


def cmd_termination_query(ch):
    """CH<x>:TERmination? — read back the termination after a
    rejected TERmination write (error 241, hardware-fixed
    termination); the flow records the readback in live_meta
    instead of failing (run-report §20). Manual p.468."""
    return "CH%d:TERmination?" % ch


def cmd_channel_enable(ch, model="MSO46B"):
    """DISPlay:GLOBal:CH<x>:STATE ON — display (enable) a channel.
    Maintainer 2026-12-11 S1 sequence step 2 ("CH1 & CH2 enable").
    After *RST the default setup leaves CH2 off; the fetch
    preflight (waveform_fetch.preflight_sources) treats display-off
    as "no data" (warning-only), and the screen shows nothing for
    the user — so the flow turns both channels on explicitly in
    step 3 and reads the state back (invariant a). Manual p.502
    (query form; the same command group is already queried
    unguarded by the fetch preflight on every model, so no new
    cross-series risk). MDO3 has no DISPlay:GLOBal group: its
    channel display switch is SELect:CH<x> {ON|OFF} (manual
    p.701; also resets acquisition -- step 3 runs before any
    acquisition, so that is harmless here)."""
    if _is_mdo3(model):
        return "SELect:CH%d ON" % ch
    return "DISPlay:GLOBal:CH%d:STATE ON" % ch


def cmd_channel_enable_query(ch, model="MSO46B"):
    """DISPlay:GLOBal:CH<x>:STATE? — read back the channel display
    state; the live instrument answers "1" (step-3 probe,
    2026-12-11). MDO3: SELect:CH<x>? (manual p.701)."""
    if _is_mdo3(model):
        return "SELect:CH%d?" % ch
    return "DISPlay:GLOBal:CH%d:STATE?" % ch


def cmd_probe_id(ch):
    return "CH%d:PRObe:ID?" % ch


def cmd_probe_gain(ch):
    return "CH%d:PRObe:GAIN?" % ch


# ------------------------------------------------------------------
# Step 4: horizontal / acquisition (manual pp.217-220, 655-661)
# ------------------------------------------------------------------
MDO_RECORD_LENGTHS = (1000, 10000, 100000, 1000000, 5000000,
                      10000000)


def mdo_record_length(requested):
    """Next documented MDO3 record length >= requested
    (manual p.339), capped at 10M."""
    for value in MDO_RECORD_LENGTHS:
        if requested <= value:
            return value
    return MDO_RECORD_LENGTHS[-1]


def cmd_setup_horizontal(record_length, timebase_s_per_div,
                          position=50, model="MSO46B"):
    """HORizontal:RECOrdlength REQUIRES Manual mode first (SCPI report
    correction: set MANual before RECOrdlength or the command is void).
    ACQuire:STOPAfter SEQuence = single acquisition for measurement.
    """
    cmds = []
    samplerate = record_length / (timebase_s_per_div * 10.0)
    if _is_mdo3(model):
        # MDO3 (manual p.339): no HORizontal:MODe/CONFIGure;
        # RECOrdlength is set directly and only takes the
        # discrete values 1k/10k/100k/1M/5M/10M. Snap UP to
        # the next documented value (never coarser dt than
        # requested; the readback/degradation logic records
        # the actual). SAMPLERate is query-only (p.340).
        record_length = mdo_record_length(record_length)
        cmds += ["HORizontal:RECOrdlength %d" % record_length]
    else:
        # v37.6 (record-length audit, manual 077-1898-06):
        # RL = SR x window, so capping points at a fixed window
        # requires lowering SR too. Formal path carries :MODE:
        # (HORizontal:MODE:SAMPLERate / MODE:RECOrdlength); the
        # legacy HORizontal:RECOrdlength write alone left the
        # MSO58B at 6.25 GS/s / 12.5M pts for a 2 ms window.
        # Sequence: MANual -> SAMPLERate -> RECOrdlength last.
        # MSO2 shares the command set (not page-verified;
        # readback decides, degradation is recorded).
        cmds += [
            "HORizontal:MODe MANual",
            "HORizontal:MODe:MANual:CONFIGure RECORDLength",
            "HORizontal:MODE:SAMPLERate %g" % samplerate,
            "HORizontal:MODE:RECOrdlength %d" % record_length,
        ]
    cmds += [
        "HORizontal:SCAle %g" % timebase_s_per_div,
        "HORizontal:POSition %g" % position,
        "ACQuire:MODe SAMple",
        "ACQuire:STOPAfter SEQuence",
    ]
    return cmds


def cmd_horizontal_record_length_query():
    """HORizontal:RECOrdlength? -- read back the record length
    in points (HiSLIP A/B probe original-setup capture)."""
    return "HORizontal:RECOrdlength?"


def cmd_restore_horizontal(timebase_s_per_div, record_length):
    """Restore a previously read horizontal scale/record length
    (HiSLIP A/B timing probe cleanup, Maintainer 2026-12-23). Only
    the two values the probe changed; no mode/acquire writes."""
    return ["HORizontal:SCAle %g" % timebase_s_per_div,
            "HORizontal:RECOrdlength %d" % record_length]


# ------------------------------------------------------------------
# Step 5: measurement reference levels (manual pp.730-731, 952)
# ------------------------------------------------------------------
def ref_levels(vdd, levels_v=None):
    """Measurement levels: 0.3 x VDD and 0.7 x VDD. VDD is a parameter
    (user input, default 5.0 V) — never hard-coded into a command.
    levels_v=(low, high) absolute volts overrides for SMBus fixed
    thresholds (VIL 0.8 V / VIH 1.35 or 2.1 V, v37); the SCPI
    strings are the same absolute-level commands either way."""
    if levels_v is not None:
        low, high = levels_v
    else:
        low, high = 0.3 * vdd, 0.7 * vdd
    return {"rise_low": low, "rise_high": high,
            "fall_low": low, "fall_high": high}


def cmd_setup_ref_levels(ch, vdd, model="MSO46B", levels_v=None):
    lv = ref_levels(vdd, levels_v=levels_v)
    if _is_mdo3(model):
        # MDO3 (manual pp.434-437): one global pair, no
        # per-channel/per-edge levels. METHod ABSolute first,
        # then HIGH=0.7xVDD / LOW=0.3xVDD. The ch argument is
        # meaningless here; acquisition writes this once.
        return [
            "MEASUrement:REFLevel:METHod ABSolute",
            "MEASUrement:REFLevel:ABSolute:HIGH %g"
            % lv["rise_high"],
            "MEASUrement:REFLevel:ABSolute:LOW %g"
            % lv["rise_low"],
        ]
    return [
        "MEASUrement:REFLevels:TYPE PERSource",
        "MEASUrement:CH%d:REFLevels:ABSolute:TYPE UNIQue" % ch,
        "MEASUrement:CH%d:REFLevels:ABSolute:RISEHigh %g" % (ch, lv["rise_high"]),
        "MEASUrement:CH%d:REFLevels:ABSolute:RISELow %g" % (ch, lv["rise_low"]),
        "MEASUrement:CH%d:REFLevels:ABSolute:FALLHigh %g" % (ch, lv["fall_high"]),
        "MEASUrement:CH%d:REFLevels:ABSolute:FALLLow %g" % (ch, lv["fall_low"]),
    ]


# ------------------------------------------------------------------
# Step 6: Bus decode setup (manual pp.294, 328-331, 418, 564)
# ------------------------------------------------------------------
def decode_threshold(vdd, fraction=0.5):
    """Decode threshold, default 0.5 x VDD. Separate from the 0.3/0.7
    measurement levels — different function, different parameter."""
    return fraction * vdd


def cmd_setup_i2c_decode(bus="B1", clock_ch=1, data_ch=2, vdd=5.0,
                         threshold=None, model="MSO46B",
                         include_rw=False):
    thr = threshold if threshold is not None else decode_threshold(vdd)
    # BUS:ADDNew first, always: Maintainer' recorded manual operation
    # (scope_operation.txt 2026-12-11) starts the bus setup with
    # "add new bus1", and S1 now begins with *RST, after which no
    # bus exists — the v10 probe confirmed ADDNew is accepted on
    # the post-*RST MSO46B. Addressing B1 directly without ADDNew
    # only worked before because a bus from an earlier session was
    # still there (G6); after *RST that is no longer guaranteed.
    # (The old code wrote ADDNew for MSO24 only.)
    if _is_mdo3(model):
        # MDO3 decode (manual pp.173-207): no BUS:ADDNew, no
        # per-line THReshold, no DISplay:WAVEView bus state.
        # Sources BUS:B1:I2C:CLOCk/DATa:SOUrce (pp.177-178),
        # level via bus-level BUS:THReshold:CH<x> (p.206, one
        # threshold per channel, shared decode+trigger),
        # RWINClude (p.177), FORMat HEXadecimal (p.174),
        # display BUS:B1:STATE ON (p.200).
        return [
            "BUS:%s:TYPe I2C" % bus,
            "BUS:%s:I2C:CLOCk:SOUrce CH%d" % (bus, clock_ch),
            "BUS:%s:I2C:DATa:SOUrce CH%d" % (bus, data_ch),
            "BUS:THReshold:CH%d %g" % (clock_ch, thr),
            "BUS:THReshold:CH%d %g" % (data_ch, thr),
            "BUS:%s:I2C:ADDRess:RWINClude %d" % (bus, 1 if include_rw else 0),
            "BUS:%s:DISplay:FORMat HEXadecimal" % bus,
            "BUS:%s:STATE ON" % bus,
        ]
    cmds = ['BUS:ADDNew "%s"' % bus,
            "BUS:%s:TYPe I2C" % bus]
    cmds += [
        "BUS:%s:I2C:CLOCk:SOUrce CH%d" % (bus, clock_ch),
        "BUS:%s:I2C:DATa:SOUrce CH%d" % (bus, data_ch),
        "BUS:%s:I2C:CLOCk:THReshold %g" % (bus, thr),
        "BUS:%s:I2C:DATa:THReshold %g" % (bus, thr),
        "BUS:%s:I2C:RWINADDR %d" % (bus, 1 if include_rw else 0),  # v37.10 Include R/W (app note p.4); 0 = 7-bit address
        "BUS:%s:DISplay:FORMat HEX" % bus,
        "DISplay:WAVEView1:BUS:%s:STATE ON" % bus,
    ]
    return cmds


# ------------------------------------------------------------------
# Step 7: trigger (manual pp.1637-1640, 1701-1702, 1718, 1725-1726)
# Stage 1 uses EDGE / START only. Bus trigger is Stage 2 and is
# gated by capability.trigger_mode() == "bus" (see acquisition.py).
# ------------------------------------------------------------------
def cmd_setup_edge_trigger(ch=1, slope="RISe"):
    return [
        "TRIGger:A:TYPe EDGE",
        "TRIGger:A:EDGE:SOUrce CH%d" % ch,
        "TRIGger:A:EDGE:SLOPe %s" % slope,
        "TRIGger:A:MODe NORMal",
    ]


I2C_TRIGGER_CONDITIONS = ("STARt", "STOP", "REPEATstart", "ACKMISS",
                          "ADDRess", "DATa", "ADDRANDDATA")


def cmd_setup_i2c_condition_trigger(condition, bus="B1",
                                    model="MSO46B"):
    """Bus trigger on a plain I2C condition (manual p.1638:
    TRIGger:A:BUS:B<x>:I2C:CONDition {STARt|STOP|REPEATstart|
    ACKMISS|ADDRess|DATa|ADDRANDDATA}). STARt/STOP/REPEATstart/
    ACKMISS need no address/data values; ADDRess/DATa/ADDRANDDATA
    go through cmd_setup_i2c_trigger (binary value strings).
    Offline fake-verified 2026-12-14; STOP/REPEATstart/ACKMISS
    still await a live probe on Maintainer' PC (probe-first)."""
    if condition not in I2C_TRIGGER_CONDITIONS:
        raise ValueError("unknown I2C trigger condition %r (manual "
                         "p.1638: %s)" % (condition,
                                           "|".join(
                                               I2C_TRIGGER_CONDITIONS)))
    # MDO3 condition enum spells DATA, not DATa (manual
    # p.750), and carries ADDRess:TYPe (only USER supported,
    # pp.748-749) -- set it explicitly on the MDO path.
    cond = condition
    cmds = ["TRIGger:A:TYPe BUS",
            "TRIGger:A:BUS:SOUrce %s" % bus]
    if _is_mdo3(model):
        if cond == "DATa":
            cond = "DATA"
        cmds.append(
            "TRIGger:A:BUS:%s:I2C:ADDRess:TYPe USER" % bus)
    cmds += [
        "TRIGger:A:BUS:%s:I2C:CONDition %s" % (bus, cond),
        "TRIGger:A:MODe NORMal",
    ]
    return cmds


def cmd_setup_start_trigger(bus="B1", model="MSO46B"):
    return cmd_setup_i2c_condition_trigger("STARt", bus=bus,
                                           model=model)


def cmd_setup_i2c_trigger(bus="B1", address7=None, data=None,
                          direction="NOCARE", address10=None,
                          model="MSO46B", address_pattern=None):
    """Address/Data Bus trigger. address7 is the 7-BIT address itself
    (e.g. 0x50), NOT the address byte with the R/W bit (0xA0).
    data: list of byte values, or None for address-only trigger.
    CALLER MUST CHECK capability.trigger_mode() == 'bus' first.

    VALUE FORMAT — BINARY, not hex (4-5-6 manual pp.1638/1640;
    LRN_CMP.py evidence 2026-12-11): TRIGger:A:BUS:B<x>:I2C:ADDRess:
    VALue takes a BINARY address string ("only allowed characters
    are 0, 1, and X"; the manual example writes "1011" and the scope
    stores it right-aligned as "XXX1011"), and DATa:VALue takes a
    BINARY data string (8 bits per byte, same 0/1/X alphabet). X is
    don't-care. The flow therefore formats the address as 7-bit
    binary and each data byte as 8-bit binary: 0x50 -> "1010000",
    0x17 -> "00010111". The OLD code wrote hex ("50"/"17") and the
    scope parsed it per character as binary: '5'/'7' are not binary
    digits, so the stored values came back "XXXXXX0"/"XXXXXX1X"
    (v10 probe run 2026-12-11 14:44) — a nearly-wildcard trigger
    that matches almost any write address. Never write hex here.
    """
    if address7 is not None and address10 is not None:
        raise ValueError("address7 and address10 are mutually "
                         "exclusive")
    # v37.10 wildcard address (demo guide p.5: hex 1X triggers
    # 0x10-0x1F): address_pattern is the binary 0/1/X mask
    # string written verbatim to ADDRess:VALue (manual p.1638
    # alphabet), 7 chars = ADDR7, 10 chars = ADDR10.
    if address_pattern is not None:
        if address7 is not None or address10 is not None:
            raise ValueError("address_pattern is mutually "
                             "exclusive with address7/address10")
        if len(address_pattern) not in (7, 10) or any(
                c not in "01X" for c in address_pattern):
            raise ValueError(
                "address_pattern must be 7 or 10 chars of 0/1/X, "
                "got %r" % (address_pattern,))
    if address7 is None and address10 is None \
            and address_pattern is None and data is None:
        raise ValueError("Address/Data trigger needs an address, data, "
                         "or both — use START/EDGE fallback otherwise")
    if address7 is not None and not 0 <= address7 <= 0x7F:
        raise ValueError("7-bit address out of range: 0x%02X "
                         "(ADDR7 mode takes 0x00-0x7F)" % address7)
    # ADDR10 (manual p.1637 MODe {ADDR7|ADDR10}; p.1638 VALue is
    # "up to 7 or 10-bits depending on the address mode", chars
    # 0/1/X): 10-bit value formatted as 10-char binary, same
    # never-hex rule as ADDR7.
    if address10 is not None and not 0 <= address10 <= 0x3FF:
        raise ValueError("10-bit address out of range: 0x%03X "
                         "(ADDR10 mode takes 0x000-0x3FF)" % address10)
    if data is not None:
        for b in data:
            if not 0 <= b <= 0xFF:
                raise ValueError("data byte out of range: 0x%02X "
                                 "(one byte takes 0x00-0xFF)" % b)
    cmds = [
        "TRIGger:A:TYPe BUS",
        "TRIGger:A:BUS:SOUrce %s" % bus,
    ]
    if _is_mdo3(model):
        # ADDRess:TYPe USER is the only supported type
        # (manual pp.748-749); write it explicitly.
        cmds.append(
            "TRIGger:A:BUS:%s:I2C:ADDRess:TYPe USER" % bus)
    has_addr = (address7 is not None or address10 is not None
                or address_pattern is not None)
    if has_addr and data is not None:
        cmds.append("TRIGger:A:BUS:%s:I2C:CONDition ADDRANDDATA" % bus)
    elif has_addr:
        cmds.append("TRIGger:A:BUS:%s:I2C:CONDition ADDRess" % bus)
    else:
        # MDO3 enum: DATA (manual p.750); MSO: DATa.
        cond = "DATA" if _is_mdo3(model) else "DATa"
        cmds.append("TRIGger:A:BUS:%s:I2C:CONDition %s"
                    % (bus, cond))
    if address7 is not None:
        cmds += [
            "TRIGger:A:BUS:%s:I2C:ADDRess:MODe ADDR7" % bus,
            'TRIGger:A:BUS:%s:I2C:ADDRess:VALue "%s"'
            % (bus, format(address7, "07b")),
        ]
    if address10 is not None:
        cmds += [
            "TRIGger:A:BUS:%s:I2C:ADDRess:MODe ADDR10" % bus,
            'TRIGger:A:BUS:%s:I2C:ADDRess:VALue "%s"'
            % (bus, format(address10, "010b")),
        ]
    if address_pattern is not None:
        cmds += [
            "TRIGger:A:BUS:%s:I2C:ADDRess:MODe %s"
            % (bus, "ADDR7" if len(address_pattern) == 7
               else "ADDR10"),
            'TRIGger:A:BUS:%s:I2C:ADDRess:VALue "%s"'
            % (bus, address_pattern),
        ]
    if data is not None:
        cmds += [
            "TRIGger:A:BUS:%s:I2C:DATa:DIRection %s" % (bus, direction),
            "TRIGger:A:BUS:%s:I2C:DATa:SIZe %d" % (bus, len(data)),
            'TRIGger:A:BUS:%s:I2C:DATa:VALue "%s"'
            % (bus, "".join(format(b, "08b") for b in data)),
        ]
    cmds.append("TRIGger:A:MODe NORMal")
    return cmds


# ------------------------------------------------------------------
# Step 8: single acquisition (manual pp.218, 220, 963, 1732)
# ------------------------------------------------------------------
def cmd_acquire_run():
    return "ACQuire:STATE RUN"


def cmd_acquire_stop():
    return "ACQuire:STATE STOP"


def cmd_trigger_state():
    return "TRIGger:STATE?"


def cmd_trigger_type_query():
    """TRIGger:A:TYPe? — read back the A-trigger type (EDGE / BUS
    / ...). Step_autoset reads it after AUTOSet EXECute to prove
    Autoset did not replace the Bus trigger with an edge trigger
    (run-report §21). Live evidence: returns "BUS" (W0' 2026-12-11)."""
    return "TRIGger:A:TYPe?"


def cmd_channel_scale_query(ch):
    """CH<x>:SCAle? — read back the vertical scale (step_autoset
    compares it with the flow's explicit 1 V/div target)."""
    return "CH%d:SCAle?" % ch


def cmd_horizontal_scale_query():
    """HORizontal:SCAle? — read back the timebase (step_autoset
    compares it with the flow's explicit 50 us/div target)."""
    return "HORizontal:SCAle?"


def cmd_horizontal_samplerate_query():
    """HORizontal:SAMPLERate? — read back the samplerate (step
    4 already queries this inline; the helper centralises the
    string for step_autoset's dt check)."""
    return "HORizontal:SAMPLERate?"


def cmd_trigger_level_query(ch=1):
    """TRIGger:A:LEVel:CH<x>? — read back the A-trigger level for
    channel x. Confirmed in all three manuals (4-5-6 p.1703; MSO 2
    pp.700-701; MDO 3 p.800; cross-series doc §5.4), so it is safe
    to query in the flow on every supported model. Step 7 records
    it in live_meta (run-report §21): S1 v9 left the level at the
    instrument's residual value and step 8 then timed out, so the
    level must be visible in the log instead of assumed."""
    return "TRIGger:A:LEVel:CH%d?" % ch


def cmd_autoset_execute():
    """AUTOSet EXECute — run the instrument's autoset (MDO
    SimplePlot L42 uses `autoset EXECUTE`; SCPI is
    case-insensitive). Autoset adjusts vertical scale, horizontal
    scale, and the trigger level to the live signal.

    REVERSAL (run-report §21): the flow previously never used
    autoset ("全程式無 AUTOSet", run-report §13.2 — scales are set
    explicitly by steps 3/4 because autoset would disturb the
    measurement conditions). Maintainer 2026-12-11 overruled this: S1
    now runs Autoset after the trigger setup (his sequence step 9),
    because it also establishes a sane trigger level — the gap
    that left step 8 with a residual 2.32 V level. The flow then
    VERIFIES what autoset left behind (step_autoset): trigger type
    must still be BUS, bus thresholds unchanged, and scale /
    timebase / record length / dt must meet the measurement needs
    — anything that does not is re-applied explicitly (step
    7c-reapply). Autoset is therefore a starting point the flow
    corrects, never a blind trust."""
    return "AUTOSet EXECute"


def cmd_bus_threshold_query(bus="B1", line="CLOCk",
                            model="MSO46B"):
    """BUS:<bus>:I2C:<CLOCk|DATa>:THReshold? — read back the bus
    decode threshold for one line (the level the Bus trigger uses;
    step 6 sets both to decode_threshold(vdd), 2.5 V at VDD 5 V).
    Read after Autoset to prove autoset did not move the trigger
    threshold. Query forms follow the setup writes in
    cmd_setup_i2c_decode. MDO3: BUS:THReshold:CH<x>? (manual
    p.206); the flow fixes CLOCk=CH1 / DATa=CH2."""
    if _is_mdo3(model):
        ch = 1 if line == "CLOCk" else 2
        return "BUS:THReshold:CH%d?" % ch
    return "BUS:%s:I2C:%s:THReshold?" % (bus, line)


def cmd_trigger_bus_source_query():
    """TRIGger:A:BUS:SOUrce? — read back which bus the Bus trigger
    watches (S1: B1). Probe readback (test_trigger_probe.py)."""
    return "TRIGger:A:BUS:SOUrce?"


def cmd_trigger_bus_condition_query(bus="B1"):
    """TRIGger:A:BUS:<bus>:I2C:CONDition? — read back the Bus
    trigger condition (S1: ADDRANDDATA for address 0x50 + data
    0x17). Probe readback."""
    return "TRIGger:A:BUS:%s:I2C:CONDition?" % bus


# ------------------------------------------------------------------
# Step 10: waveform fetch (manual pp.206-207, 483-493, 1748-1760)
# ------------------------------------------------------------------
def cmd_waveform_fetch(ch, record_length):
    """WFMOutpre + CURVe? sequence for one channel. DATa:RESample is
    always 1 for measurement — never downsampled (design §3.3)."""
    return [
        "DATa:SOUrce CH%d" % ch,
        "DATa:ENCdg SRIbinary",
        "WFMOutpre:BYT_Nr 2",
        "DATa:STARt 1",
        "DATa:STOP %d" % record_length,
        "WFMOutpre?",
        "CURVe?",
    ]


_WFMOUTPRE_REQUIRED = ("BYT_NR", "BIT_NR", "ENCDG", "BN_FMT", "BYT_OR",
                       "NR_PT", "XINCR", "XZERO", "PT_OFF", "YMULT",
                       "YOFF", "YZERO")
_WFMOUTPRE_INT = ("BYT_NR", "BIT_NR", "NR_PT", "PT_OFF")
_WFMOUTPRE_FLOAT = ("XINCR", "XZERO", "YMULT", "YOFF", "YZERO")
# Every key the manual documents for WFMOutpre? (4-5-6 manual
# pp.1748-1760 + Appendix D pp.1840-1853). Used only to tell the
# keyed reply form apart from the bare positional form.
_WFMOUTPRE_KEYS = frozenset(_WFMOUTPRE_REQUIRED) | frozenset((
    "WFID", "PT_FMT", "XUNIT", "YUNIT", "ASC_FMT", "PT_ORDER",
    "DOMAIN", "WFMTYPE", "CENTERFREQUENCY", "SPAN", "REFLEVEL",
    "NR_FR", "RESAMPLE"))


def _split_wfmoutpre(reply):
    """Split a WFMOutpre? reply on ';' respecting double quotes
    (WFID is a quoted string that contains commas and spaces, and
    must not be split). Returns the non-empty items, quotes
    stripped from fully-quoted items."""
    items = next(csv.reader([reply], delimiter=";",
                            quotechar='"', skipinitialspace=True))
    return [it.strip() for it in items if it.strip()]


def _parse_keyed_wfmoutpre(items, reply):
    """Keyed form: each item is \"KEY value\" (manual Appendix D,
    pp.1840-1853; also the form ISF file headers use — see
    wfm_isf.py). With HEADer ON the first key carries the
    \":WFMOUTPRE:\" prefix, which is stripped here."""
    out = {}
    for item in items:
        key, _, val = item.partition(" ")
        key = key.strip().lstrip(":")
        if key.startswith("WFMOUTPRE:"):
            key = key[len("WFMOUTPRE:"):]
        out[key] = val.strip().strip('"')
    return out


def _parse_bare_wfmoutpre(tokens, reply):
    """Bare positional form: values only, no keys — what the real
    scope returns when HEADer is 0 (our flow writes HEADer 0 at
    step 0). Field order is the manual's Appendix D order
    (pp.1840-1853) plus the fields the live firmware adds:

        BYT_NR; BIT_NR; ENCDG; BN_FMT; [ASC_FMT]; BYT_OR; WFID;
        NR_PT; PT_FMT; [PT_ORDER]; XUNIT; XINCR; XZERO; PT_OFF;
        YUNIT; YMULT; YOFF; YZERO; [DOMAIN; WFMTYPE;
        CENTERFREQUENCY; SPAN; REFLEVEL; NR_FR; <display style>]

    ASC_FMT (INTEGER/FP, manual p.1749) and PT_ORDER (LINEAR/ROW,
    Appendix D) are optional and detected BY VALUE, never assumed:
    the manual's own examples disagree (p.1748 shows neither,
    Appendix D shows PT_ORDER but not ASC_FMT, the live MSO46B
    FW v2.28.19 shows both), so a fixed index map would be wrong
    for at least one of them.

    Abbreviated enum values (v30, MSO24 live 2026-12-23, FW
    v2.30.14-release.140, HEADer 0): the 2 Series returns the
    SAME 25-token order as the MSO46B but with VERBose-OFF
    minimum-length keywords (2 Series MSO Programmer Manual
    077177608: VERBose p.2-706 "OFF returns minimum-length
    keywords"; ENCdg syntax {ASCii|BINary} p.2-716, ASC_Fmt
    INTEGER/FP p.2-712, PT_ORder LINEAR/ROW p.2-719, Appendix D
    pp.D-1..D-2 field order BYT_NR..YZERO): BIN for BINARY,
    INT for INTEGER (ASC_FMT), LIN for LINEAR (PT_ORDER), VEC
    for VECTOR (trailing display style, ignored). The MSO2
    manual's Appendix D example omits ASC_FMT and the trailing
    DOMAIN..display-style fields, but the live firmware sends
    both, exactly as 4-5-6 firmware does — so INT/LIN are
    accepted as the ASC_FMT/PT_ORDER markers alongside the
    full-length INTEGER/LINEAR. Values are stored as returned
    (ENCDG "BIN" stays "BIN"; wfm_isf.py relies on that).

    MDO3 form (v33, MDO34 live 2026-12-23, HEADer 0): the
    3 Series MDO manual (077149806) Appendix D pp.D-1..D-3
    field order is BYT_NR; BIT_NR; ENCDG; BN_FMT; BYT_OR;
    WFID; NR_PT; PT_FMT; PT_ORDER; XUNIT; XINCR; XZERO;
    PT_OFF; YUNIT; YMULT; YOFF; YZERO -- NO ASC_FMT field
    (the parser's optional-ASC_FMT detection already covers
    its absence) and PT_ORDER "always LINear" (p.D-2;
    WFMOutpre:PT_ORder? p.2-857). VERBose OFF returns
    minimum-length keywords (p.2-826): ENCDG BINary -> "BIN"
    (example p.2-855), DOMain TIMe -> "TIM" (syntax p.2-854).
    The live MDO34 reply was
    '2;16;BIN;RI;LSB;"Ch1, DC coupling, 5.000V/div,
    40.00us/div, 1000000 points, Sample mode";1000000;Y;
    LINEA;"s";400.0000E-12;-200.0000E-6;0;"V";781.2500E-6;
    12.8000E+3;0.0E+0;TIM;ANALOG;0.0E+0;0.0E+0'
    i.e. PT_ORDER abbreviated "LINEA" (not the MSO2 "LIN")
    and a trailing DOMAIN/WFMTYPE pair (TIM/ANALOG) plus two
    numeric fields after YZERO, which the trailing-field
    handling below records/ignores as on the MSO families.
    "LINEA" is accepted ONLY in the PT_ORDER slot, on the
    evidence of that live reply + the manual's always-linear
    rule; any other unknown token there still fails loudly
    (guard below), never skipped/guessed.
    The trailing DOMAIN/WFMTYPE/
    CENTERFREQUENCY/SPAN/REFLEVEL/NR_FR/display-style fields are
    recorded when present and otherwise ignored — conversion needs
    only the 12 required fields. BYT_OR is validated (LSB/MSB)
    so a misaligned parse fails loudly instead of silently
    converting with the wrong byte order."""
    pos = [0]

    def take(what):
        if pos[0] >= len(tokens):
            raise KeyError(
                "WFMOutpre? bare reply is missing %s: %r" % (what, reply))
        value = tokens[pos[0]]
        pos[0] += 1
        return value

    out = {}
    out["BYT_NR"] = take("BYT_NR")
    out["BIT_NR"] = take("BIT_NR")
    out["ENCDG"] = take("ENCDG")
    out["BN_FMT"] = take("BN_FMT")
    if pos[0] < len(tokens) and tokens[pos[0]] in (
            "INTEGER", "INT", "FP"):
        out["ASC_FMT"] = take("ASC_FMT")
    out["BYT_OR"] = take("BYT_OR")
    if out["BYT_OR"] not in ("LSB", "MSB"):
        raise ValueError(
            "WFMOutpre? bare reply has unexpected BYT_OR %r "
            "(expected LSB/MSB — field order mismatch?): %r"
            % (out["BYT_OR"], reply))
    out["WFID"] = take("WFID")
    out["NR_PT"] = take("NR_PT")
    out["PT_FMT"] = take("PT_FMT")
    if pos[0] < len(tokens) and tokens[pos[0]] in (
            "LINEAR", "LIN", "LINEA", "ROW"):
        out["PT_ORDER"] = take("PT_ORDER")
    elif pos[0] + 1 < len(tokens):
        # PT_ORDER absent means XUNIT sits here and XINCR (a
        # number) follows it. Anything else is an unknown
        # PT_ORDER value shifting every later field — name it
        # (Verifier L4) instead of dying later on float(XUNIT).
        # Still loud, never guessed/skipped.
        def _is_number(token):
            try:
                float(token)
            except ValueError:
                return False
            return True
        if (_is_number(tokens[pos[0]])
                or not _is_number(tokens[pos[0] + 1])):
            raise ValueError(
                "WFMOutpre? bare reply has unexpected PT_ORDER "
                "%r (expected LINEAR/LIN/LINEA/ROW, or XUNIT "
                "followed "
                "by numeric XINCR — field order mismatch?): %r"
                % (tokens[pos[0]], reply))
    out["XUNIT"] = take("XUNIT")
    out["XINCR"] = take("XINCR")
    out["XZERO"] = take("XZERO")
    out["PT_OFF"] = take("PT_OFF")
    out["YUNIT"] = take("YUNIT")
    out["YMULT"] = take("YMULT")
    out["YOFF"] = take("YOFF")
    out["YZERO"] = take("YZERO")
    if pos[0] < len(tokens):
        out["DOMAIN"] = tokens[pos[0]]
        pos[0] += 1
    if pos[0] < len(tokens):
        out["WFMTYPE"] = tokens[pos[0]]
        pos[0] += 1
    return out


def parse_wfmoutpre(reply):
    """Parse a WFMOutpre? reply in either form the instrument can
    return:

    * keyed — \"BYT_NR 2; BIT_NR 16; ...\" (HEADer ON, or an ISF
      file header — same vocabulary, see wfm_isf.py);
    * bare positional — \"2;16;BINARY;RI;INTEGER;LSB;...\" (HEADer 0,
      the flow's step-0 setting; live MSO46B FW v2.28.19 returns 25
      tokens, run-report §23; live MSO24 FW v2.30.14 returns the
      same 25 tokens with abbreviated enums BIN/INT/LIN/VEC, v30).

    Returns a dict with the numeric fields needed for conversion:
    BYT_NR, BIT_NR, ENCDG, BN_FMT, BYT_OR, NR_PT, XINCR, XZERO, PT_OFF,
    YMULT, YOFF, YZERO (plus ASC_FMT/PT_ORDER/DOMAIN/WFMTYPE when
    present). Missing keys raise KeyError — never assume a default
    preamble.

    BUGFIX 2026-12-11 (S1 live failure, run-report §23): the old
    parser only understood the keyed form, so the HEADer-0 bare
    reply raised KeyError on BYT_NR at step 10. The offline
    FakeSession returned the keyed form, so no offline test caught
    it — the fake now returns the bare form (fake_session.py).
    """
    items = _split_wfmoutpre(reply)
    if not items:
        raise KeyError("WFMOutpre? reply is empty: %r" % (reply,))
    first_key = items[0].split(" ", 1)[0].strip().lstrip(":").upper()
    if first_key.startswith("WFMOUTPRE:"):
        first_key = first_key[len("WFMOUTPRE:"):]
    if first_key in _WFMOUTPRE_KEYS:
        out = _parse_keyed_wfmoutpre(items, reply)
    else:
        out = _parse_bare_wfmoutpre(items, reply)
    for k in _WFMOUTPRE_REQUIRED:
        if k not in out:
            raise KeyError("WFMOutpre? reply is missing %s: %r" % (k, reply))
    for k in _WFMOUTPRE_INT:
        out[k] = int(float(out[k]))
    for k in _WFMOUTPRE_FLOAT:
        out[k] = float(out[k])
    return out


def binary_to_volts(raw, preamble):
    """Convert one CURVe? binary payload to volts (manual pp.207-209):
    V = (raw - YOFf) x YMUlt + YZEro. Supports BYT_NR 1/2, BN_FMT RI
    (signed) / RP (unsigned), BYT_OR MSB/LSB. FP (float) is rejected —
    ACQuire:MODe SAMple returns integer codes, not floats.
    """
    n_bytes = preamble["BYT_NR"]
    if preamble["BN_FMT"] == "FP":
        raise ValueError("floating-point CURVe? data is not expected "
                         "for ACQuire:MODe SAMple")
    if n_bytes not in (1, 2):
        raise ValueError("unsupported BYT_NR %r" % n_bytes)
    if len(raw) % n_bytes:
        raise ValueError("binary payload length %d is not a multiple "
                         "of BYT_NR %d" % (len(raw), n_bytes))
    endian = ">" if preamble["BYT_OR"] == "MSB" else "<"
    fmt = {("RI", 1): "b", ("RP", 1): "B",
           ("RI", 2): "h", ("RP", 2): "H"}[(preamble["BN_FMT"], n_bytes)]
    codes = np.frombuffer(raw, dtype=np.dtype(endian + fmt)).astype(float)
    return (codes - preamble["YOFF"]) * preamble["YMULT"] + preamble["YZERO"]


def build_time_axis(preamble):
    """t[i] = XZERO + XINCR * (i - PT_OFF), i = 0..NR_PT-1."""
    n = preamble["NR_PT"]
    return (np.arange(n, dtype=float) - preamble["PT_OFF"]) \
        * preamble["XINCR"] + preamble["XZERO"]


# ------------------------------------------------------------------
# Step 9: decode event table (manual pp.621-625, 1167)
# ------------------------------------------------------------------
def cmd_save_event_table(bus="B1", filename="TEK000.CSV", model="MSO46B"):
    # MDO3: SAVe:EVENTtable:{BUS<x>|B<x>} (manual p.574).
    if _is_mdo3(model):
        return ['SAVe:EVENTtable:%s "%s"'
                % (bus.replace("B", "BUS", 1), filename)]
    return ['SAVe:EVENTtable:BUS "%s"' % filename]


def cmd_save_image_setup(model="MSO46B"):
    """Writes needed before SAVe:IMAGe. MDO3 does not take
    the format from the extension: SAVe:IMAGe:FILEFormat
    {PNG|BMP|TIFf} must be set (manual p.575). MSO: none."""
    if _is_mdo3(model):
        return ["SAVe:IMAGe:FILEFormat PNG"]
    return []


def cmd_read_file(filename):
    return 'FILESystem:READFile "%s"' % filename


# ------------------------------------------------------------------
# Step 10 WFM file route (manual pp.620-625, 1184-1186)
# ------------------------------------------------------------------
def cmd_filesystem_cwd(path):
    """FILESystem:CWD <QString> (manual p.621)."""
    return 'FILESystem:CWD "%s"' % path


def cmd_filesystem_cwd_query():
    return "FILESystem:CWD?"


def cmd_filesystem_dir_query():
    """FILESystem:DIR? (manual p.622) takes NO argument; it lists
    the folder named by FILESystem:CWD. Passing a filename was the
    G6-1 live error (EVMsg 108 / CME), so callers must set CWD
    first and send this query bare."""
    return "FILESystem:DIR?"


def cmd_filesystem_mkdir(path):
    """FILESystem:MKDir <directory_path> (manual p.623)."""
    return 'FILESystem:MKDir "%s"' % path


def cmd_save_waveform_gating(mode="NONe"):
    """SAVe:WAVEform:GATing (manual p.1186). NONe saves the full
    waveform; the flow writes it explicitly because the manual
    does not state a default and SCREEN would silently save only
    the displayed window."""
    return "SAVe:WAVEform:GATing %s" % mode


def cmd_save_waveform_all(filename):
    """SAVe:WAVEform ALL,<QString> (manual pp.1184-1185).

    ALL saves every displayed analog/math/reference waveform to an
    individual file; the source name is appended to the requested
    filename (manual example: QualTest -> QualTest_ch1.xxx,
    QualTest_ref1.xxx). Therefore ALL,"C:/Temp/Temp.WFM" creates
    Temp_ch1.WFM / Temp_ch2.WFM for CH1/CH2, NOT one Temp.WFM.
    The .WFM extension selects Tektronix Internal format.
    """
    return 'SAVe:WAVEform ALL,"%s"' % filename


# ------------------------------------------------------------------
# Step 12: image / setup save (manual pp.1171, 1183)
# ------------------------------------------------------------------
def cmd_save_image(filename):
    return 'SAVe:IMAGe "%s"' % filename


def cmd_save_setup(filename):
    return 'SAVe:SETUp "%s"' % filename


def cmd_delete_file(filename):
    """FILESystem:DELEte (manual p.621) — delete a file on the
    instrument. Used by the step-12 screenshot round-trip to remove
    the temporary image after it has been read back to the PC
    (5 Series HardCopy example pattern)."""
    return 'FILESystem:DELEte "%s"' % filename
