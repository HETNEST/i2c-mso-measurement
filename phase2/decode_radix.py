#!/usr/bin/env python3
"""Global decode radix presentation (v37.14, Maintainer 2026-12-30).

One global switch for the GUI decode table: Hex / Decimal /
Binary / Octal convert Address (numeric part only; R/W text
never converts), Command, Data (per byte) and PEC together.
ASCII keeps those fields in Hex and adds an ASCII segment to
the Data cell only (0x20-0x7E shown directly, every other
byte "."). Byte Count is always Decimal in the GUI table;
time, Error, Protocol Type, State, ACK/NACK, index and
RD/WR never convert. Presentation only: backend rows,
measurement, judgement, decode CSV (always Hex) and the
HTML report decode table (fixed Hex, stated in its heading)
are untouched. The switch is not persisted: every launch
starts in Hex so a forgotten mode cannot mislead a reading;
the current radix is shown beside the search box.

Attribution: the five-radix concept is a PGY developer-site
claim (not a formal specification; no consistency with PGY
is claimed). The ASCII column with "." placeholders follows
Acute's public SPD screenshot presentation. Global (not
per-column) switching, field applicability, Byte Count
Decimal, CSV/HTML fixed Hex and the search rules are this
project's own design.

Pure module: no tkinter, no gui_model import.
"""
import re

RADIXES = ("hex", "dec", "bin", "oct", "ascii")
RADIX_LABELS = {"hex": "Hex", "dec": "Decimal",
                "bin": "Binary", "oct": "Octal",
                "ascii": "ASCII"}
_BASE = {"hex": 16, "dec": 10, "bin": 2, "oct": 8}


def normalize(radix):
    return radix if radix in RADIXES else "hex"


def format_value(value, radix, hex_width=2):
    """One byte/address value in the radix. Hex keeps the
    existing zero-padded width (2, or 3 for a 10-bit
    address); Binary is 8 bits per byte (wider values keep
    their natural width), Octal 3 digits per byte, Decimal
    unpadded. ASCII mode formats numerics as Hex (only the
    Data cell gains the ASCII segment)."""
    radix = normalize(radix)
    v = int(value)
    if radix == "dec":
        return str(v)
    if radix == "bin":
        return format(v, "08b") if v <= 0xFF else format(v, "b")
    if radix == "oct":
        return format(v, "03o") if v <= 0xFF else format(v, "o")
    return "%0*X" % (hex_width, v)


def ascii_text(values):
    """Data bytes -> ASCII segment text: 0x20-0x7E direct,
    everything else "." (no escapes)."""
    return "".join(chr(v) if 0x20 <= v <= 0x7E else "."
                   for v in values)


def format_bytes(values, radix):
    """Per-byte tokens joined by spaces; ASCII mode appends
    the bracketed ASCII segment, e.g. "41 42 [AB]"."""
    radix = normalize(radix)
    vals = [int(v) for v in values]
    if not vals:
        return ""
    text = " ".join(format_value(v, radix) for v in vals)
    if radix == "ascii":
        text += " [%s]" % ascii_text(vals)
    return text


_HEX_TOKEN = re.compile(r"^[0-9A-Fa-f]{1,3}$")


def convert_hex_text(text, radix, ascii_segment=False):
    """Convert a cell of space-separated hex byte tokens.
    Tokens that are not plain hex bytes (UDID descriptive
    text, "--", labels) pass through unchanged, so a
    descriptive cell is never mangled. With ascii_segment
    and every token a hex byte, ASCII mode appends the
    bracketed segment."""
    radix = normalize(radix)
    if not text or radix == "hex":
        return text
    tokens = str(text).split()
    if not tokens or not all(_HEX_TOKEN.match(t)
                             and int(t, 16) <= 0xFF
                             for t in tokens):
        return text
    return format_bytes([int(t, 16) for t in tokens], radix) \
        if ascii_segment or radix != "ascii" else text


def convert_address_text(text, radix):
    """Address cell: "50:Write" -> numeric part converts,
    R/W text fixed; "A0" / "F2 52" (Include R/W byte form)
    convert per byte; SMBus descriptive "Slave Address:61"
    / "Host Address:08" convert the trailing hex value;
    "—" / "" unchanged."""
    radix = normalize(radix)
    if not text or text == "—" or radix in ("hex", "ascii"):
        return text
    text = str(text)
    if ":" in text:
        head, _, tail = text.rpartition(":")
        if tail in ("Read", "Write") and _HEX_TOKEN.match(head):
            return "%s:%s" % (
                format_value(int(head, 16), radix,
                             hex_width=len(head)), tail)
        if _HEX_TOKEN.match(tail):
            return "%s:%s" % (
                head, format_value(int(tail, 16), radix))
        return text
    return convert_hex_text(text, radix)


def convert_command_text(text, radix):
    """Command cell: a plain hex byte converts; descriptive
    forms ("Targeted Slave Address:61 Bit:0") convert the
    hex value after the colon and keep the wording."""
    radix = normalize(radix)
    if not text or radix in ("hex", "ascii"):
        return text
    text = str(text)
    if _HEX_TOKEN.match(text):
        return format_value(int(text, 16), radix)
    m = re.match(r"^(.*:)([0-9A-Fa-f]{1,2})(\s.*)?$", text)
    if m:
        return "%s%s%s" % (m.group(1),
                           format_value(int(m.group(2), 16),
                                        radix),
                           m.group(3) or "")
    return text


def byte_count_decimal(text):
    """Byte Count cell (hex string in the backend row, scope
    export form) -> Decimal display, fixed in every radix.
    "" stays "". Non-hex text passes through."""
    if not text:
        return text
    try:
        return str(int(str(text), 16))
    except ValueError:
        return text


def parse_search_number(token, radix):
    """Pure-digit search token -> value in the current radix,
    or None when the digits are invalid in that radix
    (e.g. "9" in Octal, "2" in Binary). Hex/ASCII modes
    return None: their numeric semantics stay the legacy
    hex-byte / decimal-address rules in decode_table."""
    radix = normalize(radix)
    if radix not in ("dec", "bin", "oct"):
        return None
    if not token.isdigit():
        return None
    try:
        return int(token, _BASE[radix])
    except ValueError:
        return None
