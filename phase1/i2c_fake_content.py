#!/usr/bin/env python3
"""I2C protocol pack: FakeSession synthetic content (stage 1.7).

The FakeSession architecture (scripted SCPI session, waveform
re-encoding, instrument filesystem model) is platform code and
stays in phase2/fake_session.py. The I2C-specific scripted
content that lived inside it -- the bus-trigger VALue storage
model (scope_binstr), the TRIGger:A:BUS:B1:I2C write handling
and the bus-trigger/decode-threshold readbacks -- moved here
verbatim at stage 1.7, so a second protocol pack supplies its
own content object instead of editing the platform double.

Content-object interface consumed by FakeSession:
  handle_write(cmd, errors) -> bool
      True when the command is protocol content (handled,
      including deliberate no-op bus writes); instrument
      rejection messages are appended to `errors` exactly as
      the inline code queued them. False = not protocol
      content, the platform session handles it.
  replies() -> dict
      Scripted query replies owned by the protocol content,
      merged into the platform reply table (keys are disjoint
      by construction).

OFFLINE TEST DOUBLE content only -- never a live connection.
"""


def scope_binstr(qstring, width):
    """Model how the real scope stores an I2C trigger VALue QString
    (4-5-6 manual pp.1638/1640; v10 probe run 2026-12-11 14:44).
    Only 0, 1, X are legal; the string is right-aligned into the
    field and X-padded on the left (manual example: "1011" is
    stored as "XXX1011"). Any other character is stored as X:
    writing hex "50" stores "XXXXXX0" and "17" stores "XXXXXX1X"
    — which is how the v10 probe proved the old hex format wrong.
    An over-long string keeps its rightmost `width` characters."""
    s = "".join(c if c in "01X" else "X"
                for c in qstring.strip().strip('"').upper())
    if len(s) >= width:
        return s[-width:]
    return "X" * (width - len(s)) + s


class I2CFakeContent:
    """Scripted I2C bus-trigger content for FakeSession.

    bus_trigger_ok=False simulates the G2-false instrument: any
    TRIGger:A:BUS write queues an error in the error queue, so
    verify_bus_trigger_functional() sees it via EVMsg? and the
    flow must take the degraded path. (The flag keeps its
    historical FakeSession constructor name; FakeSession passes
    it through and exposes it unchanged.)"""

    def __init__(self, bus_trigger_ok=True):
        self.bus_trigger_ok = bus_trigger_ok
        # I2C trigger VALue storage (run-report §22): the real scope
        # stores ADDRess/DATa VALue as binary strings with X for
        # don't-care (manual pp.1638/1640). Unwritten fields read
        # back all-X — exactly what Maintainer' LRN_CMP table showed for
        # the never-written Trigger B ("XXXXXXX"/"XXXXXXXX").
        self.addr_value = "XXXXXXX"
        self.data_value = "XXXXXXXX"
        self.data_size = 1

    def handle_write(self, cmd, errors):
        if cmd.startswith(
                "TRIGger:A:BUS:B1:I2C:ADDRess:VALue "):
            # Scope stores the QString right-aligned, X-padded, with
            # non-binary characters as X (scope_binstr, run-report
            # §22). The flow now writes 7-bit binary ("1010000").
            self.addr_value = scope_binstr(
                cmd.split(" ", 1)[1], 7)
            if not self.bus_trigger_ok:
                errors.append(
                    '222, "Data out of range; '
                    'TRIGger:A:BUS:B1:I2C"')
            return True
        if cmd.startswith("TRIGger:A:BUS:B1:I2C:DATa:SIZe "):
            self.data_size = int(cmd.rsplit(" ", 1)[1])
            if not self.bus_trigger_ok:
                errors.append(
                    '222, "Data out of range; '
                    'TRIGger:A:BUS:B1:I2C"')
            return True
        if cmd.startswith("TRIGger:A:BUS:B1:I2C:DATa:VALue "):
            self.data_value = scope_binstr(
                cmd.split(" ", 1)[1], 8 * self.data_size)
            if not self.bus_trigger_ok:
                errors.append(
                    '222, "Data out of range; '
                    'TRIGger:A:BUS:B1:I2C"')
            return True
        if cmd.startswith("TRIGger:A:BUS"):
            # Any other bus-trigger write (SOUrce, CONDition,
            # MODe, DIRection, ...): accepted silently when the
            # bus trigger exists; on the G2-false instrument it
            # queues the same rejection (the historical inline
            # generic branch).
            if not self.bus_trigger_ok:
                errors.append(
                    '222, "Data out of range; '
                    'TRIGger:A:BUS:B1:I2C"')
            return True
        return False

    def replies(self):
        # Bus trigger + decode readbacks (S1: B1, ADDRANDDATA,
        # address 0x50, data 0x17, thresholds 2.5 V). The VALue
        # readbacks are the stored binary strings (run-report
        # §22): the flow writes "1010000"/"00010111" and the
        # scope returns them verbatim; unwritten they are all-X.
        return {
            "TRIGger:A:BUS:SOUrce?": "B1",
            "TRIGger:A:BUS:B1:I2C:CONDition?": "ADDRANDDATA",
            "TRIGger:A:BUS:B1:I2C:ADDRess:VALue?":
                self.addr_value,
            "TRIGger:A:BUS:B1:I2C:DATa:VALue?":
                self.data_value,
            "BUS:B1:I2C:CLOCk:THReshold?": "2.500000E+00",
            "BUS:B1:I2C:DATa:THReshold?": "2.500000E+00",
        }
