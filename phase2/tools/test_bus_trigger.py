#!/usr/bin/env python3
"""W0'-3 Bus trigger functional test (standalone, Windows PC + MSO46B).

Writes the I2C Bus trigger setup (Address/Data, 7-bit address 0x50,
data 0x17) exactly as phase2/instrument.py cmd_setup_i2c_decode() +
cmd_setup_i2c_trigger() do, then reports EVMsg? and TRIGger:A:TYPe?.

Usage (PowerShell, inside the phase2 folder):
    python -X utf8 test_bus_trigger.py
    python -X utf8 test_bus_trigger.py "USB::0x0699::0x0527::C000000::INSTR"

Verdict:
  EVMsg empty / 0,"No events"  -> bus trigger accepted (bus_trigger=true)
  EVMsg reports an error       -> trigger not available on this unit;
                                  fall back to EDGE/START + Python search
                                  (degraded path, not a Stage 2 failure)
"""

# v37.7 slimming: probes moved to phase2/tools/; keep imports working
import os as _os, sys as _sys
_TOOLS_DIR = _os.path.dirname(_os.path.abspath(__file__))
_PHASE2_DIR = _os.path.dirname(_TOOLS_DIR)
for _p in (_PHASE2_DIR, _os.path.join(_os.path.dirname(_PHASE2_DIR), "phase1")):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
import sys

RESOURCE = "TCPIP::192.0.2.10::INSTR"

DECODE_CMDS = [
    "BUS:B1:TYPe I2C",
    "BUS:B1:I2C:CLOCk:SOUrce CH1",
    "BUS:B1:I2C:DATa:SOUrce CH2",
    "BUS:B1:I2C:CLOCk:THReshold 2.5",
    "BUS:B1:I2C:DATa:THReshold 2.5",
    "BUS:B1:I2C:RWINADDR 0",
    "BUS:B1:DISplay:FORMat HEX",
    "DISplay:WAVEView1:BUS:B1:STATE ON",
]

TRIGGER_CMDS = [
    "TRIGger:A:TYPe BUS",
    "TRIGger:A:BUS:SOUrce B1",
    "TRIGger:A:BUS:B1:I2C:CONDition ADDRANDDATA",
    "TRIGger:A:BUS:B1:I2C:ADDRess:MODe ADDR7",
    'TRIGger:A:BUS:B1:I2C:ADDRess:VALue "50"',
    "TRIGger:A:BUS:B1:I2C:DATa:DIRection NOCARE",
    "TRIGger:A:BUS:B1:I2C:DATa:SIZe 1",
    'TRIGger:A:BUS:B1:I2C:DATa:VALue "17"',
    "TRIGger:A:MODe NORMal",
]


def main():
    import pyvisa

    resource = sys.argv[1] if len(sys.argv) > 1 else RESOURCE
    rm = pyvisa.ResourceManager()
    s = rm.open_resource(resource)
    s.timeout = 10000
    print("IDN:", s.query("*IDN?").strip())
    for c in DECODE_CMDS + TRIGGER_CMDS:
        s.write(c)
        print("wrote:", c)
    evmsg = s.query("EVMsg?").strip()
    trig = s.query("TRIGger:A:TYPe?").strip()
    esr = int(s.query("*ESR?").strip())
    print("EVMsg:", evmsg)
    print("TRIG:", trig)
    print("ESR:", esr)
    # Real-instrument finding (MSO46B FV 2.28.19, 2026-12-10): the empty
    # event queue answers 1,"No events to report - new events pending
    # *ESR?" -- the message text, not the code, is the empty marker.
    # ESR error bits are CME|EXE|DDE|QYE = 0x3C; bit 0 (OPC, operation
    # complete) is benign and must not count as an error.
    queue_empty = "No events to report" in evmsg
    esr_error = esr & 0x3C
    if queue_empty and not esr_error and trig == "BUS":
        print("RESULT: bus trigger accepted (bus_trigger=true, source DEMO-LICENCE)")
    else:
        print("RESULT: bus trigger NOT accepted - use degraded path")
        print("  queue_empty=%s esr_error_bits=%d trig=%s" % (queue_empty, esr_error, trig))


if __name__ == "__main__":
    main()
