#!/usr/bin/env python3
"""
Phase 2 live session — transport layer (VISA).

Design reference: phase2-technical-design-2026-12-10.md §3.2.
This module owns ALL VISA interaction. No SCPI command strings are
built here (those live in instrument.py); this layer only moves bytes.

Environment contract (design §3.8):
  * PyVISA is installed ONLY on the Windows deployment PC, never on
    this Linux VM. ``import pyvisa`` fails here by design.
  * This module therefore imports pyvisa LAZILY, inside open_session(),
    and raises a clear, actionable error (with the Stage 0 deployment
    checklist) instead of an ImportError traceback.
  * Unit/offline tests use fake_session.FakeSession, never this module.

Timeout policy (design §3.2): the read timeout scales with the amount
of data being transferred. CURVe? on a 12.5M-point record is ~25 MB
per channel; a fixed 10 s timeout would falsely fail long captures.
  timeout_s = base_s + bytes_expected * per_mb_s / 1e6
Retry policy: only transport failures (timeout / disconnect) are
retried, at most twice; an instrument error (EVMsg? non-empty) stops
the flow immediately and is never retried.
"""
import struct

# *ESR? error bits (IEEE 488.2): CME 0x20 | EXE 0x10 | DDE 0x08 |
# QYE 0x04. Bit 0 (OPC, operation complete) and bit 1 (RQC) are NOT
# errors — a plain "ESR != 0 means error" test is wrong.
ESR_ERROR_BITS = 0x3C


def evmsg_is_empty(msg):
    """True if an EVMsg? reply means the error queue is empty.

    Real-instrument finding (MSO46B FV 2.28.19, the project owner on the Windows
    PC, 2026-12-10 17:52): the empty queue answers
    1,"No events to report - new events pending *ESR?" — the message
    TEXT is the empty marker, not the numeric code (the old test only
    recognised a reply starting with '0, "No events to report' and
    misread this as a queued error).
    """
    return msg is not None and "No events to report" in msg


def esr_error_bits(esr):
    """Mask an *ESR? value down to its error bits (CME|EXE|DDE|QYE).

    Returns 0 when there is no error; an OPC-only value (e.g. 1)
    masks to 0. An unparseable value counts as an error.
    """
    try:
        return int(esr) & ESR_ERROR_BITS
    except (TypeError, ValueError):
        return ESR_ERROR_BITS


PYVISA_MISSING_MSG = (
    "PyVISA is not installed in this environment. PyVISA is a Phase 2 "
    "dependency installed ONLY on the Windows deployment PC (see "
    "dry-run-checklist.md, Stage 0 item PC-1). On that PC: confirm a VISA "
    "backend exists (NI-VISA, Keysight IO Libraries, or Tektronix VISA), "
    "then `pip install pyvisa` and check "
    "`pyvisa.ResourceManager().list_resources()` lists the MSO46B. "
    "This Linux VM is for offline development and testing only; use "
    "fake_session.FakeSession for the offline test harness."
)


def open_resource_manager(pyvisa, backend=None):
    """Create a pyvisa ResourceManager without ever passing None.

    BUGFIX 2026-12-11 (S1 live crash, the project owner 2026-12-11 10:09):
    pyvisa 1.16.2 open_visa_library() runs
    specification.rsplit("@", 1) on its argument, so passing None
    raises AttributeError: 'NoneType' object has no attribute
    'rsplit'. None means "system default backend" and must be
    expressed as a bare ResourceManager() call, never as an argument.
    """
    if backend is None:
        return pyvisa.ResourceManager()
    return pyvisa.ResourceManager(backend)


def require_pyvisa():
    """Import pyvisa lazily; raise a guided error if it is absent."""
    try:
        import pyvisa
    except ImportError:
        raise RuntimeError(PYVISA_MISSING_MSG)
    return pyvisa


def timeout_for_bytes(n_bytes, base_s=5.0, per_mb_s=2.0):
    """Read timeout (s) scaled by expected transfer size.

    base_s covers command round-trips; per_mb_s budgets the bulk
    transfer. Coefficients are initial values from design §3.2 and
    must be re-measured on the real PC (Stage 1) and written into the
    capability file — do not treat them as instrument specs.
    """
    return base_s + (float(n_bytes) / 1e6) * per_mb_s


def parse_ieee488_block(data):
    """Parse one IEEE 488.2 definite-length binary block.

    Format: '#' <n_digits: 1 ASCII digit> <length: n_digits ASCII>
    <payload of length bytes>. Returns (payload_bytes, bytes_consumed).
    Raises ValueError on a malformed header or a truncated payload —
    never silently accept a partial CURVe? transfer.
    """
    if len(data) < 2 or data[0:1] != b"#":
        raise ValueError("not an IEEE 488.2 block: missing '#' header")
    n_digits = data[1] - 0x30
    if n_digits < 1 or n_digits > 9:
        raise ValueError("invalid IEEE 488.2 digit count %r" % n_digits)
    if len(data) < 2 + n_digits:
        raise ValueError("truncated IEEE 488.2 block header")
    length = int(data[2:2 + n_digits])
    start = 2 + n_digits
    if len(data) < start + length:
        raise ValueError(
            "truncated IEEE 488.2 block: header says %d bytes, got %d"
            % (length, len(data) - start))
    return data[start:start + length], start + length


def build_ieee488_block(payload):
    """Build an IEEE 488.2 definite-length block (test helper)."""
    length = str(len(payload))
    return b"#" + str(len(length)).encode() + length.encode() + payload


class LiveSession:
    """A VISA session to one oscilloscope.

    Usage (context manager guarantees cleanup, design §2.2 step 13):
        with LiveSession(resource) as s:
            s.write("*CLS")
            model = s.query("*IDN?")
    Any exception path still runs close(): ACQuire:STATE STOP is sent
    best-effort and the VISA session is closed.
    """

    def __init__(self, resource, timeout_ms=10000, visa_backend=None):
        self.resource = resource
        self.timeout_ms = timeout_ms
        self.visa_backend = visa_backend
        self._rm = None
        self._inst = None
        self.log = []  # [(direction, text)] — transcript for live_meta

    def __enter__(self):
        pyvisa = require_pyvisa()
        # Never pass visa_backend=None into ResourceManager (see
        # open_resource_manager): None means the system default.
        self._rm = open_resource_manager(pyvisa, self.visa_backend)
        self._inst = self._rm.open_resource(self.resource)
        self._inst.timeout = self.timeout_ms
        self._clear_stale_output_buffer()
        return self

    def _clear_stale_output_buffer(self):
        """Flush stale data from the VISA output buffer on connect
        (tm_devices DeviceManager practice,
        __clear_visa_output_buffer_and_get_idn): if the Status Byte
        MAV bit (0x10) is set, data from a previous session is
        sitting in the buffer and would corrupt the first *IDN?
        read. Best-effort only — any failure is logged and ignored;
        a clear must never break a connect.
        """
        try:
            if 0x10 & self._inst.read_stb():
                self.log.append(("!", "stale data in VISA output "
                                 "buffer on connect; clearing"))
            self._inst.clear()
        except Exception as e:
            self.log.append(("!", "output-buffer clear skipped: %s" % e))

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def close(self):
        if self._inst is not None:
            try:
                self._inst.write("ACQuire:STATE STOP")
            except Exception:
                pass
            try:
                self._inst.close()
            except Exception:
                pass
            self._inst = None
        if self._rm is not None:
            try:
                self._rm.close()
            except Exception:
                pass
            self._rm = None

    # -- primitives (all SCPI traffic passes through these three) ----
    def write(self, cmd):
        self.log.append((">", cmd))
        self._inst.write(cmd)

    def query(self, cmd):
        self.log.append((">", cmd + " ?"))
        resp = self._inst.query(cmd).strip()
        self.log.append(("<", resp))
        return resp

    def query_binary(self, cmd, timeout_s=None):
        """Send a binary query and read its response (CURVe? /
        FILESystem:READFile). Returns raw bytes including the IEEE
        488.2 header; use parse_ieee488_block().

        BUGFIX 2026-12-10 (found in proactive review before first live
        run): this method used to call read_raw() WITHOUT writing cmd
        first, so on the real instrument the query was never sent and
        read_raw() waited for a reply that never came (VISA timeout).
        Both live callers (waveform_fetch CURVe?, event_table
        FILESystem:READFile) depend on this method to send the query.
        The offline FakeSession dispatches on cmd and returns canned
        data, which is why all 47 offline tests passed with the bug.
        """
        self.log.append((">", cmd + " ? (binary)"))
        if timeout_s is not None:
            self._inst.timeout = int(timeout_s * 1000)
        try:
            self._inst.write(cmd)
            raw = self._inst.read_raw()
        finally:
            self._inst.timeout = self.timeout_ms
        self.log.append(("<", "<%d binary bytes>" % len(raw)))
        return raw

    # -- helpers ------------------------------------------------------
    def wait_opc(self, timeout_s=30.0):
        """Poll *OPC? until the instrument reports operation complete.

        The VISA timeout is raised for this query only: file saves
        (SAVe:WAVEform ALL, two ~1.25 MB WFM files at 625000 pts)
        can take longer than the 10 s default session timeout, and
        a timeout here would look like a failed save. The previous
        timeout is always restored.
        """
        self.log.append((">", "*OPC? ?"))
        if timeout_s is not None:
            self._inst.timeout = int(timeout_s * 1000)
        try:
            resp = self._inst.query("*OPC?").strip()
        finally:
            self._inst.timeout = self.timeout_ms
        self.log.append(("<", resp))
        return resp

    def drain_errors(self):
        """Read EVMsg? until the error queue is empty (4-5-6 manual p.607;
        this manual has NO SYSTem:ERRor). Returns [messages].

        The empty marker is the message text "No events to report"
        (see evmsg_is_empty); the real instrument answers the empty
        queue with code 1, not 0.
        """
        msgs = []
        for _ in range(100):
            m = self.query("EVMsg?")
            if not m or evmsg_is_empty(m):
                break
            msgs.append(m)
        return msgs

    def check_esr(self):
        """*ESR? error bits only (CME|EXE|DDE|QYE = 0x3C).

        Returns 0 when there is no error. An OPC-only value (bit 0,
        e.g. ESR=1) is benign and returns 0. Callers test
        ``if errs or esr:`` — with this masking, a non-zero result
        always means a real instrument error.
        """
        return esr_error_bits(self.query("*ESR?"))


def list_resources(visa_backend=None):
    """Enumerate VISA resources for the GUI dropdown (design §2.2 step 0)."""
    pyvisa = require_pyvisa()
    rm = open_resource_manager(pyvisa, visa_backend)
    try:
        return list(rm.list_resources())
    finally:
        rm.close()
