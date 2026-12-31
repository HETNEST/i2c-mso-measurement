#!/usr/bin/env python3
"""
Phase 2 decode table — Stage 3 (design §4.4; FR-11~FR-15; D-5).

Builds the transaction list the GUI shows (v33, Maintainer
2026-12-23, scope Bus Decode Results style: ONE row per
transaction -- START/Sr to STOP/Sr -- so a Write+Sr+Read is
two rows, Index from 1), with full-text search (D-5,
TC-SRCH-01~04) and filters. Search and filters are pure views
over the packetizer output: they never change a packet, a
measurement, or a judgment. The packetizer/traceability
packet_id is unchanged (worst溯源 still points at the packet);
each row additionally carries its 1-based Index and
segment_index within that packet.

Row shape:
  packet_id, index (1-based transaction number),
  segment_index, t_start_us (segment START/Sr), t_stop_us
  (next Sr or packet STOP), address_7bit, address,
  address_bits, address_hex, address_byte (the segment's
  address byte incl. R/W bit, hex — e.g. "A0" for 7-bit 0x50
  WRITE, "A1" for its Read segment),
  rw (segment direction), data_hex (segment byte values,
  address byte first), ack_flags (per-byte "ACK"/"NACK"),
  error (framing/truncation text, "" when none), n_bytes,
  complete, segments (packet boundary/type summary),
  scope_cross_check, fail_items (items whose worst instance
  points into this segment and failed), worst_items.

Search (D-5): token-based AND over one query string. Tokens:
  * hex byte, e.g. "3E", "0x3E", "3Eh" — matches the address byte
    or any data byte (case-insensitive).
  * decimal address, e.g. "121" (= 0x79) — matches address_7bit.
  * "ACK" / "NACK" — matches packets containing a byte with that
    acknowledgement (whole-word match; "ACK" must NOT match "NACK").
  * "FAIL" — packets holding a failing worst instance.
  * "READ" / "WRITE" — direction.
  * "PKT 3" / "pkt3" — packet id.
  * "T>100" / "T<200" — packet start time in us.
  * anything else — substring of the row's searchable text.
  An empty query returns all rows. A query matching nothing returns
  an empty list (never the full table — TC-SRCH-03).
Filters (FR-13) and columns are registry-declared (stage 1.3):
callers hand this platform engine the protocol registry's decode
declaration (columns with CSV read-back types, filters with
column+match semantics); the engine reads no registry itself and
knows no protocol. Search token semantics above remain
protocol-pack code for now (the declaration says so), pending the
pack split. Search and filters combine as an intersection
(TC-SRCH-04); clearing the search restores the filtered set.
"""
import csv
import re

from packetizer import packet_data_summary, packet_ack_summary  # noqa: F401  (kept: summary vocabulary shared with packetizer)


def _segment_byte_range(packet, seg_index):
    """[start, end) byte indexes of one segment of a packet.
    Segment byte_index_start comes from the packetizer; a
    segment with no bytes (Sr then STOP) is an empty range at
    the packet end."""
    segs = packet.get("segments") or []
    starts = [s.get("byte_index_start") for s in segs]
    start = starts[seg_index]
    if start is None:
        start = len(packet["bytes"])
    end = len(packet["bytes"])
    for nxt in starts[seg_index + 1:]:
        if nxt is not None:
            end = nxt
            break
    return start, max(start, end)


def _segment_error(packet, seg_index, n_segments):
    """Error-column text for one transaction row (v33):
    framing error (leftover bits not forming a byte) and a
    truncated packet (no STOP) on its last segment. Packet
    notes other than those stay in the packet record, not
    invented into an Error label. "" when none (GUI/HTML
    show "--")."""
    parts = []
    if seg_index == n_segments - 1:
        if packet.get("undecodable_bits"):
            parts.append("Framing Error")
        if not packet.get("complete", True):
            parts.append("No STOP")
    return "; ".join(parts)


def _worst_segment(packet, tr):
    """Segment index a worst instance belongs to: by
    worst_byte_index when traceability recorded one, else by
    anchor_time_us inside the segment interval, else the
    first segment (packet-level attribution preserved, never
    dropped)."""
    segs = packet.get("segments") or [{}]
    byte_index = tr.get("worst_byte_index")
    if byte_index is not None:
        for i in range(len(segs)):
            lo, hi = _segment_byte_range(packet, i)
            if lo <= byte_index < hi:
                return i
    anchor = tr.get("anchor_time_us")
    if anchor is not None:
        for i, seg in enumerate(segs):
            t0 = seg.get("t_start_us", packet["t_start_us"])
            t1 = (segs[i + 1].get("t_start_us")
                  if i + 1 < len(segs)
                  else packet.get("t_stop_us"))
            if anchor >= t0 and (t1 is None or anchor < t1):
                return i
    return 0


def build_decode_table(packets, traceability, results, declaration,
                       protocol="i2c"):
    """Build decode-table rows from packets + traceability.

    One row per transaction segment (v33): a packet split by
    Sr yields one row per segment, Index 1-based across the
    capture. Row keys and their order are the declared
    columns (stage 1.3); a declared column with no computed
    value is a hard error, and a computed value the
    declaration does not name is not carried into the row."""
    rows = []
    index = 0
    for p in packets:
        # v37.4: SMBus semantic presentation (Tektronix SMBus
        # decode columns) is attached per segment; the generic
        # row fields, search judgement and measurement pools
        # are unchanged. I2C rows carry no "smbus" key.
        semantics = None
        if protocol == "smbus":
            import smbus_decode
            _segs = p.get("segments") or [{}]
            _inputs = []
            for _si in range(len(_segs)):
                _lo, _hi = _segment_byte_range(p, _si)
                _bytes = p["bytes"][_lo:_hi]
                _inputs.append((
                    [b["value"] for b in _bytes],
                    [b["ack"] == "ACK" for b in _bytes]))
            semantics = smbus_decode.classify_packet(_inputs)
        segs = p.get("segments") or [{
            "t_start_us": p["t_start_us"],
            "direction": p.get("rw"),
            "byte_index_start": 0,
            "address": p.get("address"),
            "address_bits": p.get("address_bits"),
            "address_byte_indexes":
                [0] if p.get("bytes") else []}]
        # Worst/fail attribution per segment (packet_id in
        # traceability is unchanged; the row is the segment
        # the worst instance actually sits in).
        seg_fail = [[] for _ in segs]
        seg_worst = [[] for _ in segs]
        for item, tr in traceability.items():
            if tr.get("worst_packet_id") != p["packet_id"]:
                continue
            si = _worst_segment(p, tr)
            seg_worst[si].append(item)
            if results.get(item, {}).get("pass") is False:
                seg_fail[si].append(item)
        for si, seg in enumerate(segs):
            index += 1
            lo, hi = _segment_byte_range(p, si)
            seg_bytes = p["bytes"][lo:hi]
            addr = seg.get("address")
            addr_bits = seg.get("address_bits")
            addr_7bit = addr if addr_bits == 7 else None
            addr_byte = (seg_bytes[0]["value"]
                         if seg_bytes else None)
            t_stop = (segs[si + 1].get("t_start_us")
                      if si + 1 < len(segs)
                      else p.get("t_stop_us"))
            computed = {
                "packet_id": p["packet_id"],
                "index": index,
                "segment_index": si,
                "t_start_us": seg.get("t_start_us",
                                      p["t_start_us"]),
                "t_stop_us": t_stop,
                "address_7bit": addr_7bit,
                "address": addr,
                "address_bits": addr_bits,
                "address_hex": (("%02X" % addr_7bit)
                                if addr_7bit is not None
                                else None),
                "address_byte": (("%02X" % addr_byte)
                                 if addr_byte is not None
                                 else None),
                "rw": seg.get("direction") or p.get("rw"),
                "data_hex": " ".join(
                    "%02X" % b["value"] for b in seg_bytes),
                "ack_flags": " ".join(
                    b["ack"] for b in seg_bytes),
                "error": _segment_error(p, si, len(segs)),
                "n_bytes": len(seg_bytes),
                "complete": p["complete"],
                "segments": _segments_summary(p),
                "scope_cross_check": p["scope_cross_check"],
                "fail_items": sorted(seg_fail[si]),
                "worst_items": sorted(seg_worst[si]),
            }
            row = {}
            for col in declaration["columns"]:
                col_id = col["id"]
                if col_id == "search_text":
                    continue  # derived below, inserted in place
                if col_id not in computed:
                    raise KeyError(
                        "declared decode column %r has no "
                        "computed value" % col_id)
                row[col_id] = computed[col_id]
            if any(c["id"] == "search_text"
                   for c in declaration["columns"]):
                search_text = _search_text(row)
                row = {c["id"]: (search_text
                                 if c["id"] == "search_text"
                                 else row[c["id"]])
                       for c in declaration["columns"]}
            if semantics is not None and si < len(semantics):
                sem = semantics[si]
                row["smbus"] = sem
                if sem.get("error"):
                    row["error"] = "; ".join(
                        x for x in (row.get("error"),
                                    sem["error"]) if x)
                if "search_text" in row:
                    extra = " ".join(
                        str(sem.get(k) or "") for k in (
                            "protocol_type", "address", "rdwr",
                            "command", "byte_count", "data",
                            "pec", "error"))
                    row["search_text"] = (
                        row["search_text"] + " "
                        + extra.lower()).strip()
            rows.append(row)
    return rows


def _segments_summary(packet):
    """Boundary/type summary, e.g. \"START;Sr@12.190us:READ\".
    Sr opens a segment, not a new packet (PM §2.2)."""
    parts = ["START"]
    for seg in packet.get("segments", []):
        parts.append("Sr@%.3fus:%s"
                     % (seg["t_start_us"], seg["direction"] or "?"))
    return ";".join(parts)


def _presentation_tokens(row):
    """Search tokens for the scope-style presented address
    (v36, Maintainer 2026-12-23): a 11110XX0 header + second
    byte present as the composed 10-bit address, so "152"
    and "152:Write" hit the row the table shows as
    152:Write; the header forms "79" / "F2" keep hitting
    via address_hex/address_byte/data_hex. A 11110XX1 Read
    header presents as "79:Read". Derived from data_hex
    only -- backend row fields are unchanged, and CSV
    read-back rebuilds the same tokens."""
    tokens = (row.get("data_hex") or "").split()
    values = []
    for tok in tokens:
        try:
            values.append(int(tok, 16))
        except ValueError:
            return []
    if not values or (values[0] & 0xF8) != 0xF0:
        return []
    header = values[0]
    if header & 1:
        label = "%02X:Read" % (header >> 1)
        return [label, "%02X" % (header >> 1)]
    if len(values) >= 2:
        addr10 = (((header >> 1) & 0x3) << 8) | values[1]
        return ["%03X:Write" % addr10, "%03X" % addr10,
                "%02X" % (header >> 1)]
    return ["%02X:Write" % (header >> 1),
            "%02X" % (header >> 1)]


def _search_text(row):
    parts = ["pkt %d" % row["packet_id"]]
    if row.get("index") is not None:
        parts.append("index %d" % row["index"])
    if row["address_hex"] is not None:
        parts.append(row["address_hex"])
        parts.append(row["address_hex"] + "h")
        parts.append(str(row["address_7bit"]))
    if row.get("address_byte") is not None:
        parts.append(row["address_byte"])
        parts.append(row["address_byte"] + "h")
    parts.extend(_presentation_tokens(row))
    if row["rw"]:
        parts.append(row["rw"])
        # v37.10: both address forms searchable in either
        # display mode ("50:Write" and address byte "A0").
        if row["address_hex"] is not None:
            parts.append("%s:%s" % (row["address_hex"],
                                    row["rw"].title()))
    if row["data_hex"]:
        parts.append(row["data_hex"])
    if row["ack_flags"]:
        parts.append(row["ack_flags"])
    if row["fail_items"]:
        parts.append("fail " + " ".join(row["fail_items"]))
    return " ".join(parts).lower()


def _norm_token(tok):
    t = tok.strip().lower()
    if t.startswith("0x"):
        t = t[2:]
    if t.endswith("h") and len(t) > 1:
        t = t[:-1]
    return t


def _row_values(row):
    """Underlying numeric values a search token can hit:
    7-bit address, address byte, every wire byte (data_hex
    includes address bytes), plus SMBus semantic command /
    PEC / byte-count values when present. Presentation
    radix never changes these."""
    vals = set()
    if row.get("address_7bit") is not None:
        vals.add(row["address_7bit"])
    if row.get("address") is not None:
        vals.add(row["address"])
    for tok in (row.get("data_hex") or "").split():
        try:
            vals.add(int(tok, 16))
        except ValueError:
            pass
    sem = row.get("smbus") or {}
    for key in ("command", "pec", "byte_count"):
        raw = str(sem.get(key) or "")
        if re.fullmatch(r"[0-9A-Fa-f]{1,2}", raw):
            vals.add(int(raw, 16))
    return vals


def _ascii_data_text(row):
    """ASCII rendering of the row's data bytes (address
    bytes stripped as in the Data cell; SMBus semantic data
    when present), for ASCII-mode text search."""
    import decode_radix
    sem = row.get("smbus") or {}
    raw = sem.get("data") if sem else None
    if raw:
        toks = str(raw).split()
        if all(re.fullmatch(r"[0-9A-Fa-f]{1,2}", x)
               for x in toks):
            return decode_radix.ascii_text(
                [int(x, 16) for x in toks])
        return ""
    toks = (row.get("data_hex") or "").split()
    # Strip leading address byte(s): 10-bit write header+low
    # byte when the header form is present, else one byte.
    vals = []
    for tok in toks:
        try:
            vals.append(int(tok, 16))
        except ValueError:
            return ""
    if vals and (vals[0] & 0xF8) == 0xF0 and not vals[0] & 1 \
            and len(vals) >= 2:
        vals = vals[2:]
    elif vals:
        vals = vals[1:]
    return decode_radix.ascii_text(vals)


def _token_matches(row, tok, radix="hex"):
    """Does one query token match this row? v37.14 radix
    rules: a token containing A-F is always Hex and 0x is
    always Hex, in every mode (A0/A1/F2 hit identically);
    a pure-digit token reads in the current radix
    (Decimal/Binary/Octal) against underlying values, so
    the same value typed in the displayed radix finds the
    same rows; Hex/ASCII keep the legacy hex-byte /
    decimal-address semantics. ASCII mode additionally
    matches the Data ASCII text."""
    import decode_radix
    radix = decode_radix.normalize(radix)
    raw = tok.strip()
    if raw.lower().startswith("0x"):
        t = _norm_token(tok)
        if re.fullmatch(r"[0-9a-f]{1,3}", t):
            return int(t, 16) in _row_values(row) or \
                t in row["search_text"].split()
        return False
    t = _norm_token(tok)
    if not t:
        return True
    m = re.match(r"^pkt\s*(\d+)$", t)
    if m:
        return row["packet_id"] == int(m.group(1))
    m = re.match(r"^t\s*([<>])\s*([\d.]+)$", t)
    if m:
        v = float(m.group(2))
        return (row["t_start_us"] > v if m.group(1) == ">"
                else row["t_start_us"] < v)
    if t in ("ack", "nack"):
        flags = row["ack_flags"].split()
        return t.upper() in flags
    if t == "fail":
        return bool(row["fail_items"])
    if t in ("read", "write"):
        return (row["rw"] or "").lower() == t
    if radix in ("dec", "bin", "oct") and t.isdigit():
        value = decode_radix.parse_search_number(t, radix)
        if value is None:
            return False
        return value in _row_values(row)
    if re.fullmatch(r"[0-9a-f]{1,2}", t):
        # Hex byte: address or any data byte.
        vals = []
        if row["address_hex"] is not None:
            vals.append(row["address_hex"].lower())
        vals.extend(b.lower() for b in row["data_hex"].split())
        if t.zfill(2) in vals:
            return True
        # A 1-2 digit decimal address also matches the 7-bit value.
        if t.isdigit() and row["address_7bit"] is not None:
            if int(t) == row["address_7bit"]:
                return True
        if radix == "ascii" and raw in _ascii_data_text(row):
            return True
        return False
    if t.isdigit():
        if row["address_7bit"] == int(t):
            return True
        # Presented 10-bit address label ("152") is hex
        # digits; exact search-token match, so an Index/pkt
        # number in search_text never false-hits.
        return t in row["search_text"].split()
    if re.fullmatch(r"[0-9a-f]{3}", t):
        # Presented 10-bit address with hex letters ("1a5").
        return t in row["search_text"].split()
    if radix == "ascii" and raw in _ascii_data_text(row):
        return True
    return t in row["search_text"]


def search(rows, query, radix="hex"):
    """Full-text search (AND over tokens). Empty query -> all
    rows. radix (v37.14) only changes how a pure-digit token
    is read; A-F / 0x tokens are always Hex."""
    if query is None or not str(query).strip():
        return list(rows)
    tokens = re.split(r"[\s,]+", str(query).strip())
    return [r for r in rows
            if all(_token_matches(r, tok, radix)
                   for tok in tokens if tok)]


def _filter_matches(row, flt, value):
    """One declared filter against one row (stage 1.3 semantics:
    nonempty = column truthy, token = value is a whole word in
    the column text, equals = column equals the filter value)."""
    cell = row.get(flt["column"])
    match = flt["match"]
    if match == "nonempty":
        return bool(cell)
    if match == "token":
        return flt["value"] in (cell or "").split()
    if match == "equals":
        return cell == value
    raise ValueError("unknown decode filter match %r" % match)


def filter_rows(rows, declaration, **values):
    """FR-13 filters, declared (stage 1.3): values are keyed by
    declared filter id (only_fail_related / only_nack / address
    in the current registry); an undeclared filter id is a hard
    error, never silently ignored. False/None values do not
    filter (address=0 still does)."""
    declared = {f["id"]: f for f in declaration["filters"]}
    unknown = sorted(set(values) - set(declared))
    if unknown:
        raise ValueError("undeclared decode filter(s) %r "
                         "(declared: %r)"
                         % (unknown, sorted(declared)))
    out = list(rows)
    for flt in declaration["filters"]:
        value = values.get(flt["id"])
        if value is None or value is False:
            continue
        out = [r for r in out if _filter_matches(r, flt, value)]
    return out


def query_decode_table(rows, declaration, query=None, **values):
    """Search + declared filters combined (TC-SRCH-04:
    intersection)."""
    return search(filter_rows(rows, declaration, **values), query)


def _convert_csv_value(col_type, raw):
    """CSV cell -> row value by declared column type (stage 1.3;
    each type reproduces the pre-1.3 hand-written conversion)."""
    if col_type == "int":
        return int(raw)
    if col_type == "int_or_none":
        return int(raw) if raw else None
    if col_type == "float_or_none":
        return float(raw) if raw else None
    if col_type == "bool":
        return raw in ("True", "true", "1")
    if col_type == "list_pipe":
        # '|' separator: ';' cannot be used, item names contain
        # ';' themselves.
        return [s for s in (raw or "").split("|") if s]
    if col_type == "string_or_none":
        return raw or None
    if col_type == "string_or_empty":
        return raw or ""
    if col_type == "string":
        return raw
    raise ValueError("unknown decode column type %r" % col_type)


def read_decode_table_csv(path, declaration):
    """Read a decode-table CSV back into rows (declared column
    order, values converted by declared type, search_text
    rebuilt)."""
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        for rec in csv.DictReader(f):
            row = {}
            for col in declaration["columns"]:
                if col["id"] == "search_text":
                    continue
                row[col["id"]] = _convert_csv_value(
                    col["type"], rec[col["id"]])
            if any(c["id"] == "search_text"
                   for c in declaration["columns"]):
                search_text = _search_text(row)
                row = {c["id"]: (search_text
                                 if c["id"] == "search_text"
                                 else row[c["id"]])
                       for c in declaration["columns"]}
            rows.append(row)
    return rows


def write_decode_table_csv(path, rows, declaration):
    """Write the decode table CSV (FR-15): header and column
    order are the declared non-internal columns; list values
    are '|'-joined."""
    columns = [c["id"] for c in declaration["columns"]
               if c.get("presentation") != "internal"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(columns)
        for r in rows:
            w.writerow(["|".join(r[c]) if isinstance(r[c], list)
                        else r[c] for c in columns])
    return path
