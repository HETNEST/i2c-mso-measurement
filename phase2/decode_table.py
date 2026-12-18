#!/usr/bin/env python3
"""
Phase 2 decode table — Stage 3 (design §4.4; FR-11~FR-15; D-5).

Builds the packet list the GUI shows (one row per packet), with
full-text search (D-5, TC-SRCH-01~04) and filters. Search and
filters are pure views over the packetizer output: they never change
a packet, a measurement, or a judgment.

Row shape:
  packet_id, t_start_us, t_stop_us, address_7bit, address_hex,
  address_byte (the address byte incl. R/W bit, hex — e.g. "A0"
  for 7-bit 0x50 WRITE; the GUI must show the conversion
  address_byte = (address_7bit << 1) | R/W, the PM §2.1/R-D3),
  rw, data_hex (space-separated byte values, address byte first),
  ack_flags (per-byte "ACK"/"NACK"), n_bytes, complete,
  segments ("START;Sr@12.19us:READ" — boundary/type summary),
  scope_cross_check, fail_items (items whose worst instance points
  here and failed), worst_items (all items whose worst points here).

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
Filters (FR-13): only_fail_related, only_nack, address (7-bit int).
Search and filters combine as an intersection (TC-SRCH-04); clearing
the search restores the filtered set.
"""
import csv
import re

from packetizer import packet_data_summary, packet_ack_summary


def build_decode_table(packets, traceability, results):
    """Build decode-table rows from packets + traceability."""
    rows = []
    for p in packets:
        fail_items = sorted(
            item for item, tr in traceability.items()
            if tr.get("worst_packet_id") == p["packet_id"]
            and results.get(item, {}).get("pass") is False)
        worst_items = sorted(
            item for item, tr in traceability.items()
            if tr.get("worst_packet_id") == p["packet_id"])
        addr = p["address_7bit"]
        addr_byte = p.get("address_byte")
        row = {
            "packet_id": p["packet_id"],
            "t_start_us": p["t_start_us"],
            "t_stop_us": p["t_stop_us"],
            "address_7bit": addr,
            "address_hex": ("%02X" % addr) if addr is not None else None,
            "address_byte": ("%02X" % addr_byte)
                            if addr_byte is not None else None,
            "rw": p["rw"],
            "data_hex": packet_data_summary(p),
            "ack_flags": packet_ack_summary(p),
            "n_bytes": len(p["bytes"]),
            "complete": p["complete"],
            "segments": _segments_summary(p),
            "scope_cross_check": p["scope_cross_check"],
            "fail_items": fail_items,
            "worst_items": worst_items,
        }
        row["search_text"] = _search_text(row)
        rows.append(row)
    return rows


def _segments_summary(packet):
    """Boundary/type summary, e.g. \"START;Sr@12.190us:READ\".
    Sr opens a segment, not a new packet (the PM §2.2)."""
    parts = ["START"]
    for seg in packet.get("segments", []):
        parts.append("Sr@%.3fus:%s"
                     % (seg["t_start_us"], seg["direction"] or "?"))
    return ";".join(parts)


def _search_text(row):
    parts = ["pkt %d" % row["packet_id"]]
    if row["address_hex"] is not None:
        parts.append(row["address_hex"])
        parts.append(row["address_hex"] + "h")
        parts.append(str(row["address_7bit"]))
    if row.get("address_byte") is not None:
        parts.append(row["address_byte"])
        parts.append(row["address_byte"] + "h")
    if row["rw"]:
        parts.append(row["rw"])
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


def _token_matches(row, tok):
    """Does one query token match this row?"""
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
            return int(t) == row["address_7bit"]
        return False
    if t.isdigit():
        return row["address_7bit"] == int(t)
    return t in row["search_text"]


def search(rows, query):
    """Full-text search (AND over tokens). Empty query -> all rows."""
    if query is None or not str(query).strip():
        return list(rows)
    tokens = re.split(r"[\s,]+", str(query).strip())
    return [r for r in rows
            if all(_token_matches(r, tok) for tok in tokens if tok)]


def filter_rows(rows, only_fail_related=False, only_nack=False,
                address=None):
    """FR-13 filters; combine with search by intersection."""
    out = list(rows)
    if only_fail_related:
        out = [r for r in out if r["fail_items"]]
    if only_nack:
        out = [r for r in out if "NACK" in r["ack_flags"].split()]
    if address is not None:
        out = [r for r in out if r["address_7bit"] == address]
    return out


def query_decode_table(rows, query=None, only_fail_related=False,
                       only_nack=False, address=None):
    """Search + filters combined (TC-SRCH-04: intersection)."""
    out = filter_rows(rows, only_fail_related, only_nack, address)
    return search(out, query)


def read_decode_table_csv(path):
    """Read a decode-table CSV back into rows (with search_text
    rebuilt). fail_items / worst_items are '|'-joined in the file
    (';' cannot be the separator: item names contain ';', e.g.
    tVD;ACK)."""
    import csv as _csv
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        for rec in _csv.DictReader(f):
            row = dict(rec)
            row["packet_id"] = int(row["packet_id"])
            row["t_start_us"] = (float(row["t_start_us"])
                                 if row["t_start_us"] else None)
            row["t_stop_us"] = (float(row["t_stop_us"])
                                if row["t_stop_us"] else None)
            row["address_7bit"] = (int(row["address_7bit"])
                                   if row["address_7bit"] else None)
            row["address_byte"] = (row.get("address_byte") or None)
            row["segments"] = row.get("segments") or ""
            row["n_bytes"] = int(row["n_bytes"])
            row["complete"] = row["complete"] in ("True", "true", "1")
            row["fail_items"] = [s for s in
                                 (row["fail_items"] or "").split("|")
                                 if s]
            row["worst_items"] = [s for s in
                                  (row["worst_items"] or "").split("|")
                                  if s]
            row["search_text"] = _search_text(row)
            rows.append(row)
    return rows


def write_decode_table_csv(path, rows):
    """Write the decode table CSV (FR-15)."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["packet_id", "t_start_us", "t_stop_us",
                    "address_7bit", "address_hex", "address_byte",
                    "rw", "data_hex",
                    "ack_flags", "n_bytes", "complete", "segments",
                    "scope_cross_check", "fail_items", "worst_items"])
        for r in rows:
            w.writerow([r["packet_id"], r["t_start_us"], r["t_stop_us"],
                        r["address_7bit"], r["address_hex"],
                        r.get("address_byte"), r["rw"],
                        r["data_hex"], r["ack_flags"], r["n_bytes"],
                        r["complete"], r.get("segments", ""),
                        r["scope_cross_check"],
                        "|".join(r["fail_items"]),
                        "|".join(r["worst_items"])])
    return path
