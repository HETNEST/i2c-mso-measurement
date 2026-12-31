#!/usr/bin/env python3
"""HiSLIP 2.0 plaintext client (v37.6, Maintainer 2026-12-30).

Why self-developed: Tektronix firmware 2.30.14 HiSLIP servers
reject protocol-version 1.0 clients ("invalid client protocol
version", live-verified on MSO58B 2026-12-30) even with
Encryption=CLIENT, and NI-VISA / pyvisa-py announce 1.0. This
client announces version (2,0) over plain sockets -- no VISA
library version dependency. It only works when the scope's
HiSLIP Encryption is Controlled by client; Mandatory (TLS-only)
servers refuse the plaintext handshake and the caller falls
back to VXI-11 explicitly. The GUI switch defaults OFF: LAN
stays on VXI-11 and HiSLIP is not probed until the user enables
"HiSLIP 2.0 (LAN)" (Maintainer ruling 2026-12-30).

Message format follows IVI-6.1 HiSLIP (header "HS" + type +
control + parameter + payload length), cross-checked against
the live MSO58B probe (hislip_v2_probe.py): Initialize (2,0) ->
InitializeResponse, AsyncInitialize -> AsyncInitializeResponse,
Data/DataEnd carry SCPI. Large replies (CURVe?) arrive as
Data...DataEnd chunks and are reassembled; outgoing payloads
are chunked at the negotiated AsyncMaxMsgSize.
"""
import socket
import struct

HEADER_FORMAT = "!2sBBIQ"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)
DEFAULT_PORT = 4880
DEFAULT_MAX_MSG_SIZE = 1 << 20

MSG = {
    "Initialize": 0, "InitializeResponse": 1, "FatalError": 2,
    "Error": 3, "AsyncLock": 4, "AsyncLockResponse": 5,
    "Data": 6, "DataEnd": 7, "DeviceClearComplete": 8,
    "DeviceClearAcknowledge": 9, "AsyncRemoteLocalControl": 10,
    "AsyncRemoteLocalResponse": 11, "Trigger": 12,
    "Interrupted": 13, "AsyncInterrupted": 14,
    "AsyncMaxMsgSize": 15, "AsyncMaxMsgSizeResponse": 16,
    "AsyncInitialize": 17, "AsyncInitializeResponse": 18,
    "AsyncDeviceClear": 19, "AsyncServiceRequest": 20,
    "AsyncStatusQuery": 21, "AsyncStatusResponse": 22,
    "AsyncDeviceClearAcknowledge": 23, "AsyncLockInfo": 24,
    "AsyncLockInfoResponse": 25,
}
MSG_NAME = {v: k for k, v in MSG.items()}


class HiSLIPError(RuntimeError):
    """HiSLIP transport/protocol failure (fallback-able)."""


def parse_hislip_resource(resource):
    """(host, port, sub_address) for a hislip VISA resource
    string like TCPIP0::10.0.0.1::hislip0::INSTR or
    TCPIP0::10.0.0.1::hislip0,4880::INSTR; None otherwise."""
    text = (resource or "").strip()
    upper = text.upper()
    if not upper.startswith("TCPIP") or "::HISLIP" not in upper:
        return None
    parts = text.split("::")
    # TCPIP0, host, hislip0[,port], INSTR (IPv6 host bracketed
    # contains ':' but not '::' inside brackets in practice for
    # the resources this program builds).
    if len(parts) < 3:
        return None
    host = parts[1].strip("[]")
    device = parts[2]
    sub, _, port = device.partition(",")
    try:
        port_i = int(port) if port else DEFAULT_PORT
    except ValueError:
        return None
    return host, port_i, (sub or "hislip0")


def _recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise HiSLIPError(
                "HiSLIP connection closed (%d/%d bytes)"
                % (len(buf), n))
        buf += chunk
    return bytes(buf)


def _send_msg(sock, msg_type, control, param, payload=b""):
    sock.sendall(struct.pack(HEADER_FORMAT, b"HS", MSG[msg_type],
                             control, param, len(payload))
                 + payload)


def _recv_msg(sock):
    header = _recv_exact(sock, HEADER_SIZE)
    prologue, msg_type, control, param, plen = struct.unpack(
        HEADER_FORMAT, header)
    if prologue != b"HS":
        raise HiSLIPError("HiSLIP protocol sync error: %r"
                          % (prologue,))
    payload = _recv_exact(sock, plen) if plen else b""
    return msg_type, control, param, payload


class HiSLIPSession:
    """LiveSession-compatible session over HiSLIP 2.0 plaintext.

    Same surface acquisition/gui use: write/query/query_binary/
    wait_opc/drain_errors/check_esr/close, .log, .resource,
    .connection_info. `sock_factory` is injectable for offline
    socket-pair tests.
    """

    def __init__(self, resource, timeout_ms=10000,
                 sock_factory=None):
        parsed = parse_hislip_resource(resource)
        if parsed is None:
            raise HiSLIPError("not a HiSLIP resource: %r"
                              % (resource,))
        self.resource = resource
        self.host, self.port, self.sub_address = parsed
        self.timeout_ms = timeout_ms
        self._sock_factory = sock_factory or (
            lambda host, port, timeout: socket.create_connection(
                (host, port), timeout=timeout))
        self._sync = None
        self._async = None
        self._message_id = 0xFFFFFF01
        self._max_msg_size = DEFAULT_MAX_MSG_SIZE
        self.session_id = None
        self.server_version = None
        self.log = []
        self.connection_info = None

    # -- connect -------------------------------------------------
    def __enter__(self):
        timeout = self.timeout_ms / 1000.0
        try:
            self._sync = self._sock_factory(
                self.host, self.port, timeout)
            self._sync.settimeout(timeout)
            sub = self.sub_address.encode("ascii")
            header = struct.pack("!2sBBBB2sQ", b"HS",
                                 MSG["Initialize"], 0, 2, 0,
                                 b"xx", len(sub))
            self._sync.sendall(header + sub)
            msg_type, control, param, payload = _recv_msg(
                self._sync)
            if msg_type != MSG["InitializeResponse"]:
                raise HiSLIPError(
                    "HiSLIP Initialize refused: %s %r (scope may "
                    "require TLS / Encryption=Mandatory)"
                    % (MSG_NAME.get(msg_type, msg_type), payload))
            self.server_version = param >> 16
            self.session_id = param & 0xFFFF
            self._async = self._sock_factory(
                self.host, self.port, timeout)
            self._async.settimeout(timeout)
            _send_msg(self._async, "AsyncInitialize", 0,
                      self.session_id)
            msg_type, control, param, payload = _recv_msg(
                self._async)
            if msg_type != MSG["AsyncInitializeResponse"]:
                raise HiSLIPError(
                    "HiSLIP AsyncInitialize refused: %s %r"
                    % (MSG_NAME.get(msg_type, msg_type), payload))
            self._negotiate_max_msg_size()
        except HiSLIPError:
            self._close_sockets()
            raise
        except OSError as e:
            self._close_sockets()
            raise HiSLIPError("HiSLIP connect failed: %s" % e)
        self.log.append(("!", "HiSLIP 2.0 plaintext session "
                              "(server version %#x)"
                         % (self.server_version or 0)))
        return self

    def _negotiate_max_msg_size(self):
        """AsyncMaxMsgSize: ask for 1 MiB, keep the server's
        answer as the outgoing chunk size. Best-effort: a
        refusal keeps the 1 MiB default."""
        try:
            _send_msg(self._async, "AsyncMaxMsgSize", 0, 0,
                      struct.pack("!Q", DEFAULT_MAX_MSG_SIZE))
            msg_type, _c, _p, payload = _recv_msg(self._async)
            if (msg_type == MSG["AsyncMaxMsgSizeResponse"]
                    and len(payload) == 8):
                size = struct.unpack("!Q", payload)[0]
                if size > 0:
                    self._max_msg_size = int(size)
        except (OSError, HiSLIPError) as e:
            self.log.append(("!", "AsyncMaxMsgSize skipped: %s"
                             % e))

    def _close_sockets(self):
        for sock in (self._sync, self._async):
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
        self._sync = self._async = None

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def close(self):
        if self._sync is not None:
            try:
                self.write("ACQuire:STATE STOP")
            except Exception:
                pass
        self._close_sockets()

    # -- primitives ----------------------------------------------
    def _next_id(self):
        mid = self._message_id
        self._message_id = (self._message_id + 2) & 0xFFFFFFFF
        return mid

    def write(self, cmd):
        self.log.append((">", cmd))
        self._send_data((cmd.rstrip("\n") + "\n").encode())

    def _send_data(self, payload):
        if self._sync is None:
            raise HiSLIPError("HiSLIP session is closed")
        mid = self._next_id()
        chunk = max(1024, self._max_msg_size)
        offset = 0
        while True:
            part = payload[offset:offset + chunk]
            offset += len(part)
            last = offset >= len(payload)
            _send_msg(self._sync,
                      "DataEnd" if last else "Data",
                      0, mid, part)
            if last:
                break

    def _read_data(self, timeout_s=None):
        """Reassemble Data...DataEnd into one reply payload."""
        if self._sync is None:
            raise HiSLIPError("HiSLIP session is closed")
        old = self._sync.gettimeout()
        if timeout_s is not None:
            self._sync.settimeout(timeout_s)
        try:
            buf = bytearray()
            while True:
                msg_type, control, param, payload = _recv_msg(
                    self._sync)
                if msg_type in (MSG["Data"], MSG["DataEnd"]):
                    buf += payload
                    if msg_type == MSG["DataEnd"]:
                        return bytes(buf)
                elif msg_type in (MSG["FatalError"],
                                  MSG["Error"]):
                    raise HiSLIPError(
                        "HiSLIP %s: %r"
                        % (MSG_NAME[msg_type], payload))
                else:
                    raise HiSLIPError(
                        "HiSLIP unexpected message %s while "
                        "reading reply"
                        % MSG_NAME.get(msg_type, msg_type))
        except socket.timeout:
            raise HiSLIPError("HiSLIP read timed out")
        finally:
            if timeout_s is not None:
                try:
                    self._sync.settimeout(old)
                except Exception:
                    pass

    def query(self, cmd):
        self.log.append((">", cmd + " ?"))
        self._send_data((cmd.rstrip("\n") + "\n").encode())
        resp = self._read_data().decode("ascii", "replace")
        resp = resp.strip()
        self.log.append(("<", resp))
        return resp

    def query_binary(self, cmd, timeout_s=None):
        """Binary query (CURVe?): reply may arrive in many
        Data chunks; reassembled bytes keep the IEEE 488.2
        header for parse_ieee488_block, same as LiveSession."""
        self.log.append((">", cmd + " ? (binary)"))
        self._send_data((cmd.rstrip("\n") + "\n").encode())
        raw = self._read_data(timeout_s=timeout_s)
        # Scope appends a newline after the block; VISA
        # read_raw returns it too and parsers tolerate it.
        self.log.append(("<", "<%d binary bytes>" % len(raw)))
        return raw

    # -- async channel helpers -----------------------------------
    def read_stb(self):
        """AsyncStatusQuery -> status byte (control code)."""
        if self._async is None:
            raise HiSLIPError("HiSLIP session is closed")
        _send_msg(self._async, "AsyncStatusQuery", 0,
                  self._next_id())
        msg_type, control, _p, payload = _recv_msg(self._async)
        if msg_type != MSG["AsyncStatusResponse"]:
            raise HiSLIPError(
                "HiSLIP status query refused: %s %r"
                % (MSG_NAME.get(msg_type, msg_type), payload))
        return control

    def clear(self):
        """Device clear via async channel (best-effort)."""
        if self._async is None:
            raise HiSLIPError("HiSLIP session is closed")
        _send_msg(self._async, "AsyncDeviceClear", 0, 0)
        msg_type, control, _p, _payload = _recv_msg(self._async)
        if msg_type != MSG["AsyncDeviceClearAcknowledge"]:
            raise HiSLIPError(
                "HiSLIP device clear refused: %s"
                % MSG_NAME.get(msg_type, msg_type))
        _send_msg(self._sync, "DeviceClearComplete", control, 0)
        return control

    # -- helpers (mirror LiveSession) ----------------------------
    def wait_opc(self, timeout_s=30.0):
        self.log.append((">", "*OPC? ?"))
        self._send_data(b"*OPC?\n")
        resp = self._read_data(
            timeout_s=timeout_s).decode(
                "ascii", "replace").strip()
        self.log.append(("<", resp))
        return resp

    def drain_errors(self):
        from live_session import evmsg_is_empty
        msgs = []
        for _ in range(100):
            m = self.query("EVMsg?")
            if not m or evmsg_is_empty(m):
                break
            msgs.append(m)
        return msgs

    def check_esr(self):
        from live_session import esr_error_bits
        return esr_error_bits(self.query("*ESR?"))


def probe_hislip(host, port=DEFAULT_PORT, timeout_s=1.0,
                 sock_factory=None):
    """*IDN? over HiSLIP 2.0 plaintext; returns IDN string.
    Raises HiSLIPError on any failure. Discovery uses this to
    judge LAN-HiSLIP reachability without a VISA library."""
    resource = "TCPIP0::%s::hislip0,%d::INSTR" % (host, port)
    sess = HiSLIPSession(resource,
                         timeout_ms=int(timeout_s * 1000),
                         sock_factory=sock_factory)
    sess.__enter__()
    try:
        return sess.query("*IDN?").strip()
    finally:
        sess._close_sockets()
