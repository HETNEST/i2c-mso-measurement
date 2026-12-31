#!/usr/bin/env python3
"""G6 event-table export + schema discovery (standalone, Windows PC + MSO46B).

Runs dry-run checklist steps G6-1 / G6-2 on the real instrument:
  1. Set up B1 I2C decode (same commands as test_bus_trigger.py).
  2. SAVe:EVENTtable:BUS "TEK000.CSV" on the scope, then
     FILESystem:READFile to fetch it back to the PC.
  3. Save the fetched text as event_table_TEK000.csv next to this script.
  4. Run event_table.discover_schema_text() on it and print the header
     -> role mapping (time / address / data / ack / kind), any
     unresolved roles, row count and the first rows.

Usage (PowerShell, inside the phase2 folder):
    python -X utf8 test_event_table.py
    python -X utf8 test_event_table.py "USB::0x0699::0x0527::C000000::INSTR"

Notes:
  * Uses LiveSession.query_binary, which (fixed 2026-12-10) writes the
    query before reading. Before that fix the READFile query was never
    sent and the fetch timed out.
  * FILESystem:READFile may return an IEEE 488.2 binary block
    ("#<n><len><payload>") or plain text; both forms are handled.
    Confirmed live 2026-12-11: the real instrument returns plain
    text (24,379 bytes for TEK000.CSV).
  * The old FILESystem:DIR? "TEK000.CSV" existence check was
    removed 2026-12-11: DIR? takes a directory path, so a filename
    caused EVMsg 108 (CME) and a VISA timeout. READFile itself is
    the existence check.
  * The real export format (confirmed 2026-12-11, 393 data rows):
    4 leading lines (version / ISO timestamp / blank / bus label),
    header 'Start Time,Address(h),Data(h),Ack(h),Unknown/Unframed
    (h),Error,Stop Time', then one row per transaction. Times are
    'ms' strings (µs for sub-ms times); Address(h) is
    'addr:direction' in HEX. See event_table.py for the parser.
  * If the save/export fails, the degraded path applies (measurement
    continues, scope-decode cross-check marked unavailable) — not a
    Stage 2 failure. Paste the full output back for the record.
"""

# v37.7 slimming: probes moved to phase2/tools/; keep imports working
import os as _os, sys as _sys
_TOOLS_DIR = _os.path.dirname(_os.path.abspath(__file__))
_PHASE2_DIR = _os.path.dirname(_TOOLS_DIR)
for _p in (_PHASE2_DIR, _os.path.join(_os.path.dirname(_PHASE2_DIR), "phase1")):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
import os
import sys

RESOURCE = "TCPIP::192.0.2.10::INSTR"
FILENAME = "TEK000.CSV"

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


def _strip_ieee_block(raw):
    """Strip an IEEE 488.2 definite-length block header if present."""
    if raw[:1] != b"#":
        return raw, False
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from live_session import parse_ieee488_block
        payload, _ = parse_ieee488_block(raw)
        return payload, True
    except Exception:
        return raw, False


def main():
    import pyvisa

    resource = sys.argv[1] if len(sys.argv) > 1 else RESOURCE
    rm = pyvisa.ResourceManager()
    s = rm.open_resource(resource)
    s.timeout = 10000
    print("IDN:", s.query("*IDN?").strip())
    for c in DECODE_CMDS:
        s.write(c)
        print("wrote:", c)
    s.write('SAVe:EVENTtable:BUS "%s"' % FILENAME)
    print("wrote:", 'SAVe:EVENTtable:BUS "%s"' % FILENAME)
    print("OPC:", s.query("*OPC?").strip())
    # NOTE (2026-12-11 live): the old existence check sent
    # FILESystem:DIR? "TEK000.CSV" — DIR? takes a DIRECTORY path,
    # so a filename caused EVMsg 108 "Parameter not allowed; Too
    # many parameters" (CME, ESR bit 0x20) and a VISA timeout on
    # the query. The check is removed: FILESystem:READFile below
    # IS the verification (it fails if the file does not exist).
    # Binary fetch: write the query, then read the raw reply.
    s.timeout = 30000
    s.write('FILESystem:READFile "%s"' % FILENAME)
    raw = s.read_raw()
    s.timeout = 10000
    print("fetched %d raw bytes" % len(raw))
    payload, was_block = _strip_ieee_block(raw)
    print("framing: %s" % ("IEEE 488.2 block" if was_block else "plain text"))
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import event_table
    text = event_table.decode_text(payload)
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "event_table_TEK000.csv")
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    print("saved:", out_path)

    schema = event_table.discover_schema_text(text)
    print("headers:", schema["headers"])
    print("mapping:", schema["mapping"])
    print("unresolved:", schema["unresolved"])
    rows = []
    if not schema["unresolved"]:
        rows = event_table.parse_event_table_text(text, schema["mapping"])
    print("rows:", len(rows))
    for r in rows[:5]:
        print("  ", r)
    evmsg = s.query("EVMsg?").strip()
    esr = int(s.query("*ESR?").strip())
    print("EVMsg:", evmsg)
    print("ESR:", esr)
    queue_empty = "No events to report" in evmsg
    esr_error = esr & 0x3C
    if queue_empty and not esr_error and rows:
        print("RESULT: event table exported and parsed (G6-1/G6-2 pass)")
    elif queue_empty and not esr_error and schema["unresolved"]:
        print("RESULT: exported, but columns unresolved %s - needs manual mapping (G6-2 open)" % (schema["unresolved"],))
    else:
        print("RESULT: event table export NOT clean - use degraded path")
        print("  queue_empty=%s esr_error_bits=%d rows=%d" % (queue_empty, esr_error, len(rows)))


if __name__ == "__main__":
    main()
