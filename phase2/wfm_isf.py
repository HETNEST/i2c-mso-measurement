#!/usr/bin/env python3
"""
Phase 2 offline formats (D-4, the project owner 2026-12-10 16:41: WFM/ISF included).

Findings (checked 2026-12-10):
  * The 4-5-6 Programmer Manual does NOT specify the .ISF/.WFM file
    formats. It only documents the save/recall commands:
    SAVe:WAVEform (p.1184) and RECAll:WAVEform <.ISF or .CSV file>.
    Format details are therefore NOT taken
    from the manual — they come from the public, third-party
    documented structure below, and must still be validated against
    a REAL sample file from the MSO46B before being treated as final.
  * .ISF (Tektronix Internal Save Format): an ASCII text header of
    semicolon-delimited KEY VALUE pairs — the scope's answer to
    :WFMPRE? as text — followed by a binary curve block
    ":CURVE #<n_digits><byte_count><data>". The header vocabulary is
    the SAME as WFMOutpre? (BYT_NR/BIT_NR/ENCDG/BN_FMT/BYT_OR/WFID/
    NR_PT/PT_FMT/XUNIT/XINCR/XZERO/PT_OFF/YUNIT/YMULT/YOFF/YZERO),
    in long form on older firmware and short form on newer firmware
    (BYT_N/BIT_N/ENC/BN_F/BYT_O/WFI/NR_P/PT_F/XUN/XIN/XZE/PT_O/YUN/
    YMU/YOF/YZE). Conversion is identical to the CURVe? path:
        volts[i] = YZERO + YMULT * (adc[i] - YOFF)
        t[i]     = XZERO + XINCR * (i - PT_OFF)     (PT_FMT "Y")
    PT_FMT "ENV" stores min/max pairs (NR_PT/2 samples).
    Sources: Tektronix FAQ "what format is an ISF file" (an ISF file
    is the scope's WAVFrm? answer); libsigrok isf.c; RigolWFM
    Tektronix ISF adapter docs.
  * .WFM is a DIFFERENT, older binary format (TDS6000/7000 era,
    magic "WFM#001" per the RigolWFM Tektronix WFM adapter). It is
    NOT the same as ISF. No .WFM sample from the MSO46B exists in
    this project, so the WFM reader below only DETECTS the format
    and refuses to parse it — parsing an unvalidated binary format
    would risk silently wrong voltages. Real-sample validation is a
    Stage 2 item (see run-report §D-4).

Reader contract — identical to load_tek_merged():
    read_isf(path) -> (t_seconds, volts)
One ISF file holds ONE channel; a two-channel capture is a pair of
files (CH1 SCL + CH2 SDA). Time-axis correspondence between the two
files is checked by the caller (same XINCR/XZERO/NR_PT).
"""
import numpy as np

from instrument import parse_wfmoutpre, binary_to_volts, build_time_axis

# Short-form header tags (newer firmware) -> long-form tags.
SHORT_TAGS = {"BYT_N": "BYT_NR", "BIT_N": "BIT_NR", "ENC": "ENCDG",
              "BN_F": "BN_FMT", "BYT_O": "BYT_OR", "WFI": "WFID",
              "NR_P": "NR_PT", "PT_F": "PT_FMT", "XUN": "XUNIT",
              "XIN": "XINCR", "XZE": "XZERO", "PT_O": "PT_OFF",
              "YUN": "YUNIT", "YMU": "YMULT", "YOF": "YOFF",
              "YZE": "YZERO"}


class UnsupportedFormatError(Exception):
    pass


def detect_format(path):
    """Identify an offline waveform file by its first bytes.

    Returns "isf", "wfm", "csv", or "unknown". CSV is detected by
    the TIME, header row (same rule as load_tek_merged). WFM is
    detected by the 8-byte version string at offset 2 — 2-byte
    endian marker, then ":WFM#001" / ":WFM#002" / ":WFM#003"
    (tm_data_types wfm.py check_style/read_datum reads the same
    two fields; verified on the TekHSI sample files test_sine.wfm
    and sine_1Mhz.wfm, both ":WFM#003" at offset 2). The earlier
    "WFM# at offset 0" check was wrong: real .wfm files never
    start with WFM# at offset 0.
    """
    with open(path, "rb") as f:
        head = f.read(4096)
    if len(head) >= 10 and head[2:7] == b":WFM#" and \
            head[7:10].isdigit():
        return "wfm"
    if b":CURVE #" in head or b":CURV #" in head:
        return "isf"
    try:
        text = head.decode("ascii", errors="strict")
    except UnicodeDecodeError:
        return "unknown"
    for line in text.splitlines():
        # Merged export (TIME,CH1,CH2) or single-channel export
        # (header block with a "Labels," row, load_tek_single).
        if line.startswith("TIME,") or line.startswith("Labels,"):
            return "csv"
    return "unknown"


def _normalize_preamble(raw_header_text):
    """Translate short-form tags to long-form, then parse with the
    shared WFMOutpre parser (same vocabulary, same conversion)."""
    text = raw_header_text
    for short, long_ in SHORT_TAGS.items():
        text = text.replace(short + " ", long_ + " ")
    return parse_wfmoutpre(text)


def read_isf(path):
    """Read one Tektronix ISF file -> (t_seconds, volts).

    Raises UnsupportedFormatError for PT_FMT ENV (min/max pairs need
    a different time axis) and for ASCII-encoded curve data — both
    are explicit non-silent failures, not guesses.
    """
    with open(path, "rb") as f:
        blob = f.read()
    for marker in (b":CURVE #", b":CURV #"):
        idx = blob.find(marker)
        if idx >= 0:
            break
    else:
        raise UnsupportedFormatError(
            "%s: no :CURVE # marker found — not an ISF file" % path)
    header_text = blob[:idx].decode("ascii", errors="replace")
    preamble = _normalize_preamble(header_text)
    if preamble.get("PT_FMT", "Y") == "ENV":
        raise UnsupportedFormatError(
            "%s: PT_FMT ENV (min/max pairs) is not supported yet" % path)
    if preamble["ENCDG"] != "BIN":
        raise UnsupportedFormatError(
            "%s: ENCDG %r is not binary; ASCII curve data is not "
            "supported" % (path, preamble["ENCDG"]))
    # Binary block: "#<n_digits><byte_count><data>" after the marker.
    rest = blob[idx + len(marker):]
    n_digits = rest[0] - 0x30
    if n_digits < 1 or n_digits > 9:
        raise UnsupportedFormatError(
            "%s: bad curve block digit count %r" % (path, n_digits))
    count = int(rest[1:1 + n_digits])
    data = rest[1 + n_digits:1 + n_digits + count]
    if len(data) != count:
        raise UnsupportedFormatError(
            "%s: curve block truncated (%d of %d bytes)"
            % (path, len(data), count))
    volts = binary_to_volts(data, preamble)
    t = build_time_axis(preamble)
    if len(volts) != preamble["NR_PT"]:
        raise UnsupportedFormatError(
            "%s: decoded %d points, header says NR_PT %d"
            % (path, len(volts), preamble["NR_PT"]))
    return t, volts


# Install hint for the project owner's PC. A plain
# `pip install tm-data-types==0.6.0` must NOT be used in the
# Phase 1 environment: the package metadata requires numpy>=2.0 /
# scipy>=1.13, so pip would upgrade the frozen Phase 1 pins
# (numpy 1.26.4 / scipy 1.11.4). The parser itself is verified to
# run on those pins (reference venv, run-report §14.1/§26), so the
# package is installed --no-deps and only its actual runtime
# imports are installed normally (numba 0.68 accepts numpy 1.26;
# pydantic/bidict/dateutil do not constrain numpy/scipy).
TM_DATA_TYPES_INSTALL_HINT = (
    "python -m pip install --no-deps tm-data-types==0.6.0 && "
    "python -m pip install \"bidict>=0.23.1,<0.24.0\" "
    "\"numba>=0.68.0,<0.69.0\" \"pydantic>=2.7,<3.0\" "
    "\"python-dateutil>=2.8,<3.0\" typing-extensions certifi "
    "(do NOT plain-install tm-data-types in the Phase 1 "
    "environment: its metadata would upgrade numpy/scipy past "
    "the frozen pins)")


def read_wfm(path):
    """Read one Tektronix .WFM file -> (t_seconds, volts).

    Implemented with tm_data_types 0.6.0 (tektronix/tm_data_types):
    read_analog_file() from tm_data_types.io_factory_methods (NOT
    the package top level — 0.6.0 exports only read_file there)
    parses WFM format versions 1 and 3
    (":WFM#001" / ":WFM#003") into an AnalogWaveform; the returned
    time axis is normalized_horizontal_values (seconds) and the
    voltages are normalized_vertical_values (volts). ISF is NOT
    covered by tm_data_types (its FileExtensions are csv/wfm/mat/
    wfmx only) — ISF stays with our own read_isf() above.

    VALIDATION GATE (unchanged from the earlier refusal): no real
    .WFM sample from the MSO46B exists in this project yet, so this
    parse is NOT validated against scope output. The code path is
    exercised in tests on the TekHSI sample file
    (examples/sample_waveforms/test_sine.wfm, WFM#003), which proves
    the parser runs — not that MSO46B-saved files decode correctly.
    Before treating WFM results as final: save the same capture as
    .WFM and .CSV from the MSO46B and compare the decoded arrays.
    Until then, callers must treat WFM input as unvalidated.
    """
    try:
        from tm_data_types.io_factory_methods import read_analog_file
        from tm_data_types import AnalogWaveform
    except ImportError as e:
        raise UnsupportedFormatError(
            "%s: WFM parsing needs tm_data_types (%s); install it "
            "with: %s" % (path, e, TM_DATA_TYPES_INSTALL_HINT))
    try:
        wfm = read_analog_file(path)
    except Exception as e:
        raise UnsupportedFormatError(
            "%s: tm_data_types cannot parse this WFM file: %s"
            % (path, e))
    if not isinstance(wfm, AnalogWaveform):
        raise UnsupportedFormatError(
            "%s: not an analog WFM file (got %s)"
            % (path, type(wfm).__name__))
    t = np.asarray(wfm.normalized_horizontal_values, dtype=float)
    volts = np.asarray(wfm.normalized_vertical_values, dtype=float)
    if len(t) == 0 or len(t) != len(volts):
        raise UnsupportedFormatError(
            "%s: decoded empty or inconsistent arrays" % path)
    if len(t) > 1 and not np.all(np.diff(t) > 0):
        raise UnsupportedFormatError(
            "%s: time axis is not strictly increasing" % path)
    return t, volts


def load_offline_pair(ch1_path, ch2_path):
    """Load a two-channel offline capture from ISF (or CSV) files.
    Returns (t, {1: scl, 2: sda}) — the same contract as
    load_tek_merged. Both files must share XINCR/XZERO/NR_PT."""
    import os
    import sys
    sys.path.insert(0, os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "phase1"))
    import i2c_phase1 as p1

    def _load_one(path):
        fmt = detect_format(path)
        if fmt == "isf":
            return read_isf(path)
        if fmt == "csv":
            return p1.load_tek_single(path)
        if fmt == "wfm":
            return read_wfm(path)
        raise UnsupportedFormatError(
            "%s: unrecognised offline format" % path)

    t1, scl = _load_one(ch1_path)
    t2, sda = _load_one(ch2_path)
    import os as _os2
    n1, n2 = _os2.path.basename(ch1_path), _os2.path.basename(ch2_path)
    if len(t1) != len(t2):
        raise UnsupportedFormatError(
            "CH1/CH2 點數不一致：%s 有 %d 點、%s 有 %d 點，"
            "請確認兩檔來自同一次擷取"
            % (n1, len(t1), n2, len(t2)))
    if len(t1) > 1:
        dt1 = float(np.median(np.diff(t1)))
        dt2 = float(np.median(np.diff(t2)))
        if abs(dt1 - dt2) > max(1e-15, dt1 * 1e-6):
            raise UnsupportedFormatError(
                "CH1/CH2 取樣間隔不一致：%s dt=%.4g s、%s dt=%.4g s，"
                "請確認兩檔來自同一次擷取" % (n1, dt1, n2, dt2))
        # Same-acquisition channel files should carry identical
        # axes; allow only float-representation noise (a tiny
        # fraction of one sample), never a real time shift.
        offset = float(t2[0] - t1[0])
        if abs(offset) > max(1e-12, dt1 * 1e-6) or \
                float(np.max(np.abs(t1 - t2))) > max(1e-12,
                                                     dt1 * 1e-6):
            raise UnsupportedFormatError(
                "CH1/CH2 時間軸起點不一致：%s 與 %s 相差 %.4g s，"
                "請確認兩檔來自同一次擷取" % (n1, n2, offset))
    return t1, {1: scl, 2: sda}


# ------------------------------------------------- offline import pairing
# the project owner 2026-12-14 17:29: CSV import accepts a merged all_wfm.csv
# OR separate ch1.csv/ch2.csv; WFM only had the separate-file
# route and the GUI did not wire it at all. A .WFM file is a
# SINGLE-channel format (tm_data_types read_analog_file returns
# one AnalogWaveform; the scope's SAVe:WAVEform ALL writes one
# file per channel, Temp_ch1.WFM/Temp_ch2.WFM) — there is no
# merged dual-channel .WFM equivalent of all_wfm.csv, so WFM
# (and ISF / single-channel CSV) import is pair-based: picking
# one file auto-pairs its counterpart in the same directory.
import os as _os
import re as _re

_CHANNEL_TOKEN = _re.compile(
    r"(?i)(?<![a-z0-9])ch(?:annel)?[-_ ]?([12])(?![0-9])")
_LINE_TOKEN = _re.compile(r"(?i)(?<![a-z0-9])(scl|sda)(?![a-z0-9])")


def channel_from_filename(path):
    """Channel implied by a filename: 1 (CH1/SCL), 2 (CH2/SDA),
    or None when the name says nothing — callers must ask the
    user then, never guess. Matches ch1/ch2, CH1, Temp_ch1,
    live_..._ch2, channel1, scl/sda tokens."""
    stem = _os.path.splitext(_os.path.basename(path))[0]
    m = _CHANNEL_TOKEN.search(stem)
    if m:
        return int(m.group(1))
    m = _LINE_TOKEN.search(stem)
    if m:
        return 1 if m.group(1).lower() == "scl" else 2
    return None


def _pair_basename_candidates(basename):
    """Counterpart basenames: swap the channel token 1<->2
    (ch1<->ch2, CH1<->CH2, scl<->sda), preserving the rest."""
    out = []
    m = _CHANNEL_TOKEN.search(basename)
    if m:
        other = "2" if m.group(1) == "1" else "1"
        out.append(basename[:m.start(1)] + other +
                   basename[m.end(1):])
    m = _LINE_TOKEN.search(basename)
    if m:
        word = m.group(1)
        other = "sda" if word.lower() == "scl" else "scl"
        if word.isupper():
            other = other.upper()
        elif word[:1].isupper():
            other = other.capitalize()
        out.append(basename[:m.start(1)] + other +
                   basename[m.end(1):])
    return out


def find_pair_candidate(path):
    """Same-directory counterpart of a single-channel file, or
    None. Case-insensitive (Windows filesystems; Temp_ch1.WFM
    pairs temp_ch2.wfm)."""
    directory = _os.path.dirname(_os.path.abspath(path))
    try:
        names = _os.listdir(directory)
    except OSError:
        return None
    by_lower = {n.lower(): n for n in names}
    for cand in _pair_basename_candidates(_os.path.basename(path)):
        hit = by_lower.get(cand.lower())
        if hit:
            return _os.path.join(directory, hit)
    return None


def csv_channel_count(path):
    """Channels in a Tek CSV: >=2 for a merged TIME,CH1,CH2
    export, 1 for a single-channel file, 0 if unrecognised."""
    # A merged export's header block also contains a "Labels,"
    # row BEFORE "TIME,CH1,CH2" — TIME wins, so scan the header
    # block fully before concluding single-channel.
    single = False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f):
                if i > 200:
                    break
                if line.startswith("TIME,"):
                    return max(0, len(line.strip().split(",")) - 1)
                if line.startswith("Labels,"):
                    single = True
    except OSError:
        return 0
    return 1 if single else 0


def resolve_offline_files(path):
    """Classify one picked offline file for GUI import.

    Returns a dict with status:
      merged               all-in-one CSV; files=[path]
      pair                 single-channel + auto-paired mate;
                           files=[ch1_path, ch2_path] (SCL, SDA)
      needs_pair           channel known, mate not in directory;
                           have_channel / missing_channel given
      needs_channel_confirm  filename carries no channel; the
                           GUI asks SCL or SDA, then re-resolves
                           with confirm_offline_pair()
    """
    fmt = detect_format(path)
    if fmt == "csv" and csv_channel_count(path) >= 2:
        return {"status": "merged", "files": [path], "format": fmt}
    if fmt == "unknown":
        raise UnsupportedFormatError(
            "%s: unrecognised offline format" % path)
    channel = channel_from_filename(path)
    if channel is None:
        return {"status": "needs_channel_confirm",
                "files": [path], "format": fmt}
    mate = find_pair_candidate(path)
    if mate is None:
        return {"status": "needs_pair", "files": [path],
                "format": fmt, "have_channel": channel,
                "missing_channel": 3 - channel}
    files = [path, mate] if channel == 1 else [mate, path]
    return {"status": "pair", "files": files, "format": fmt}


def confirm_offline_pair(path, channel):
    """Second step after the user confirms an unlabelled file is
    CH1/SCL (channel=1) or CH2/SDA (channel=2): pair by the same
    directory rule; needs_pair when no mate exists."""
    mate = find_pair_candidate(path)
    if mate is None:
        return {"status": "needs_pair", "files": [path],
                "have_channel": channel,
                "missing_channel": 3 - channel}
    files = [path, mate] if channel == 1 else [mate, path]
    return {"status": "pair", "files": files}


def load_offline_any(path, pair_path=None):
    """Load an offline capture: merged CSV alone, or a
    single-channel pair (pair_path = the other channel; order
    normalised by filename channel when both are labelled).
    Returns (t, {1: scl, 2: sda})."""
    if pair_path is None:
        resolved = resolve_offline_files(path)
        if resolved["status"] == "merged":
            import sys
            sys.path.insert(0, _os.path.join(
                _os.path.dirname(_os.path.abspath(__file__)),
                "..", "phase1"))
            import i2c_phase1 as p1
            return p1.load_tek_merged(path)
        if resolved["status"] == "pair":
            return load_offline_pair(*resolved["files"])
        if resolved["status"] == "needs_pair":
            raise UnsupportedFormatError(
                "找不到配對的 CH%d 檔案（%s 為 CH%d，單通道格式"
                "須成對匯入：CH1=SCL、CH2=SDA）"
                % (resolved["missing_channel"],
                   _os.path.basename(path),
                   resolved["have_channel"]))
        raise UnsupportedFormatError(
            "無法由檔名判定 %s 是 CH1(SCL) 或 CH2(SDA)，"
            "請確認通道後再匯入" % _os.path.basename(path))
    ch_a = channel_from_filename(path)
    ch_b = channel_from_filename(pair_path)
    if ch_a == 2 and ch_b == 1:
        path, pair_path = pair_path, path
    return load_offline_pair(path, pair_path)
