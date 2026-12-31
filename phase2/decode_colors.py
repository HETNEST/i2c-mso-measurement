#!/usr/bin/env python3
"""Decode field color code (v37.8, Maintainer 2026-12-30).

One palette + one segment builder shared by the GUI canvas
table, the waveform decode band and the HTML report, so the
three surfaces cannot drift. Colour maps to packet-format
fields (segment backgrounds), never to recoloured table text.

Attribution: palette body (State green / Address yellow /
Command blue / Byte Count light green / Data light cyan per
byte / ACK cyan) references Acute's public field-background
presentation. PEC light green-yellow, R/W orange-yellow,
NACK grey and Error red + warning sign + bold are this
project's proposal originals (Acute public presentation has
no counterpart). No consistency with PGY is claimed: PGY
public material only claims a color-code concept, with no
published palette or field-background evidence.

Pure module: no tkinter, no gui_model import (gui_model
imports html_report, which imports this module -- a cycle
otherwise). Callers pass the already-formatted cell strings
(gui_model.format_decode_row / format_smbus_decode_row);
this module only splits them into field segments.
"""

# field -> (background, foreground); None background = plain.
PALETTE = {
    "light": {
        "state": ("#35D435", "#062B06"),
        "address": ("#FFEB3B", "#3A3200"),
        "rw": ("#FFC107", "#3A2800"),
        "command": ("#A9CCE8", "#0B2A44"),
        "count": ("#C8E6C9", "#12351A"),
        "data": ("#D6F2F2", "#0B3333"),
        "ack": ("#29B6D8", "#04222E"),
        "nack": ("#CFD8DC", "#263238"),
        "pec": ("#DCE8B8", "#2E3A0B"),
        "protocol": ("#E3EAF2", "#16202C"),
        "error": ("#FFCDD2", "#7A0C14"),
        "plain": (None, None),
    },
    "dark": {
        "state": ("#1E6B2E", "#D8FFD8"),
        "address": ("#7A6A00", "#FFF3B0"),
        "rw": ("#8A5A00", "#FFE8B0"),
        "command": ("#2C4A6B", "#D6EAF8"),
        "count": ("#2E5B34", "#D8F2DC"),
        "data": ("#1F4A4A", "#D6F2F2"),
        "ack": ("#0E5A73", "#D2F0FA"),
        "nack": ("#3A4352", "#C9D2DE"),
        "pec": ("#4A5B2E", "#EFF5D6"),
        "protocol": ("#262D39", "#E8ECF2"),
        "error": ("#6B1E1E", "#FFD6D6"),
        "plain": (None, None),
    },
}

# Column id -> field for whole-cell columns. Data / Ack /
# Address(I2C) split into segments below.
_WHOLE_CELL_FIELD = {
    "index": "plain", "time": "plain", "start": "plain",
    "stop": "plain", "unframed": "plain",
    "protocol": "protocol", "command": "command",
    "count": "count", "pec": "pec", "rdwr": "rw",
}


def _seg(text, field):
    return {"text": text, "field": field}


def _data_segments(text):
    """Data cell: one segment per byte token (merged column,
    per-byte backgrounds; Block up to 255 bytes stays one
    column). "--" / "" stay plain."""
    if not text or text == "--":
        return [_seg(text, "plain")] if text else []
    # v37.14 ASCII segment "[A B]" may contain spaces (0x20
    # shown directly); keep the bracketed group one segment.
    tokens, buf = [], None
    for tok in text.split():
        if buf is not None:
            buf += " " + tok
            if tok.endswith("]"):
                tokens.append(buf)
                buf = None
        elif tok.startswith("[") and not tok.endswith("]"):
            buf = tok
        else:
            tokens.append(tok)
    if buf is not None:
        tokens.append(buf)
    return [_seg(tok, "data") for tok in tokens]


def _ack_segments(text):
    """Ack cell tokens: ACK/A/0 -> ack, NACK/N/1 -> nack
    (SMBus Acknowledgement(h) prints 0=ACK 1=NACK, Tektronix
    style). "--" plain. A normal end-of-read NACK is grey,
    never red (Maintainer rule; red is Error field only)."""
    if not text or text == "--":
        return [_seg(text, "plain")] if text else []
    out = []
    for tok in text.split():
        up = tok.upper()
        if up in ("ACK", "A", "0"):
            out.append(_seg(tok, "ack"))
        elif up in ("NACK", "N", "1"):
            out.append(_seg(tok, "nack"))
        else:
            out.append(_seg(tok, "plain"))
    return out


def _address_segments(text):
    """I2C Address cell "50:Write": address part + R/W part
    as separate field segments. SMBus Address(h) is a bare
    hex address (RD/WR is its own column)."""
    if not text or text == "—":
        return [_seg(text, "plain")] if text else []
    if ":" in text:
        addr, _, rw = text.partition(":")
        if rw in ("Read", "Write"):
            return [_seg(addr, "address"), _seg(rw, "rw")]
        # SMBus semantic address ("Host Address:08") is one
        # address field, not address + R/W.
        return [_seg(text, "address")]
    return [_seg(text, "address")]


def _error_segments(text):
    if not text or text == "--":
        return [_seg(text, "plain")] if text else []
    return [_seg("⚠ " + text, "error")]


def segment_cells(cells, column_ids):
    """Formatted cell strings + column ids -> per-cell segment
    lists [{text, field}]. Same order/length as cells."""
    out = []
    for cell, col in zip(cells, column_ids):
        text = "" if cell is None else str(cell)
        if col == "data":
            out.append(_data_segments(text))
        elif col == "ack":
            out.append(_ack_segments(text))
        elif col == "address":
            out.append(_address_segments(text))
        elif col == "error":
            out.append(_error_segments(text))
        else:
            field = _WHOLE_CELL_FIELD.get(col, "plain")
            out.append([_seg(text, field)] if text else [])
    return out


# Waveform decode band mark kind -> field (gui_model
# decode_marks kinds). Labels S/Sr/P are State; the GUI adds
# field label prefixes (Addr/Cmd/...) only where space
# allows -- SMBus command/count/pec segmentation of the band
# needs semantic byte positions the marks do not carry, so
# the band colours address/data/ack/nack/state from the same
# palette and does not invent command boundaries.
BAND_FIELD = {
    "start": "state", "sr": "state", "stop": "state",
    "addr": "address", "data": "data",
    "ack": "ack", "nack": "nack",
}


def error_category(error_text):
    """Classify one row's Error text for the summary chips
    (bonus item). Returns None for no error. Categories:
    pec_error / missing_pec / framing / unexpected_nack /
    stop / other. A row may count once per category present
    in its text."""
    text = (error_text or "").strip()
    if not text or text == "--":
        return []
    cats = []
    low = text.lower()
    if "pec error" in low:
        cats.append("pec_error")
    if "missing pec" in low:
        cats.append("missing_pec")
    if "framing" in low:
        cats.append("framing")
    if "unexpected nack" in low:
        cats.append("unexpected_nack")
    if "no stop" in low or "stop error" in low:
        cats.append("stop")
    if not cats:
        cats.append("other")
    return cats


ERROR_CATEGORIES = ("pec_error", "missing_pec", "framing",
                    "unexpected_nack", "stop", "other")
