#!/usr/bin/env python3
"""
Phase 2 event-table tooling (design §3.5; gap G6).

The 4-5-6 manual documents only the SAVE syntax (SAVe:EVENTtable:BUS,
p.1167) — it does NOT state the CSV column names, time format, or
address notation. The parser therefore NEVER hard-codes a header
row position or column names. It works in two stages (design §3.5
"schema discovery"):

  Stage 0 (this module, offline-testable):
    discover_schema(sample_csv) -> field mapping. Given one real
    exported event-table CSV, it locates the header row (the real
    export has 4 leading lines before it), identifies which column
    is time, address, data, and ACK/NACK by header-name matching
    against a synonym list, and records the mapping in the
    capability file. If a column cannot be identified it is
    reported, not guessed.

  Stage 2 (live):
    parse_event_table(csv_path, mapping) -> [event rows] using the
    recorded mapping; a file whose headers do not match the mapping
    raises — it never guesses a correspondence.

  Cross-check (usable offline today):
    cross_check(events, detail) compares the scope event table
    against the Python event classification (starts/stops/Sr and
    decoded_bits). Mismatches are reported as mismatches, never
    silently passed; measurement values always follow the waveform
    (Python) side.

Real scope export format (confirmed live 2026-12-11, MSO46B
FW 2.28.19, file event_table_TEK000.csv, 399 lines / 24,399 bytes):
  line 1: 'TekScope Version: 2.28.19'
  line 2: ISO timestamp, e.g. '2026-12-11T09:40:44+08:00'
  line 3: blank
  line 4: bus label, e.g. 'bus1(I2C)'
  line 5: header 'Start Time,Address(h),Data(h),Ack(h),
          Unknown/Unframed(h),Error,Stop Time'
  then one row per transaction, trailing blank line.
  Times are 'ms' strings (may be negative); Address(h) is
  'addr:direction' with the address in HEX ('50:Write', '79:Read',
  '153:Write' — values above 0x7F may be 10-bit addresses, kept
  raw, never assumed 7-bit); Data(h) is space-separated hex bytes;
  Ack(h) is space-separated ACK/NACK tokens (may be empty);
  Error is '; '-separated error text (may be empty).

Event row shape (after mapping):
  {"t_us": float, "t_stop_us": float|None,
   "address": int|None (hex value), "address_raw": str|None,
   "address_7bit": int|None (None above 0x7F),
   "direction": "Write"|"Read"|None,
   "data": [int,...], "ack": "ACK"|"NACK"|None,
   "ack_list": [...], "kind": "START"|"Sr"|"STOP"|"DATA"|
   "ERROR"|"unknown", "error": str|None,
   "unknown_unframed": str|None}
"""
import csv

# Header synonyms, in matching priority order. A column header is
# matched case-insensitively after stripping spaces/underscores.
TIME_HEADERS = ("starttime", "time", "timestamp", "t")
ADDRESS_HEADERS = ("address", "addr", "slaveaddress")
DATA_HEADERS = ("data", "databytes", "bytes")
ACK_HEADERS = ("ack", "acknowledge", "acknack")
KIND_HEADERS = ("type", "event", "eventtype", "condition")
ERROR_HEADERS = ("error",)
STOP_HEADERS = ("stoptime", "stop")
UNKNOWN_HEADERS = ("unknown", "unknown/unframed", "unframed")


def _norm(header):
    """Normalise a column header for synonym matching: lower-case,
    strip spaces/underscores, and drop a parenthesised unit suffix
    (e.g. "Time (us)" -> "time" — the helper's own export header,
    and the real scope export, carry units this way; without this
    the time column was reported unresolved and every parsed
    event had t_us=None)."""
    import re
    h = header.strip().lower()
    h = re.sub(r"\([^)]*\)", "", h)
    return h.replace(" ", "").replace("_", "")


def _find(headers, synonyms):
    normed = [_norm(h) for h in headers]
    for syn in synonyms:
        if syn in normed:
            return headers[normed.index(syn)]
    return None


def _text_lines(source):
    """Read a file path (str) or an already-open text stream (the
    live path passes a StringIO of the fetched text) as a list of
    text lines."""
    if isinstance(source, str):
        with open(source, newline="", encoding="utf-8") as f:
            return f.readlines()
    return source.readlines()


def _find_header_row(rows):
    """Return (index, headers) of the first row that looks like a
    column header (a time-like cell AND an address-like cell after
    normalisation), or raise ValueError. The real scope export has
    4 leading lines (version, timestamp, blank, bus label) before
    the header row; the offline helper has the header at row 0.
    Never assume the header is row 0."""
    for i, row in enumerate(rows):
        normed = [_norm(c) for c in row if c.strip()]
        if (("starttime" in normed or "time" in normed)
                and ("address" in normed or "addr" in normed)):
            return i, row
    raise ValueError("no event-table header row found "
                     "(looked for a time + address header)")


def discover_schema(sample_csv):
    """Read the header of a real exported event-table CSV and return
    a field mapping {role: column_name}. Roles that cannot be found
    are listed in 'unresolved' — the caller must resolve them by
    inspecting the file, not by guessing.

    The header row is located by scanning (the real export has
    leading version/timestamp/bus lines); its index is returned as
    'header_row'. 'kind' maps to a Type/Event column when one
    exists (offline helper format); for the real scope export it
    is derived from the Error/Ack columns instead
    ('kind_derived': True) and is never listed unresolved."""
    rows = list(csv.reader(_text_lines(sample_csv)))
    header_idx, headers = _find_header_row(rows)
    mapping = {}
    unresolved = []
    for role, syns in (("time", TIME_HEADERS),
                       ("address", ADDRESS_HEADERS),
                       ("data", DATA_HEADERS),
                       ("ack", ACK_HEADERS)):
        col = _find(headers, syns)
        if col is None:
            unresolved.append(role)
        else:
            mapping[role] = col
    kind_col = _find(headers, KIND_HEADERS)
    kind_derived = False
    if kind_col is not None:
        mapping["kind"] = kind_col
    elif _find(headers, ERROR_HEADERS) is not None:
        kind_derived = True
    else:
        unresolved.append("kind")
    # Optional columns (mapped when present, never unresolved).
    for role, syns in (("error", ERROR_HEADERS),
                       ("stop_time", STOP_HEADERS),
                       ("unknown", UNKNOWN_HEADERS)):
        col = _find(headers, syns)
        if col is not None:
            mapping[role] = col
    return {"headers": headers, "mapping": mapping,
            "unresolved": unresolved, "header_row": header_idx,
            "kind_derived": kind_derived}


def discover_schema_text(csv_text):
    """Same as discover_schema(), but from the fetched text (live
    path) instead of a file path."""
    import io
    return discover_schema(io.StringIO(csv_text))


def parse_event_table_text(csv_text, mapping):
    """Same as parse_event_table(), but from the fetched text."""
    import io
    return parse_event_table(io.StringIO(csv_text), mapping)


def build_scope_style_csv(detail):
    """OFFLINE TEST-DOUBLE HELPER ONLY. Re-serializes the Python
    classification (starts/stops/Sr + decoded bytes) in the scope's
    event-table export format (Time, Address, Data, ACK columns), so
    the Stage 2 fetch -> discover -> parse -> cross-check pipeline
    can be exercised end to end on the VM.

    This is NOT an independent decode: the text is derived from the
    same Python classification the cross-check compares against, so
    a passing cross-check here proves the format/parse pipeline,
    not decode correctness. The independent check (scope's own
    decode vs Python) remains a real-instrument step (G6-2; the
    Tek001 00h bytes are the open case for it).
    """
    import io
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from packetizer import build_packets  # Stage 2 packetizer, read-only
    packets = build_packets(detail)["packets"]
    rows = []  # (t_us, kind, address, data, ack) — sorted by time
    srs = set(detail.get("sr_us", []))
    for t_s in detail.get("starts_us", []):
        rows.append((t_s, "Sr" if t_s in srs else "START", "", "", ""))
    for t_p in detail.get("stops_us", []):
        rows.append((t_p, "STOP", "", "", ""))
    for pkt in packets:
        # Segment address bytes (10-bit: header + low byte carry
        # the full 10-bit address on the header row).
        addr_of = {}
        for seg in pkt["segments"]:
            for j, idx in enumerate(
                    seg.get("address_byte_indexes") or []):
                if j == 0 and seg.get("address") is not None:
                    addr_of[idx] = seg["address"]
        for rec in pkt["bytes"]:
            addr = ("0x%02X" % addr_of[rec["index"]]
                    if rec["index"] in addr_of else "")
            rows.append((rec["t_first_clock_us"], "DATA", addr,
                         "%02X" % rec["value"], rec["ack"]))
    rows.sort(key=lambda r: r[0])
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Time (us)", "Type", "Address", "Data", "ACK"])
    for t_us, kind, addr, data, ack in rows:
        w.writerow(["%.3f" % t_us, kind, addr, data, ack])
    return out.getvalue()


def parse_event_table(csv_path, mapping):
    """Parse an event-table CSV with a recorded mapping. Returns a
    list of event rows. Raises ValueError if a mapped column is
    missing from the file (never guess a correspondence) or if no
    header row can be found. Leading lines before the header row
    and the trailing blank line are skipped."""
    lines = _text_lines(csv_path)
    rows = list(csv.reader(lines))
    header_idx, headers = _find_header_row(rows)
    for role, col in mapping.items():
        if col not in headers:
            raise ValueError(
                "event table %s is missing mapped column %r for "
                "role %r (headers: %r); update the field mapping, "
                "do not guess" % (csv_path, col, role, headers))
    reader = csv.DictReader(lines[header_idx + 1:], fieldnames=headers)
    out = []
    for rec in reader:
        if rec is None:
            continue
        if all(v in (None, "") for v in rec.values()):
            continue  # trailing blank line
        out.append(_row_from_record(rec, mapping))
    return out


def _parse_time_ms(raw):
    """Time cell -> microseconds (float) or None. Accepts 'ms'
    strings from the scope export ('-99.77613ms', may be negative),
    'us'/'µs' strings (the scope switches to µs for sub-ms times),
    and plain numbers (already microseconds, the helper format).

    The live file has 5 rows whose µ arrived as U+FFFD ('�s'):
    the scope sends µ as a Latin-1 byte (0xB5) and the live fetch
    decoded UTF-8 with errors='replace'. A replacement char
    before 's' is therefore read as the micro sign — the values
    (-587..+1014) only make sense as microseconds in this 200 ms
    capture. fetch_event_table now decodes Latin-1 on UTF-8
    failure so future exports keep the µ."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    s = (s.replace("\ufffd", "u").replace("µ", "u")
          .replace("μ", "u"))
    try:
        if s.lower().endswith("ms"):
            return float(s[:-2]) * 1000.0
        if s.lower().endswith("us"):
            return float(s[:-2])
        if s.lower().endswith("ns"):
            return float(s[:-2]) / 1000.0
        if s.lower().endswith("s"):
            return float(s[:-1]) * 1e6
        return float(s)
    except ValueError:
        return None


def _parse_address(raw):
    """Address cell -> (address_int, address_raw, direction).
    Real scope export: '50:Write' / '79:Read' / '153:Write' — the
    value is HEX (the header says Address(h); '3B'/'0D' in the
    live file are only valid as hex). The raw value is kept
    verbatim; no 7-bit assumption is made (0x102/0x103/0x152/
    0x153 in the live file are above the 7-bit range and may be
    10-bit addresses). Helper format: '0x50' or '' (no direction).
    Returns (None, None, None) for an empty cell."""
    if raw is None:
        return None, None, None
    s = str(raw).strip()
    if not s:
        return None, None, None
    if ":" in s:
        addr_s, _, direction = s.partition(":")
        direction = direction.strip() or None
    else:
        addr_s, direction = s, None
    addr_s = addr_s.strip()
    try:
        address = int(addr_s, 16)
    except ValueError:
        return None, addr_s, direction
    return address, addr_s, direction


def _parse_ack_list(raw):
    """Ack cell ('NACK NACK', '' ...) -> ['NACK', 'NACK'] / []."""
    if raw is None:
        return []
    out = []
    for tok in str(raw).replace(",", " ").split():
        t = tok.strip().upper()
        if t in ("ACK", "A"):
            out.append("ACK")
        elif t in ("NACK", "NAK", "N"):
            out.append("NACK")
    return out


def _derive_kind(error, unknown, address, data):
    """Kind for real-export rows (no Type column): the Error/Ack
    content decides; anything unclassifiable is 'unknown'."""
    if unknown:
        return "unknown"
    if error:
        return "ERROR"
    if address is not None or data:
        return "DATA"
    return "unknown"


def _row_from_record(rec, mapping):
    def get(role):
        col = mapping.get(role)
        return rec.get(col) if col else None

    t_us = _parse_time_ms(get("time"))
    t_stop_us = _parse_time_ms(get("stop_time"))
    address, address_raw, direction = _parse_address(get("address"))
    data_raw = get("data")
    data = []
    if data_raw:
        for tok in str(data_raw).replace(",", " ").split():
            try:
                data.append(int(tok, 16))
            except ValueError:
                pass
    ack_list = _parse_ack_list(get("ack"))
    if "NACK" in ack_list:
        ack = "NACK"
    elif "ACK" in ack_list:
        ack = "ACK"
    else:
        ack = None
    error_raw = get("error")
    error = str(error_raw).strip() if error_raw else None
    unknown_raw = get("unknown")
    unknown = str(unknown_raw).strip() if unknown_raw else None
    kind_val = get("kind")
    if kind_val:
        kind = str(kind_val).strip()
    else:
        kind = _derive_kind(error, unknown, address, data)
    return {"t_us": t_us, "t_stop_us": t_stop_us,
            "address": address, "address_raw": address_raw,
            "address_7bit": (address if address is not None
                             and address < 128 else None),
            "direction": direction, "data": data,
            "ack": ack, "ack_list": ack_list, "kind": kind,
            "error": error, "unknown_unframed": unknown}


def decode_text(raw):
    """Decode fetched bytes to text. UTF-8 first; if that fails,
    Latin-1 (which never fails and preserves the scope's µ byte
    0xB5 as U+00B5 — plain errors='replace' turned it into U+FFFD
    and broke 5 time cells in the 2026-12-11 live file)."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def fetch_event_table(session, filename="TEK000.CSV",
                      model="MSO46B"):
    """Live fetch (Stage 2): ask the scope to save the bus event
    table, then read it back. Returns the raw CSV text (str).

    Command: SAVe:EVENTtable:BUS "<filename>" (4-5-6 manual
    p.1167; MDO3 SAVe:EVENTtable:BUS1, manual p.574),
    then FILESystem:READFile "<filename>" (binary). The caller parses
    with parse_event_table() using the capability mapping — never
    guesses columns. Any failure is raised to the caller, which
    records "event table unavailable" and continues without the
    scope-decode cross-check (design §3.5, degraded path).
    """
    from instrument import cmd_save_event_table
    for cmd in cmd_save_event_table(filename=filename,
                                    model=model):
        session.write(cmd)
    raw = session.query_binary('FILESystem:READFile "%s"' % filename)
    if isinstance(raw, bytes):
        # FILESystem:READFile may return the file as an IEEE 488.2
        # binary block ("#<n><len><payload>"); the FakeSession returns
        # plain UTF-8 text. Strip the block header when present, so
        # the CSV parser never sees "#5..." as its first line.
        # Confirmed live 2026-12-11 (G6-1): the real instrument
        # returns plain text (24,379 bytes for TEK000.CSV).
        if raw[:1] == b"#":
            try:
                from live_session import parse_ieee488_block
                raw, _ = parse_ieee488_block(raw)
            except Exception:
                pass
        return decode_text(raw)
    return raw


def cross_check(events, detail):
    """Compare scope event-table rows against Python classification.

    Checks: (1) transaction boundary counts (START/STOP/Sr);
    (2) decoded byte sequence. Returns a report dict; mismatches are
    listed explicitly. Measurement values are NOT changed here.

    Two row shapes are handled:
    * Helper format (offline test double): rows carry an explicit
      Type column (START/Sr/STOP/DATA) and Data already includes
      the address byte — boundaries are counted from Type and no
      address byte is reconstructed.
    * Real scope export: one row per transaction (kind DATA/ERROR,
      with a direction). Boundaries are counted per row (one
      start + one stop); Sr cannot be determined from this export
      ('sr_unknown': True, excluded from boundaries_match). The
      wire address byte ((addr << 1) | R/W) is reconstructed for
      7-bit addresses only — Data(h) does not contain it; above
      0x7F the row is a 10-bit address (Maintainer 2026-12-14) and
      the wire header + low byte are reconstructed — UNLESS the
      header was NACKed, in which case it is a 7-bit reserved-
      range frame the scope rendered as a 10-bit header (G6-2:
      102/103/152/153 -> 0x79) and only the header byte is
      reconstructed ('mapped_reserved_address_bytes').
    """
    import os
    import sys
    sys.path.insert(0, os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "phase1"))
    import i2c_phase1 as p1  # Phase 1 decode, read-only reuse
    py_bytes = [b for b, _ in p1.decode_bytes(detail)]
    scope_bytes = []
    scope_starts = scope_stops = scope_sr = 0
    sr_unknown = False
    skipped_10bit = 0
    parsed_10bit = 0
    mapped_reserved = 0
    unknown_rows = 0
    for ev in events:
        addr = ev.get("address")
        direction = ev.get("direction")
        if addr is not None and direction is not None and addr < 128:
            rw = 1 if direction == "Read" else 0
            scope_bytes.append((addr << 1) | rw)
        elif addr is not None and addr >= 128:
            # 10-bit row. Discriminator (G6-2): a true 10-bit
            # header is ACKed; a NACKed header is a 7-bit
            # reserved-range frame (0x78|XX) rendered as 10-bit.
            rw = 1 if direction == "Read" else 0
            header_w = 0xF0 | ((addr >> 8) << 1)
            ack_list = ev.get("ack_list") or []
            if ack_list and ack_list[0] == "ACK":
                scope_bytes.append(header_w)
                scope_bytes.append(addr & 0xFF)
                if rw:
                    scope_bytes.append(header_w | 1)
                parsed_10bit += 1
            else:
                scope_bytes.append(header_w | rw)
                mapped_reserved += 1
        scope_bytes.extend(ev["data"])
        kind = (ev.get("kind") or "").strip()
        if direction is not None and kind in ("DATA", "ERROR"):
            # Real export: one row = one transaction.
            scope_starts += 1
            scope_stops += 1
            sr_unknown = True
        elif kind == "START":
            scope_starts += 1
        elif kind == "Sr":
            scope_sr += 1
            scope_starts += 1
        elif kind == "STOP":
            scope_stops += 1
        elif kind == "unknown":
            unknown_rows += 1
    boundaries_match = (
        scope_starts == len(detail.get("starts_us", []))
        and scope_stops == len(detail.get("stops_us", []))
        and (sr_unknown or scope_sr == len(detail.get("sr_us", []))))
    report = {
        "python_starts": len(detail.get("starts_us", [])),
        "python_stops": len(detail.get("stops_us", [])),
        "python_sr": len(detail.get("sr_us", [])),
        "python_bytes": len(py_bytes),
        "scope_starts": scope_starts,
        "scope_stops": scope_stops,
        "scope_sr": None if sr_unknown else scope_sr,
        "sr_unknown": sr_unknown,
        "scope_bytes": len(scope_bytes),
        "skipped_10bit_address_bytes": skipped_10bit,
        "parsed_10bit_addresses": parsed_10bit,
        "mapped_reserved_address_bytes": mapped_reserved,
        "unknown_rows": unknown_rows,
        "bytes_match": py_bytes == scope_bytes,
        "boundaries_match": boundaries_match,
        "mismatches": [],
    }
    if py_bytes != scope_bytes:
        report["mismatches"].append(
            "byte sequence differs: python %d bytes vs scope %d bytes; "
            "first difference at index %s"
            % (len(py_bytes), len(scope_bytes),
               _first_diff(py_bytes, scope_bytes)))
    if not boundaries_match:
        report["mismatches"].append(
            "boundary counts differ: python START/Sr/STOP %d/%d/%d vs "
            "scope %d/%s/%d"
            % (report["python_starts"], report["python_sr"],
               report["python_stops"], scope_starts,
               "?" if sr_unknown else scope_sr,
               scope_stops))
    if mapped_reserved:
        report["mismatches"].append(
            "%d rows rendered as 10-bit with a NACKed header were "
            "mapped back to 7-bit reserved-range frames (G6-2)"
            % mapped_reserved)
    if sr_unknown:
        report["mismatches"].append(
            "Sr cannot be determined from this export (one row per "
            "transaction, no Sr marker); boundaries compared on "
            "START/STOP counts only")
    if unknown_rows:
        report["mismatches"].append(
            "%d rows could not be classified (kind 'unknown')"
            % unknown_rows)
    return report


def _first_diff(a, b):
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return i
    return min(len(a), len(b))
