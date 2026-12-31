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

from i18n import t

# *ESR? error bits (IEEE 488.2): CME 0x20 | EXE 0x10 | DDE 0x08 |
# QYE 0x04. Bit 0 (OPC, operation complete) and bit 1 (RQC) are NOT
# errors — a plain "ESR != 0 means error" test is wrong.
ESR_ERROR_BITS = 0x3C


def evmsg_is_empty(msg):
    """True if an EVMsg? reply means the error queue is empty.

    Real-instrument finding (MSO46B FV 2.28.19, Maintainer on the Windows
    PC, 2026-12-10 17:52): the empty queue answers
    1,"No events to report - new events pending *ESR?" — the message
    TEXT is the empty marker, not the numeric code (the old test only
    recognised a reply starting with '0, "No events to report' and
    misread this as a queued error).
    """
    return msg is not None and "No events to report" in msg


# Informational system-event codes (Maintainer 2026-12-23, MDO34
# acceptance): the manual's System Event table (4-5-6 manual
# pp.1775-1776; 3 Series MDO manual Table 3-8, same codes) lists
# 400 Query event, 401 Power on (PON bit 7), 402 Operation
# complete (OPC bit 0), 403 User request (URQ bit 6), 405 Request
# control, 468 Knob/Keypad value changed and 472 Application
# variable changed with NO error bit. Those are information, not
# command failures, and must never fail a step. Deliberately NOT
# in this set, although they sit in the same table: 404 Power
# fail (annotated DDE bit 3) and 410/420/430/440 Query
# INTERRUPTED/UNTERMINATED/DEADLOCKED (annotated QYE bit 2) --
# the table itself marks them as errors. Command errors
# (100-171, CME), execution errors (200s/2000s, EXE), device
# errors (310-314, DDE) and execution warnings (528+, EXE) are
# likewise errors here: only the codes above are filtered, an
# unparseable message counts as an error, and nothing else is
# swallowed. 0/1 are the "No events to report" empty markers.
INFO_EVENT_CODES = frozenset(
    (0, 1, 400, 401, 402, 403, 405, 468, 472))


def evmsg_code(msg):
    """Numeric event code of an EVMsg? reply, or None."""
    try:
        return int(str(msg).split(",", 1)[0].strip())
    except (TypeError, ValueError):
        return None


def evmsg_is_info(msg):
    """True for informational system events (see INFO_EVENT_CODES)
    and the empty-queue markers; False for every error code and
    for unparseable text."""
    if evmsg_is_empty(msg):
        return True
    return evmsg_code(msg) in INFO_EVENT_CODES


def split_event_messages(msgs):
    """(info, errors) partition of drained EVMsg? messages."""
    info, errors = [], []
    for m in msgs or []:
        (info if evmsg_is_info(m) else errors).append(m)
    return info, errors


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

    BUGFIX 2026-12-11 (S1 live crash, Maintainer 2026-12-11 10:09):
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
        # Set by connect_with_fallback: actual path/protocol and
        # any fallback reason, for live_meta["connection"].
        self.connection_info = None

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


# ------------------------------------------------------------------
# HiSLIP backend support + HiSLIP-first connect with explicit
# fallback (Maintainer 2026-12-23, HiSLIP batch).
#
# Backend facts (verified 2026-12-23 against vendor/package docs):
#   * NI-VISA: HiSLIP supported since 5.1 (NI-VISA readme "Added
#     support for HiSLIP" under 5.1; NI KnowledgeBase article
#     "Does NI-VISA Supports HiSLIP Protocol?", updated
#     2026-08-04: "NI-VISA 5.1 or above does support HiSLIP
#     protocol" and "As of today, NI-VISA does not support
#     HiSLIP version 2.0"). So the system-default IVI backend on
#     Maintainer' PC does HiSLIP 1.x plaintext, never 2.0 TLS/auth.
#   * pyvisa-py (@py): ships its own HiSLIP implementation
#     (pyvisa_py/protocols/hislip.py, TCPIPInstrHiSLIP dispatched
#     on the hislip0 device name; PyPI project page lists
#     zeroconf as the optional dependency "for HiSLIP and VICP
#     devices discovery" -- discovery only, a manually given
#     hislip0 resource needs no zeroconf).
#   * This application implements HiSLIP 1.0 plaintext only;
#     HiSLIP 2.0 TLS/authentication is a known limitation
#     (README). A scope set to secure-only HiSLIP will fail the
#     HiSLIP leg and fall back (LAN target) or error (explicit
#     LAN-HiSLIP choice) -- with the reason shown, never silently.
# ------------------------------------------------------------------

def hislip_backend_support(backend=None):
    """What is known about HiSLIP on a PyVISA backend.

    Returns {backend, supported, note}: supported True only
    where the backend itself is known to implement HiSLIP
    (pyvisa-py); None where it depends on the installed vendor
    library/version (system default / @ivi / @ni -- NI-VISA
    >= 5.1 does, older or other-vendor libraries must be
    checked). Never claims support that was not verified.
    """
    name = (backend or "").strip()
    if name == "@py" or name.startswith("@py"):
        return {"backend": backend, "supported": True,
                "note": t('live_session.pyvisa_py_has_a_built_in_hislip')}
    if name in ("", "@ivi", "@ni"):
        return {"backend": backend, "supported": None,
                "note": t('live_session.depends_on_the_installed_visa_library_ni')}
    return {"backend": backend, "supported": None,
            "note": t('live_session.hislip_support_of_unknown_backend_r_is') % name}


HISLIP_FAILURE_HINT = (
    "HiSLIP 1.0（明文）連不上（VI_ERROR_INP_PROT_VIOL 常為"
    "儀器只接受 TLS）：請以 VXI-11 session（TCPIP0::<IP>::"
    "inst0::INSTR）查詢 HISLip:ENABle?、HISLip:ENCRyption?、"
    "HISLip:PORT? 判讀——ENCRyption 為 MANDatory 時只接受 "
    "HiSLIP 2.0 TLS，NI-VISA 不支援、程式端無解，須在儀器端"
    "改為 CLIEnt（會降低 LAN 安全，由用戶決定，程式不自動"
    "更改）；ENABle 為 OFF 時設 HISLip:ENABle ON 後重試；"
    "PORT 非 4880 時記下實際埠號回報。另確認 VISA 後端支援 "
    "HiSLIP（NI-VISA 5.1 以上，或 pyvisa-py @py）、TCP 4880 "
    "未被防火牆擋下；fallback VXI-11 可照常量測")


def hislip_failure_hint():
    """Short fallback line (v37.6, Maintainer 2026-12-30): the long
    diagnostic checklist crowded the settings page; status
    surfaces keep one short sentence, detail stays in the
    attempt error / fix note."""
    return t('gui_app.hislip_fallback_short')


def _resource_protocol(resource):
    """Protocol label without importing discovery (circular):
    hislip device name -> HiSLIP, other TCPIP INSTR -> VXI-11,
    SOCKET/USB/... by prefix."""
    text = resource or ""
    upper = text.upper()
    if upper.startswith("TCPIP"):
        if upper.endswith("::SOCKET"):
            return "SOCKET"
        if "::HISLIP" in upper:
            return "HiSLIP"
        return "VXI-11"
    head = upper.split("::", 1)[0]
    return head.rstrip("0123456789") or "other"


def _resource_interface(resource):
    proto = _resource_protocol(resource)
    if proto == "HiSLIP":
        return "LAN-HiSLIP"
    if proto in ("VXI-11", "SOCKET"):
        return "LAN"
    return proto


class ConnectError(RuntimeError):
    """All connect candidates failed; carries the attempt log."""

    def __init__(self, message, attempts):
        super().__init__(message)
        self.attempts = attempts


def connect_with_fallback(candidates, explicit=False,
                          visa_backend=None, session_factory=None,
                          timeout_ms=10000, hislip_expected=None):
    """Open the first candidate that answers *IDN?.

    candidates: ordered resource strings (HiSLIP first for a
    LAN target -- discovery.connect_candidates builds the
    list). explicit=True means the user picked a specific
    interface: only the first candidate is tried, no path
    switching. Every attempt is recorded; a fallback (a later
    candidate succeeding after an earlier failure) is reported
    in the returned info dict -- callers MUST surface it
    (GUI status line / log / live_meta["connection"]), it is
    never silent.

    session_factory(resource) -> session with __enter__/query/
    close (default LiveSession); injectable for fake tests.
    Returns (session, idn, info) with the session left OPEN
    and info attached as session.connection_info. Raises
    ConnectError listing every attempt when all fail.
    hislip_expected=False (known model without HiSLIP, v33)
    suppresses the HiSLIP diagnostic hint even if a HiSLIP
    candidate is somehow attempted; None/True keep it.
    """
    if not candidates:
        raise ConnectError("no connect candidates", [])
    todo = list(candidates[:1] if explicit else candidates)
    if session_factory is None:
        def session_factory(resource):
            # v37.6: HiSLIP leg uses the self-developed
            # HiSLIP 2.0 plaintext client (firmware 2.30.14
            # rejects 1.0 clients); other paths stay VISA.
            if _resource_protocol(resource) == "HiSLIP":
                from hislip_client import HiSLIPSession
                return HiSLIPSession(resource,
                                     timeout_ms=timeout_ms)
            return LiveSession(resource, timeout_ms=timeout_ms,
                               visa_backend=visa_backend)
    attempts = []
    for resource in todo:
        sess = session_factory(resource)
        try:
            sess.__enter__()
            idn = sess.query("*IDN?").strip()
            # Drain stale events at connect (Maintainer 2026-12-23):
            # a previous session's queue must not fail the next
            # measurement. Best-effort, same as the GUI path.
            try:
                sess.drain_errors()
                sess.check_esr()
            except Exception:
                pass
        except Exception as e:
            try:
                sess.close()
            except Exception:
                pass
            error = "%s: %s" % (type(e).__name__, e)
            if (_resource_protocol(resource) == "HiSLIP"
                    and hislip_expected is not False):
                error += " | " + hislip_failure_hint()
            error = error[:300]
            attempts.append({"resource": resource,
                             "protocol": _resource_protocol(resource),
                             "interface": _resource_interface(resource),
                             "ok": False, "error": error})
            continue
        attempts.append({"resource": resource,
                         "protocol": _resource_protocol(resource),
                         "interface": _resource_interface(resource),
                         "ok": True, "error": None})
        failed = [a for a in attempts if not a["ok"]]
        info = {
            "requested_resource": candidates[0],
            "actual_resource": resource,
            "protocol": _resource_protocol(resource),
            "interface": _resource_interface(resource),
            "explicit": bool(explicit),
            "fallback": bool(failed),
            "fallback_reason": (
                "; ".join("%s (%s) failed: %s"
                          % (a["protocol"], a["resource"],
                             a["error"]) for a in failed)
                if failed else None),
            "attempts": attempts,
            "backend": visa_backend,
            "hislip_backend": hislip_backend_support(visa_backend),
        }
        sess.connection_info = info
        if hasattr(sess, "log"):
            sess.log.append(
                ("!", "connected via %s (%s)%s"
                 % (info["protocol"], resource,
                    "; FALLBACK: " + info["fallback_reason"]
                    if failed else "")))
        return sess, idn, info
    detail = "; ".join(
        "%s (%s): %s" % (a["protocol"], a["resource"], a["error"])
        for a in attempts)
    raise ConnectError(
        t('live_session.connection_failed_s_s')
        % (detail,
           t('live_session.this_interface_was_explicitly_selected_so_no') if explicit else ""),
        attempts)
