#!/usr/bin/env python3
"""
Phase 2 TekHSI high-speed waveform fetch (OPTIONAL path, default OFF).

TekHSI 1.3.0 (tektronix/TekHSI) moves waveforms from the scope over
gRPC (High Speed Interface) instead of VISA CURVe?. It is an
ALTERNATIVE fetch path, never the only one:

  * Supported models only: TekHSI lists 4 Series B / 5 / 5B / 5 LP /
    6 / 6B / 6 LPD MSO. Our MSO46B is a 4 Series B MSO, so it is
    supported (the project owner 2026-12-10 22:50). DPO1 / MSO2 / MDO3 are NOT
    supported (the project owner 2026-12-10 22:51) and must always use CURVe?.
  * The gate is data-driven: capability.model_entry()
    ["has_hs_interface"] (MSO46B True, MSO24 False). Unknown models
    are refused by CapabilityProfile.identify() before this is
    reached, so no new model list is hard-coded here.
  * Default fetch remains VISA CURVe? (waveform_fetch.py). HSI is
    enabled only with an explicit opt-in (run_live.py --hsi) on a
    supported model. A runtime HSI failure degrades to CURVe? with a
    log entry — it never fails the run (design §1.4 degradation).

Output contract — IDENTICAL to waveform_fetch.fetch_both_channels():
    (t_seconds, {1: scl_volts, 2: sda_volts}, preambles, warnings)
so the Phase 1 engine (measure()) is untouched. Time-axis note:
TekHSI AnalogWaveform.normalized_horizontal_values starts at 0
(first sample); the CURVe? path starts at XZERO (trigger-relative).
Only relative intervals enter the measurement, so this origin shift
is harmless, but it is recorded in live_meta["fetch_path"] and in
the preamble dicts (XZERO=0.0, SOURCE="tekhsi").

Instrument-side setup (4-5-6 Programmer Manual pp.662-663):
HSInterface must be enabled on the scope before the gRPC channel
opens: HSInterface:STATe 1 (default port 5000,
HSInterface:PORT). Encryption is ON by default
(HSInterface:ENCryption:ENABled 1); TekHSI negotiates TLS with a
trust-on-first-use credential store
(%APPDATA%\\tektronix\\credentials.ini on Windows). Plaintext
gRPC (legacy mode) is used only when no credentials are supplied
and the instrument accepts it — do NOT disable instrument
encryption to force plaintext.

Live-validation note (Stage 4, Windows PC): access_stopped_data()
calls force_sequence() before waiting for data. On a stopped scope
this is the documented TekHSI pattern for reading the stopped
acquisition, but it must be confirmed live that it returns the
just-acquired single-sequence capture and does not re-trigger a
new acquisition. Until that is confirmed, HSI stays opt-in.
"""
import numpy as np

from waveform_fetch import VOLTAGE_WARN_LO, VOLTAGE_WARN_HI

HSI_DEFAULT_PORT = 5000  # manual p.662 HSInterface:PORT default

# TekHSI series support (README device-support table, TekHSI 1.3.0).
# Kept as documentation only — the runtime gate is
# capability.model_entry()["has_hs_interface"], not this tuple.
HSI_SUPPORTED_SERIES = (
    "4 Series B MSO", "5 Series MSO", "5 Series B MSO",
    "5 Series MSO (LP)", "6 Series MSO", "6 Series B MSO",
    "6 Series LPD",
)
HSI_UNSUPPORTED_SERIES = ("DPO 1 Series", "MSO 2 Series", "MDO 3 Series")


class HSIUnavailableError(Exception):
    """HSI cannot be used here (unsupported model, no LAN host, or
    the tekhsi package is not installed). The caller degrades to
    CURVe? — this is not a measurement failure."""


def host_from_resource(resource):
    """Extract the LAN host from a VISA resource string.

    TCPIP::192.0.2.10::INSTR -> "192.0.2.10".
    TCPIP0::192.0.2.10::inst0::INSTR -> "192.0.2.10".
    Anything else (e.g. a USB resource) -> None: HSI needs LAN.
    """
    if not resource:
        return None
    parts = resource.split("::")
    if len(parts) >= 2 and parts[0].upper().startswith("TCPIP"):
        host = parts[1].strip()
        return host or None
    return None


def hsi_supported(capability):
    """True when this instrument may use the HSI fetch path.

    capability must already be identified (step 1). The decision is
    the static model table, not a live probe: MSO46B True, MSO24
    False. DPO1 / MDO3 are not in the model table at all, so they are
    refused earlier by identify().
    """
    try:
        return bool(capability.model_entry()["has_hs_interface"])
    except Exception:
        return False


def require_tekhsi():
    """Import tekhsi lazily; raise a guided error if it is absent.

    tekhsi is installed ONLY on the Windows deployment PC
    (pip install tekhsi==1.3.0), never required on this Linux VM.
    Offline tests use a FakeTekHSI stub, never this import.
    """
    try:
        import tekhsi  # noqa: F401
        from tekhsi import TekHSIConnect  # noqa: F401
    except ImportError:
        raise HSIUnavailableError(
            "tekhsi is not installed. On the Windows deployment PC: "
            "`pip install tekhsi==1.3.0` (with tm-data-types==0.6.0). "
            "Without it, waveform fetch uses VISA CURVe? instead.")
    return TekHSIConnect


def connect_hsi(host, port=HSI_DEFAULT_PORT, symbols=("ch1", "ch2"),
                **security_options):
    """Open a TekHSIConnect to host:port for the given symbols.

    Returns the connection (context manager). Caller owns closing.
    Security options pass through to TekHSIConnect (credentials /
    credential_store / on_trust_prompt / require_tls); with none
    given, TekHSI uses legacy plaintext gRPC — see the module
    docstring about instrument-side encryption before relying on it.
    """
    TekHSIConnect = require_tekhsi()
    return TekHSIConnect("%s:%d" % (host, port), list(symbols),
                         **security_options)


def _analog_to_arrays(waveform, name):
    """AnalogWaveform -> (t_seconds, volts). Raises ValueError on
    empty or inconsistent data — a bad array must never reach the
    engine (same rule as waveform_fetch)."""
    t = np.asarray(waveform.normalized_horizontal_values, dtype=float)
    v = np.asarray(waveform.normalized_vertical_values, dtype=float)
    if len(t) == 0 or len(v) == 0:
        raise ValueError("TekHSI %s: empty waveform" % name)
    if len(t) != len(v):
        raise ValueError(
            "TekHSI %s: time axis length %d != voltage length %d"
            % (name, len(t), len(v)))
    if len(t) > 1 and not np.all(np.diff(t) > 0):
        raise ValueError("TekHSI %s: time axis is not strictly "
                         "increasing" % name)
    return t, v


def _preamble_for(waveform, n):
    """Minimal preamble dict for an HSI waveform, shaped like the
    WFMOutpre dict the CURVe? path returns (only the fields the
    fetch validation and live_meta use)."""
    dt = 0.0
    try:
        dt = float(waveform.x_axis_spacing)
    except Exception:
        pass
    return {"NR_PT": int(n), "XINCR": dt, "XZERO": 0.0,
            "SOURCE": "tekhsi",
            "SOURCE_NAME": getattr(waveform, "source_name", None)}


def fetch_both_channels_hsi(hsi, samplerate_hz=None):
    """Fetch CH1 (SCL) then CH2 (SDA) via a TekHSI connection.

    hsi: a TekHSIConnect, or any object with access_stopped_data()
    (context manager) and get_data("ch1"/"ch2") returning an
    AnalogWaveform-like object (normalized_horizontal_values /
    normalized_vertical_values). The duck-typed interface is what
    lets offline tests use FakeTekHSI.

    The scope must already be stopped after a single acquisition
    (Stage 1 step 8); access_stopped_data() is the documented
    TekHSI pattern for reading a stopped scope.
    Returns (t, {1: scl, 2: sda}, preambles, warnings) — the same
    contract as waveform_fetch.fetch_both_channels.
    """
    with hsi.access_stopped_data():
        w1 = hsi.get_data("ch1")
        w2 = hsi.get_data("ch2")
    if w1 is None or w2 is None:
        raise ValueError("TekHSI: ch1/ch2 waveform not available "
                         "(check the symbols list)")
    t1, scl = _analog_to_arrays(w1, "ch1")
    t2, sda = _analog_to_arrays(w2, "ch2")
    if not np.array_equal(t1, t2):
        raise ValueError("TekHSI: CH1 and CH2 time axes differ")
    warnings = []
    for volts, name in ((scl, "ch1"), (sda, "ch2")):
        vmin, vmax = float(np.min(volts)), float(np.max(volts))
        if vmin < VOLTAGE_WARN_LO or vmax > VOLTAGE_WARN_HI:
            warnings.append(
                "TekHSI %s voltage range %.2f..%.2f V is outside the "
                "expected I2C range (%.1f..%.1f V); check probe / "
                "coupling / VDD"
                % (name, vmin, vmax, VOLTAGE_WARN_LO, VOLTAGE_WARN_HI))
    if samplerate_hz:
        dt = float(np.median(np.diff(t1))) if len(t1) > 1 else 0.0
        expected_dt = 1.0 / samplerate_hz
        if dt and abs(dt - expected_dt) / expected_dt > 0.01:
            raise ValueError(
                "TekHSI XINCR %.3e s disagrees with "
                "HORizontal:SAMPLERate? %.3e Sa/s"
                % (dt, samplerate_hz))
    pre = {1: _preamble_for(w1, len(t1)),
           2: _preamble_for(w2, len(t2))}
    return t1, {1: scl, 2: sda}, pre, warnings
