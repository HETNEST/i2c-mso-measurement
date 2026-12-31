#!/usr/bin/env python3
"""
SMBus semantic decode presentation (v37.4, Maintainer 2026-12-29).

The measurement/decode core is protocol-generic (packetizer
bytes + ACKs). In SMBus mode the decode table presents the
Tektronix SMBus Bus Decode Results columns -- Start Time,
Protocol Type, Address(h), RD/WR(h), Command Code(h),
Byte Count(h), Data_LSB_MSB(h), Acknowledgement(h), PEC(h),
Unframed(h), Error, Stop Time -- with one row per segment
(Command before Repeated START, Response after), matching
the scope export Maintainer supplied (Tek000.csv, 311 rows).

Classification unit is the whole transaction (initial START
to STOP, repeated START included), per SMBus Specification
3.3.1 section 6.5 (protocols) and 6.6.3 (ARP). Shape
ambiguity is resolved to ONE Protocol Type (Maintainer ruling,
same as Tektronix/PGY; no Ambiguous label) by this priority,
tuned to reproduce the scope labels on Tek000.csv:

  1. Special addresses first: 0x61 ARP (command decides),
     0x08 Host Notify / Notify ARP Master.
  2. Fixed-shape protocols (Quick, Send/Receive Byte,
     Write/Read Byte/Word, Process Call, Write/Read 32/64)
     before count-prefixed Block shapes of the same length
     (e.g. Write 32 wins over Block Write N=3).
  3. Block shapes when the byte-count byte is consistent
     (count excludes PEC, N may be 0, max 255;
     BlockWrite-BlockRead M+N <= 255).
  4. PEC: CRC-8 (x^8+x^2+x+1, init 0x00 -- reverse-verified
     on all 60 PEC rows of Tek000.csv) over every wire byte
     including address bytes with R/W bit, command, count and
     data, excluding ACK and START/STOP; a combined format
     carries one PEC at the very end. A trailing byte is
     taken as PEC only when the shape needs it (ARP, block
     count leaves exactly one extra byte, or the fixed shape
     is otherwise unmatched) and the CRC verifies -- a fixed
     shape that already matches keeps its last byte as data.
     ARP packets must carry PEC (missing -> Error); general
     protocols without PEC are not an error and the PEC cell
     stays blank (distinct from PEC=00).
  5. Anything else falls back to a plain Write/Read label
     with the bytes shown; nothing is invented.

Known limitation (disclosed in the v37.4 fix note): without a
device command table some shapes are inherently ambiguous
(Block Write N=3 vs Write 32, Send Byte+PEC vs Write Byte);
the priority above picks the fixed-shape label, as the scope
does on the reference capture, so a real Block Write with
N=3 would be labelled Write 32.
"""

ARP_ADDRESS = 0x61
HOST_ADDRESS = 0x08


def pec_crc(data, init=0x00):
    """SMBus PEC CRC-8, polynomial x^8+x^2+x+1 (0x07)."""
    crc = init
    for b in data:
        crc ^= b & 0xFF
        for _ in range(8):
            crc = (((crc << 1) ^ 0x07) & 0xFF
                   if crc & 0x80 else (crc << 1) & 0xFF)
    return crc


def _hex(v):
    return "%02X" % v


def _hexs(values):
    return " ".join(_hex(v) for v in values)


_ADDRESS_TYPES = {
    0: "Fixed address device",
    1: "Dynamic and persistent address device",
    2: "Dynamic and volatile address device",
    3: "Random number device",
}
_INTERFACE_VERSIONS = {
    0: "SMBus 1.0", 1: "SMBus 1.1", 4: "SMBus Version 2.0",
    5: "SMBus Version 3.0", 6: "SMBus Version 3.1",
    7: "SMBus Version 3.2", 8: "SMBus Version 3.3",
    9: "SMBus Version 3.3.1",
}


def format_udid(data17, assigned=False):
    """17 UDID bytes -> scope-style semantic text (Tek000.csv
    wording). data17 = 16-byte UDID (MSB first) + slave /
    assigned address byte."""
    if len(data17) != 17:
        return _hexs(data17)
    cap, ver = data17[0], data17[1]
    vendor = (data17[2] << 8) | data17[3]
    device = (data17[4] << 8) | data17[5]
    interface = (data17[6] << 8) | data17[7]
    sub_vendor = (data17[8] << 8) | data17[9]
    sub_device = (data17[10] << 8) | data17[11]
    vendor_specific = int.from_bytes(bytes(data17[12:16]), "big")
    addr_type = _ADDRESS_TYPES.get(cap >> 6, "Reserved")
    udid_ver = (ver >> 3) & 0x7
    version_text = ("UDID version %d" % udid_ver
                    if udid_ver == 1 else "Reserved")
    iface_ver = interface & 0xF
    if iface_ver in _INTERFACE_VERSIONS:
        flags = [name for bit, name in
                 ((7, "ZONE"), (6, "IPMI"), (5, "ASF"),
                  (4, "OEM")) if interface & (1 << bit)]
        interface_text = _INTERFACE_VERSIONS[iface_ver]
        if flags:
            interface_text += " " + "/".join(flags)
    else:
        interface_text = "Reserved"
    return (
        "Device Capabilities:%s Version/Revision:%s "
        "Vendor ID:%04X Device ID:%04X Interface:%s "
        "Subsystem Vendor ID:%04X Subsystem Device ID:%04X "
        "Vendor Specific ID:%08X %s:%02X" % (
            addr_type, version_text, vendor, device,
            interface_text, sub_vendor, sub_device,
            vendor_specific,
            "Assigned Address" if assigned
            else "Device Slave Address",
            data17[16]))


class _Seg(object):
    """One segment's wire view: values[0] is the address byte."""

    def __init__(self, values, acks):
        self.values = list(values)
        self.acks = list(acks)
        self.addr_byte = self.values[0] if self.values else None
        self.address = (self.addr_byte >> 1
                        if self.addr_byte is not None else None)
        self.read = bool(self.addr_byte & 1) \
            if self.addr_byte is not None else False
        self.payload = self.values[1:]


def _result(seg, protocol_type, command="", byte_count="",
            data=None, pec=None, address=None, rdwr=None,
            error="", unframed=""):
    if data is None:
        data = seg.payload
    return {
        "protocol_type": protocol_type,
        "address": address if address is not None else (
            _hex(seg.address) if seg.address is not None
            else ""),
        "rdwr": rdwr if rdwr is not None else (
            "RD:1" if seg.read else "WR:0"),
        "command": command,
        "byte_count": byte_count,
        "data": data if isinstance(data, str) else _hexs(data),
        "ack": " ".join("0" if a else "1" for a in seg.acks),
        "pec": "" if pec is None else _hex(pec),
        "unframed": unframed,
        "error": error,
    }


def _pec_ok(wire):
    """wire = all transaction bytes; last byte is a valid PEC
    over everything before it."""
    return len(wire) >= 2 and pec_crc(wire[:-1]) == wire[-1]


def _arp_single(seg, wire):
    """0x61 single-segment write (Prepare/Reset/Assign)."""
    p = seg.payload
    if not p:
        return _result(seg, "ARP", error="Missing ARP Command")
    cmd = p[0]
    if cmd in (0x01, 0x02) or (cmd >= 0x20 and cmd % 2 == 0):
        if cmd == 0x01:
            name, command = "Prepare To ARP", "01"
            address = "61"
        elif cmd == 0x02:
            name, command = "Reset Device (general)", "02"
            address = "61"
        else:
            name = "Reset Device (directed)"
            command = "Targeted Slave Address:%02X Bit:%d" % (
                cmd >> 1, cmd & 1)
            address = "Slave Address:61"
        if len(p) == 2:
            pec = p[1]
            error = "" if _pec_ok(wire) else "PEC Error"
            return _result(seg, name, command=command, data=[],
                           pec=pec, address=address, error=error)
        if len(p) == 1:
            return _result(seg, name, command=command, data=[],
                           address=address,
                           error="Missing PEC")
        return _result(seg, name, command=command,
                       data=p[1:], address=address,
                       error="Unexpected Data")
    if cmd == 0x04:
        # Assign Address: cmd, count=0x11, UDID+assigned, PEC.
        if len(p) >= 3 and p[1] == 0x11 and len(p) == 2 + 17 + 1:
            error = "" if _pec_ok(wire) else "PEC Error"
            return _result(
                seg, "Assign Address", command="04",
                byte_count="11",
                data=format_udid(p[2:19], assigned=True),
                pec=p[19], error=error)
        if len(p) >= 3 and p[1] == 0x11 and len(p) == 2 + 17:
            return _result(
                seg, "Assign Address", command="04",
                byte_count="11",
                data=format_udid(p[2:19], assigned=True),
                error="Missing PEC")
        return _result(seg, "Assign Address", command="04",
                       byte_count=_hex(p[1]) if len(p) > 1 else "",
                       data=p[2:], error="Invalid Byte Count")
    if cmd == 0x03 or (cmd >= 0x21 and cmd % 2 == 1):
        # Get UDID command without its response segment.
        directed = cmd != 0x03
        name = ("Get UDID (directed) Command" if directed
                else "Get UDID (general) Command")
        command = ("Targeted Slave Address:%02X Bit:%d"
                   % (cmd >> 1, cmd & 1) if directed else "03")
        return _result(seg, name, command=command, data=p[1:],
                       error="No Response" if len(p) == 1 else "")
    return _result(seg, "ARP (Unknown Command)",
                   command=_hex(cmd), data=p[1:],
                   error="Reserved ARP Command")


def _host_notify(seg, wire):
    p = seg.payload
    dev = p[0]
    data = p[1:3]
    pec = None
    error = ""
    if len(p) == 4 and _pec_ok(wire):
        pec = p[3]
    elif len(p) != 3:
        error = "Unexpected Data"
        data = p[1:]
    notify_arp = (dev == (ARP_ADDRESS << 1)
                  and list(data) == [0x00, 0x00])
    return _result(
        seg,
        "Notify ARP Master" if notify_arp
        else "Host Notify Protocol",
        command="Device Address:%02X Bit:%d" % (dev >> 1,
                                                dev & 1),
        data=data, pec=pec,
        address=("%s Address:08"
                 % ("Slave" if notify_arp else "Host")),
        error=error)


_FIXED_WRITE = {0: "Quick Command", 1: "Send Byte",
                2: "Write Byte", 3: "Write Word",
                5: "Write 32", 9: "Write 64"}
_FIXED_READ_RESPONSE = {1: "Read Byte", 2: "Read Word",
                        4: "Read 32", 8: "Read 64"}


def _single(seg, wire):
    p = seg.payload
    n = len(p)
    if seg.address == ARP_ADDRESS and not seg.read:
        return _arp_single(seg, wire)
    if seg.address == HOST_ADDRESS and not seg.read and n >= 3:
        return _host_notify(seg, wire)
    if not seg.read:
        if n in _FIXED_WRITE:
            name = _FIXED_WRITE[n]
            if name == "Quick Command":
                return _result(seg, name, data=[],
                               rdwr="RW:%d" % (seg.addr_byte & 1))
            if name == "Send Byte":
                return _result(seg, name, data=p)
            return _result(seg, name, command=_hex(p[0]),
                           data=p[1:])
        # Block Write: cmd, count, data[count] (+ PEC).
        if n >= 2 and p[1] == n - 2 and p[1] <= 255:
            return _result(seg, "Block Write",
                           command=_hex(p[0]),
                           byte_count=_hex(p[1]), data=p[2:])
        if n >= 3 and p[1] == n - 3 and _pec_ok(wire):
            return _result(seg, "Block Write",
                           command=_hex(p[0]),
                           byte_count=_hex(p[1]), data=p[2:-1],
                           pec=p[-1])
        # Fixed shape + PEC (only when the plain fixed shape
        # did not already match above).
        if n - 1 in _FIXED_WRITE and n - 1 >= 2 and _pec_ok(wire):
            name = _FIXED_WRITE[n - 1]
            return _result(seg, name, command=_hex(p[0]),
                           data=p[1:-1], pec=p[-1])
        if n >= 2:
            return _result(seg, "Write", command=_hex(p[0]),
                           data=p[1:])
        return _result(seg, "Write", data=p)
    # Single read segment.
    if n == 1:
        return _result(seg, "Receive Byte", data=p)
    if n >= 2 and p[0] == n - 1:
        return _result(seg, "Block Read Response",
                       byte_count=_hex(p[0]), data=p[1:])
    if n >= 3 and p[0] == n - 2 and _pec_ok(wire):
        return _result(seg, "Block Read Response",
                       byte_count=_hex(p[0]), data=p[1:-1],
                       pec=p[-1])
    return _result(seg, "Read", data=p)


def _combined(wseg, rseg, wire):
    """Write segment + Sr + Read segment -> (cmd_row, resp_row)
    or None when the shape is not a combined protocol."""
    wp, rp = wseg.payload, rseg.payload
    if wseg.address != rseg.address:
        return None
    # ARP Get UDID.
    if wseg.address == ARP_ADDRESS and len(wp) == 1:
        cmd = wp[0]
        if cmd == 0x03 or (cmd >= 0x21 and cmd % 2 == 1):
            directed = cmd != 0x03
            base = ("Get UDID (directed)" if directed
                    else "Get UDID (general)")
            command = ("Targeted Slave Address:%02X Bit:%d"
                       % (cmd >> 1, cmd & 1)
                       if directed else "03")
            cmd_row = _result(wseg, base + " Command",
                              command=command, data=[])
            if len(rp) == 1 + 17 + 1 and rp[0] == 0x11:
                error = "" if _pec_ok(wire) else "PEC Error"
                resp = _result(
                    rseg, base + " Response", byte_count="11",
                    data=format_udid(rp[1:18]), pec=rp[18],
                    error=error)
            elif len(rp) == 1 + 17 and rp[0] == 0x11:
                resp = _result(
                    rseg, base + " Response", byte_count="11",
                    data=format_udid(rp[1:18]),
                    error="Missing PEC")
            else:
                resp = _result(
                    rseg, base + " Response",
                    byte_count=_hex(rp[0]) if rp else "",
                    data=rp[1:], error="Invalid Byte Count")
            return cmd_row, resp
        return None
    # BlockWrite-BlockRead Process Call: write cmd+count+data,
    # read count+data (one PEC at the very end if present).
    if (len(wp) >= 2 and wp[1] == len(wp) - 2
            and len(rp) >= 1 and rp[0] == len(rp) - 1
            and wp[1] + rp[0] <= 255):
        return (
            _result(wseg,
                    "BlockWrite BlockRead Process Call Command",
                    command=_hex(wp[0]), byte_count=_hex(wp[1]),
                    data=wp[2:]),
            _result(rseg,
                    "BlockWrite BlockRead Process Call Response",
                    byte_count=_hex(rp[0]), data=rp[1:]))
    if (len(wp) >= 2 and wp[1] == len(wp) - 2
            and len(rp) >= 2 and rp[0] == len(rp) - 2
            and wp[1] + rp[0] <= 255 and _pec_ok(wire)):
        return (
            _result(wseg,
                    "BlockWrite BlockRead Process Call Command",
                    command=_hex(wp[0]), byte_count=_hex(wp[1]),
                    data=wp[2:]),
            _result(rseg,
                    "BlockWrite BlockRead Process Call Response",
                    byte_count=_hex(rp[0]), data=rp[1:-1],
                    pec=rp[-1]))
    # Process Call: cmd + 2 data -> 2 data.
    if len(wp) == 3 and len(rp) == 2:
        return (_result(wseg, "Process Call Command",
                        command=_hex(wp[0]), data=wp[1:]),
                _result(rseg, "Process Call Response",
                        data=rp))
    if len(wp) == 3 and len(rp) == 3 and _pec_ok(wire):
        return (_result(wseg, "Process Call Command",
                        command=_hex(wp[0]), data=wp[1:]),
                _result(rseg, "Process Call Response",
                        data=rp[:-1], pec=rp[-1]))
    # Read Byte/Word/32/64 and Block Read: write cmd only.
    if len(wp) == 1:
        n = len(rp)
        if n in _FIXED_READ_RESPONSE:
            name = _FIXED_READ_RESPONSE[n]
            return (_result(wseg, name + " Command",
                            command=_hex(wp[0]), data=[]),
                    _result(rseg, name + " Response", data=rp))
        if n >= 1 and rp[0] == n - 1:
            return (_result(wseg, "Block Read Command",
                            command=_hex(wp[0]), data=[]),
                    _result(rseg, "Block Read Response",
                            byte_count=_hex(rp[0]), data=rp[1:]))
        if n - 1 in _FIXED_READ_RESPONSE and _pec_ok(wire):
            name = _FIXED_READ_RESPONSE[n - 1]
            return (_result(wseg, name + " Command",
                            command=_hex(wp[0]), data=[]),
                    _result(rseg, name + " Response",
                            data=rp[:-1], pec=rp[-1]))
        if n >= 2 and rp[0] == n - 2 and _pec_ok(wire):
            return (_result(wseg, "Block Read Command",
                            command=_hex(wp[0]), data=[]),
                    _result(rseg, "Block Read Response",
                            byte_count=_hex(rp[0]),
                            data=rp[1:-1], pec=rp[-1]))
    return None


def classify_packet(segments):
    """segments: list of (values, acks) per segment, values[0]
    = address byte. Returns one semantic dict per segment
    (Tektronix SMBus columns, minus Start/Stop Time which the
    caller formats from the row times)."""
    segs = [_Seg(values, acks) for values, acks in segments]
    wire = []
    for s in segs:
        wire.extend(s.values)
    if not segs or all(not s.values for s in segs):
        # Capture-end fragment with no decoded byte: the scope
        # prints an empty row; the caller keeps the framing /
        # No STOP error from the generic decode row.
        empty = {"protocol_type": "", "address": "",
                 "rdwr": "", "command": "", "byte_count": "",
                 "data": "", "ack": "", "pec": "",
                 "unframed": "", "error": ""}
        return [dict(empty) for _s in segs] or [dict(empty)]
    if len(segs) == 2 and not segs[0].read and segs[1].read:
        pair = _combined(segs[0], segs[1], wire)
        if pair is not None:
            return list(pair)
    return [_single(s, wire) for s in segs]
