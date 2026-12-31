#!/usr/bin/env python3
"""Centralised UI strings (v34, Maintainer 2026-12-23): Traditional
Chinese / English language switch for the GUI and the HTML report.

Every user-facing string lives here as key -> {"zh": ..., "en": ...};
call sites use t("key") and never branch on the language themselves
(no scattered bilingual ifs). Technical terms (I2C item names, SCPI,
Pass/Fail, model names) stay English in both languages. CSV fields
are NOT translated (result/decode CSV columns and the custom-spec
Parameter marking are unchanged in both languages).

Boundaries (what is deliberately not in this table):
  * Comments, docstrings and internal log/execution-record detail
    (acquisition step detail, live_meta notes) -- English technical
    diagnostics, not customer presentation. The HTML report already
    filters those to plain-language step names (translated here).
  * Measurement-core data: phase1 registry presentation copy
    (na prompts, exclusion-note templates, report notes) is frozen
    with the spec; it is translated at the presentation boundary
    (gui_model / html_report) via translate_text(), whose table
    entries are the "registry.*" keys below. The registry JSON and
    the measurement core are untouched.
  * Identity constants that double as display labels
    (spec_profiles.ORIGINAL_LABEL, gui_model.TRIGGER_CONDITIONS /
    CHANNEL_BANDWIDTHS labels, html_report.ATTACHED_* , capability.SUPPORTED_SUMMARY,
    live_session.HISLIP_FAILURE_HINT) keep their zh value as the
    stable identity; display code translates them with
    translate_text() or a dynamic accessor, so a language switch
    never breaks a comparison or a stored value.
  * User data (custom spec names, file names, customer/DUT fields)
    is shown as entered in both languages.

Default language is zh (existing users); the GUI persists the
choice in settings.json ("language") and applies it at startup.
"""
import re

LANGUAGES = ("zh", "en")
_current = "zh"


def get_language():
    return _current


def set_language(lang):
    """Set the active language ("zh" | "en"); returns it.
    Unknown values fall back to zh (never a half-translated UI)."""
    global _current
    _current = lang if lang in LANGUAGES else "zh"
    return _current


def html_lang():
    """Value for <html lang=...> in the active language."""
    return "zh-Hant" if _current == "zh" else "en"


def t(key):
    """User-facing string for key in the active language.
    %-templates keep their placeholders; callers format as before:
    t("gui_app.connected") % model. A missing key is a loud
    KeyError -- a silent fallback would ship untranslated text."""
    return STRINGS[key][_current]


def all_strings(lang=None):
    """Every string in one language (scan tests)."""
    lang = lang or _current
    return [entry[lang] for entry in STRINGS.values()]


# ------------------------------------------------------- translate_text
# Presentation-boundary translation for strings that arrive as data
# (registry copy, identity constants, composed status lines built
# before a language switch). Exact match first, then %-/{name}
# template match (captured values carried over), then a longest-
# first fragment pass for composed lines. Unknown text (user data,
# English technical diagnostics) passes through unchanged.
_PLACEHOLDER_RE = re.compile(
    r"%[#0\- +]*\d*(?:\.\d+)?[diouxXeEfFgGcrsa%]|\{[A-Za-z_][A-Za-z0-9_]*\}")


def _template_regex(template):
    parts = []
    names = []
    pos = 0
    for m in _PLACEHOLDER_RE.finditer(template):
        parts.append(re.escape(template[pos:m.start()]))
        if m.group(0) == "%%":
            parts.append("%")
        else:
            parts.append("(.+?)")
            names.append(m.group(0))
        pos = m.end()
    parts.append(re.escape(template[pos:]))
    return re.compile("^" + "".join(parts) + "$", re.DOTALL), names


def _render(template, captures, names):
    by_name = {}
    ordered = []
    for name, value in zip(names, captures):
        ordered.append(value)
        if name.startswith("{"):
            by_name[name[1:-1]] = value
    out = []
    pos = 0
    idx = 0
    for m in _PLACEHOLDER_RE.finditer(template):
        out.append(template[pos:m.start()])
        token = m.group(0)
        if token == "%%":
            out.append("%")
        elif token.startswith("{"):
            out.append(by_name.get(token[1:-1], token))
        else:
            out.append(ordered[idx] if idx < len(ordered) else token)
            idx += 1
        pos = m.end()
    out.append(template[pos:])
    return "".join(out)


_INDEX = None


def _index():
    global _INDEX
    if _INDEX is None:
        exact = {"zh": {}, "en": {}}
        templates = {"zh": [], "en": []}
        fragments = {"zh": [], "en": []}
        for key, entry in STRINGS.items():
            if key.startswith(("fmt.", "sep.")):
                continue  # format helpers, not display templates
            for lang in LANGUAGES:
                text = entry[lang]
                exact[lang].setdefault(text, entry)
                if _PLACEHOLDER_RE.search(text.replace("%%", "")):
                    templates[lang].append((text, entry))
                elif len(text) >= 4:
                    # Short labels translate by exact match only;
                    # fragment-replacing them inside longer zh
                    # phrases would mangle the line.
                    fragments[lang].append((text, entry))
        for lang in LANGUAGES:
            # Longest first: specific templates/fragments win.
            templates[lang].sort(key=lambda p: -len(p[0]))
            fragments[lang].sort(key=lambda p: -len(p[0]))
        _INDEX = (exact, templates, fragments)
    return _INDEX


_SEPARATORS_ZH_EN = (("；", "; "), ("、", ", "), ("：", ": "),
                     ("（", " ("), ("）", ")"), ("／", "/"),
                     ("，", ", "), ("。", ". "), ("「", '"'),
                     ("」", '"'), ("＊", "*"), ("　", " "))


def translate_text(text, lang=None):
    """Translate a data-carried display string into lang (default:
    active). See module docstring for the boundary rules."""
    if not text or not isinstance(text, str):
        return text
    lang = lang or _current
    src = "en" if lang == "zh" else "zh"
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", text))
    if lang == "zh" and has_cjk:
        return text  # already Chinese; never fragment-rewrite it
    if src == "zh" and not has_cjk:
        # Nothing to translate into English (separators alone in an
        # otherwise English line are handled by the fragment pass
        # only when CJK is present, so user data stays untouched).
        if not any(sep in text for sep, _ in _SEPARATORS_ZH_EN):
            return text
    exact, templates, fragments = _index()
    entry = exact[src].get(text)
    if entry is not None:
        return entry[lang]
    for template, entry in templates[src]:
        regex, names = _template_regex(template)
        m = regex.match(text)
        if m:
            rendered = _render(entry[lang], m.groups(), names)
            if lang == "en" and re.search(r"[\u4e00-\u9fff]",
                                           rendered):
                # Captured values may themselves be composed zh
                # display text (status lines); clean them too.
                rendered = _fragment_pass(rendered, fragments)
            return rendered
    if lang == "en":
        # Composed line: a template message plus a suffix
        # ("<manual-IP message>; selected ..."). Match the
        # template as a prefix ending at a separator, translate
        # the remainder recursively.
        for template, entry in templates[src]:
            regex, names = _template_regex(template)
            prefix = re.compile(regex.pattern[:-1]
                                + r"(?=；|\n| ·)", re.DOTALL)
            m = prefix.match(text)
            if m and m.end() < len(text):
                rendered = _render(entry[lang], m.groups(), names)
                if re.search(r"[\u4e00-\u9fff]", rendered):
                    rendered = _fragment_pass(rendered, fragments)
                return rendered + translate_text(text[m.end():],
                                                 lang=lang)
    if lang == "zh":
        return text  # fragment pass is zh->en only (see above)
    return _fragment_pass(text, fragments)


def _fragment_pass(text, fragments):
    out = text
    for fragment, entry in fragments["zh"]:
        if fragment in out:
            out = out.replace(fragment, entry["en"])
    for sep, repl in _SEPARATORS_ZH_EN:
        out = out.replace(sep, repl)
    return out


STRINGS = {

    'live_session.hislip_1_0_plaintext_could_not_connect': {"zh": 'HiSLIP 1.0（明文）連不上（VI_ERROR_INP_PROT_VIOL 常為儀器只接受 TLS）：請以 VXI-11 session（TCPIP0::<IP>::inst0::INSTR）查詢 HISLip:ENABle?、HISLip:ENCRyption?、HISLip:PORT? 判讀——ENCRyption 為 MANDatory 時只接受 HiSLIP 2.0 TLS，NI-VISA 不支援、程式端無解，須在儀器端改為 CLIEnt（會降低 LAN 安全，由用戶決定，程式不自動更改）；ENABle 為 OFF 時設 HISLip:ENABle ON 後重試；PORT 非 4880 時記下實際埠號回報。另確認 VISA 後端支援 HiSLIP（NI-VISA 5.1 以上，或 pyvisa-py @py）、TCP 4880 未被防火牆擋下；fallback VXI-11 可照常量測', "en": 'HiSLIP 1.0 (plaintext) could not connect (VI_ERROR_INP_PROT_VIOL usually means the instrument accepts TLS only): query HISLip:ENABle?, HISLip:ENCRyption? and HISLip:PORT? over a VXI-11 session (TCPIP0::<IP>::inst0::INSTR) to diagnose -- ENCRyption MANDatory accepts HiSLIP 2.0 TLS only, which NI-VISA does not support and cannot be fixed in this software; it must be changed to CLIEnt on the instrument (this lowers LAN security; the user decides, the software never changes it automatically); if ENABle is OFF, set HISLip:ENABle ON and retry; if PORT is not 4880, note the actual port and report it. Also confirm the VISA backend supports HiSLIP (NI-VISA 5.1 or later, or pyvisa-py @py) and that TCP 4880 is not blocked by a firewall; measurement can continue over the VXI-11 fallback'},
    'live_session.pyvisa_py_has_a_built_in_hislip': {"zh": 'pyvisa-py 內建 HiSLIP 1.x 實作（zeroconf 僅影響 HiSLIP 探索，手動 hislip0 連線不需要）；不支援 HiSLIP 2.0 TLS／認證', "en": 'pyvisa-py has a built-in HiSLIP 1.x implementation (zeroconf only affects HiSLIP discovery; a manual hislip0 connection does not need it); HiSLIP 2.0 TLS/authentication is not supported'},
    'live_session.depends_on_the_installed_visa_library_ni': {"zh": '取決於已安裝的 VISA 函式庫：NI-VISA 5.1 以上支援 HiSLIP 1.x（NI 官方 KB 明言不支援 HiSLIP 2.0）；其他廠商／舊版請確認版本', "en": 'Depends on the installed VISA library: NI-VISA 5.1 or later supports HiSLIP 1.x (NI states HiSLIP 2.0 is not supported); for other vendors/older versions, check the version'},
    'live_session.hislip_support_of_unknown_backend_r_is': {"zh": '未知後端 %r 的 HiSLIP 支援度未查證；請確認該 VISA 函式庫支援 HiSLIP 1.0', "en": 'HiSLIP support of unknown backend %r is unverified; confirm that VISA library supports HiSLIP 1.0'},
    'live_session.connection_failed_s_s': {"zh": '連線失敗（%s）%s', "en": 'Connection failed (%s)%s'},
    'live_session.this_interface_was_explicitly_selected_so_no': {"zh": '；此為明確選擇的介面，未自動切換路徑，請改選其他介面列', "en": '; this interface was explicitly selected, so no automatic path switch was made -- select another interface row'},
    'capability.mso22_mso24_mso44_mso46_incl_b_mso54': {"zh": 'MSO22／MSO24、MSO44／MSO46（含 B）、MSO54／MSO56／MSO58（含 B）、MDO32／MDO34', "en": 'MSO22/MSO24, MSO44/MSO46 (incl. B), MSO54/MSO56/MSO58 (incl. B), MDO32/MDO34'},
    'capability.model_s_is_not_supported_its_command': {"zh": '型號 %s 尚未支援：指令手冊家族不明且無對應路徑，無法安全套用現行指令；請提供該系列 Programmer Manual，或改用支援型號（%s）', "en": 'Model %s is not supported: its command-manual family is unknown and no matching path exists, so the current commands cannot be applied safely; provide that series Programmer Manual, or use a supported model (%s)'},
    'gui_model.this_model_has_not_yet_been_verified': {"zh": '此型號尚未實機驗證', "en": 'This model has not yet been verified on real hardware'},
    'capability.the_connected_instrument_is_not_a_tektronix': {"zh": '連上的不是 Tektronix 儀器（%s %s），無法量測；請確認連線目標', "en": 'The connected instrument is not a Tektronix instrument (%s %s); cannot measure -- check the connection target'},
    'wfm_isf.ch1_ch2_sample_intervals_differ_s_dt': {"zh": 'CH1/CH2 取樣間隔不一致：%s dt=%.4g s、%s dt=%.4g s，請確認兩檔來自同一次擷取', "en": 'CH1/CH2 sample intervals differ: %s dt=%.4g s, %s dt=%.4g s -- confirm both files come from the same acquisition'},
    'wfm_isf.ch1_ch2_time_axis_origins_differ_s': {"zh": 'CH1/CH2 時間軸起點不一致：%s 與 %s 相差 %.4g s，請確認兩檔來自同一次擷取', "en": 'CH1/CH2 time-axis origins differ: %s and %s differ by %.4g s -- confirm both files come from the same acquisition'},
    'wfm_isf.ch1_ch2_point_counts_differ_s_has': {"zh": 'CH1/CH2 點數不一致：%s 有 %d 點、%s 有 %d 點，請確認兩檔來自同一次擷取', "en": 'CH1/CH2 point counts differ: %s has %d points, %s has %d points -- confirm both files come from the same acquisition'},
    'wfm_isf.no_matching_ch_d_file_found_s': {"zh": '找不到配對的 CH%d 檔案（%s 為 CH%d，單通道格式須成對匯入：CH1=SCL、CH2=SDA）', "en": 'No matching CH%d file found (%s is CH%d; single-channel formats must be imported as a pair: CH1=SCL, CH2=SDA)'},
    'wfm_isf.cannot_tell_from_the_file_name_whether': {"zh": '無法由檔名判定 %s 是 Clock 還是 Data，請確認後再匯入', "en": 'Cannot tell from the file name whether %s is Clock or Data; confirm before importing'},
    'acquisition.model_s_not_yet_verified_on_real': {"zh": 'model %s 尚未實機驗證 (unverified); measurement proceeds and this run is the verification', "en": 'model %s not yet verified on real hardware (unverified); measurement proceeds and this run is the verification'},
    'spec_profiles.s_s_modified_original_s_s_custom': {"zh": '%s %s 已修改（原版 %s %s → 自訂 %s %s）', "en": '%s %s modified (original %s %s -> custom %s %s)'},
    'spec_profiles.s_s_must_be_a_number_or': {"zh": '%s %s 須為數字或空白（空白＝無限值），目前輸入：%s', "en": '%s %s must be a number or blank (blank = no limit); current input: %s'},
    'spec_profiles.s_s_must_be_a_finite_number': {"zh": '%s %s 須為有限數字或空白（空白＝無限值），目前輸入：%s', "en": '%s %s must be a finite number or blank (blank = no limit); current input: %s'},
    'spec_profiles.s_min_s_s_must_not_exceed': {"zh": '%s Min（%s %s）不可大於 Max（%s %s），未套用', "en": '%s Min (%s %s) must not exceed Max (%s %s); not applied'},
    'spec_profiles.s_modified_original_s_s': {"zh": '%s 已修改，原版 %s %s', "en": '%s modified, original %s %s'},
    'spec_profiles.um10204_original': {"zh": 'UM10204 原版', "en": 'UM10204 original'},
    'spec_profiles.the_um10204_original_cannot_be_deleted': {"zh": 'UM10204 原版不可刪除', "en": 'The UM10204 original cannot be deleted'},
    'spec_profiles.the_um10204_original_cannot_be_renamed': {"zh": 'UM10204 原版不可改名', "en": 'The UM10204 original cannot be renamed'},
    'spec_profiles.the_um10204_original_is_read_only_and': {"zh": 'UM10204 原版為唯讀，不可儲存覆寫', "en": 'The UM10204 original is read-only and cannot be overwritten'},
    'spec_profiles.s_is_the_original_spec_name_choose': {"zh": '「%s」為原版名稱，請換一個名稱', "en": '"%s" is the original-spec name; choose another name'},
    'html_report.select_at_least_one_item_to_export': {"zh": '匯出至少須勾選一項測項', "en": 'Select at least one item to export'},
    'spec_profiles.a_custom_spec_with_this_name_already': {"zh": '已有同名自訂規格：%s', "en": 'A custom spec with this name already exists: %s'},
    'spec_profiles.custom_spec_not_found_s': {"zh": '找不到自訂規格：%s', "en": 'Custom spec not found: %s'},
    'html_report.unknown_item_s': {"zh": '未知測項：%s', "en": 'Unknown item: %s'},
    'spec_profiles.custom_spec_s_has_vil_vih_ratios': {"zh": '自訂規格「%s」VIL/VIH 比例與原版不同（0.3/0.7×VDD 不開放編輯），拒絕載入', "en": 'Custom spec "%s" has VIL/VIH ratios different from the original (0.3/0.7xVDD is not editable); refusing to load'},
    'spec_profiles.custom_spec_s_has_an_invalid_format': {"zh": '自訂規格「%s」格式無效：%s', "en": 'Custom spec "%s" has an invalid format: %s'},
    'spec_profiles.custom_spec_s_items_differ_from_the': {"zh": '自訂規格「%s」測項與原版不一致，拒絕載入', "en": 'Custom spec "%s" items differ from the original; refusing to load'},
    'html_report.custom_spec_s': {"zh": '自訂規格：%s', "en": 'Custom spec: %s'},
    'spec_profiles.spec_name_must_not_be_blank': {"zh": '規格名稱不可空白', "en": 'Spec name must not be blank'},
    'spec_profiles.d_limits_modified_marked_s': {"zh": '（%d 項限值已修改，%s 標示）', "en": '(%d limits modified, marked %s)'},
    'gui_model.s_mode_limits_are_not_yet_included': {"zh": '%s 模式限值尚未納入，暫無法量測（需支援 %s 的裝置與限值確認）', "en": '%s mode limits are not yet included; cannot measure yet (needs a device supporting %s and confirmed limits)'},
    'gui_model.0_packets_decoded_no_packets_in_this': {"zh": '0 Packets Decoded（本次擷取無封包）', "en": '0 Packets Decoded (no packets in this acquisition)'},
    'gui_model.address_range_is_00_3ff_7f_is': {"zh": 'Address 範圍 00–3FF（>7F 為 10-bit），目前輸入：%s', "en": 'Address range is 00-3FF (>7F is 10-bit); current input: %s'},
    'gui_model.address_must_be_hexadecimal_7_bit_00': {"zh": 'Address 須為十六進位（7-bit 00–7F／10-bit 080–3FF），目前輸入：%s', "en": 'Address must be hexadecimal (7-bit 00-7F / 10-bit 080-3FF); current input: %s'},
    'gui_model.each_data_byte_must_be_in_range': {"zh": 'Data 每位元組範圍 00–FF，目前輸入：%s', "en": 'Each Data byte must be in range 00-FF; current input: %s'},
    'gui_model.data_must_be_hexadecimal_bytes_00_ff': {"zh": 'Data 須為十六進位位元組（00–FF），多位元組以空白分隔，目前輸入：%s', "en": 'Data must be hexadecimal bytes (00-FF), multiple bytes separated by spaces; current input: %s'},
    'gui_model.data_must_be_hexadecimal_bytes_00_ff_2': {"zh": 'Data 須為十六進位位元組（00–FF），目前輸入：%s', "en": 'Data must be hexadecimal bytes (00-FF); current input: %s'},
    'gui_model.vdd_must_be_between_0_5_and': {"zh": 'VDD 須介於 0.5–5.5 V', "en": 'VDD must be between 0.5 and 5.5 V'},
    'gui_model.no_limit': {"zh": '不限制', "en": 'No limit'},
    'gui_app.address': {"zh": '位址 Address', "en": 'Address'},
    'gui_app.address_data': {"zh": '位址＋資料 Address+Data', "en": 'Address+Data'},
    'gui_model.source_s': {"zh": '來源：%s', "en": 'Source: %s'},
    'gui_app.stop_condition': {"zh": '停止條件 STOP', "en": 'STOP condition'},
    'gui_app.instrument': {"zh": '儀器', "en": 'Instrument'},
    'gui_model.protocol_i2c_mode_s_vdd_2f_v': {"zh": '協定：I2C\u3000模式：%s\u3000VDD：%.2f V（VIL %.2f V／VIH %.2f V）', "en": 'Protocol: I2C  Mode: %s  VDD: %.2f V (VIL %.2f V / VIH %.2f V)'},
    'gui_app.live_capture': {"zh": '即時擷取', "en": 'Live capture'},
    'gui_model.d_hits_d_rows_d_packets_decoded': {"zh": '命中 %d / 共 %d 筆（%d Packets Decoded）', "en": '%d hits / %d rows (%d Packets Decoded)'},
    'gui_model.0_hits_d_rows_no_matching_packet': {"zh": '命中 0 / 共 %d 筆：查無符合封包，請調整搜尋條件（%d Packets Decoded）', "en": '0 hits / %d rows: no matching packet; adjust the search (%d Packets Decoded)'},
    'gui_model.actual_d_points_target_d_points': {"zh": '實際 %d 點（目標 %d 點）', "en": 'actual %d points (target %d points)'},
    'gui_model.actual_dt_3g_ns': {"zh": '實際 dt %.3g ns', "en": 'actual dt %.3g ns'},
    'gui_model.added_to_list_s_s': {"zh": '已加入清單：%s（%s', "en": 'Added to list: %s (%s'},
    'gui_model.already_connected_disconnect_first': {"zh": '已連線：請先中斷連線', "en": 'Already connected: disconnect first'},
    'gui_model.already_connected_disconnect_before_changing_instrument': {"zh": '已連線：請先中斷連線再更換儀器', "en": 'Already connected: disconnect before changing instrument'},
    'gui_model.manual_ip_s_is_s_s_s': {"zh": '手動 IP %s 為 %s（%s）：%s，無法量測', "en": 'Manual IP %s is %s (%s): %s; cannot measure'},
    'gui_model.manual_ip_s_did_not_reach_a': {"zh": '手動 IP %s 連上的不是 Tektronix 儀器%s，請確認 IP', "en": 'Manual IP %s did not reach a Tektronix instrument%s; check the IP'},
    'gui_model.manual_ip_s_unreachable_check_the_ip': {"zh": '手動 IP %s 連不上：請確認 IP、儀器開機與網路接線（HiSLIP 與 VXI-11 均無回應）', "en": 'Manual IP %s unreachable: check the IP, instrument power and network cabling (neither HiSLIP nor VXI-11 responded)'},
    'gui_model.invalid_manual_ip_format_enter_an_ip': {"zh": '手動 IP 格式不正確：請輸入 IP 位址或主機名稱', "en": 'Invalid manual IP format: enter an IP address or host name'},
    'gui_model.capture_window_s_the_instrument_record_length': {"zh": '擷取時間 %s：儀器記錄長度上限使取樣間隔退化', "en": 'Capture window %s: the instrument record-length limit coarsened the sample interval'},
    'gui_model.capture_window_must_be_400_us_1': {"zh": '擷取時間須為 400 µs／1 ms／2 ms', "en": 'Capture window must be 400 µs / 1 ms / 2 ms'},
    'gui_model.capture_time_s': {"zh": '擷取時間：%s', "en": 'Capture time: %s'},
    'gui_model.unknown_speed_mode_s': {"zh": '未知速度模式：%s', "en": 'Unknown speed mode: %s'},
    'gui_model.trigger_s': {"zh": '觸發：%s', "en": 'Trigger: %s'},
    'gui_model.select_an_instrument_from_the_drop_down': {"zh": '請先從下拉選單選擇儀器', "en": 'Select an instrument from the drop-down first'},
    'gui_model.connect_an_instrument_first_or_enter_a': {"zh": '請先連接儀器，或輸入手動 IP 後連線', "en": 'Connect an instrument first, or enter a manual IP and connect'},
    'gui_model.select_an_instrument_and_press_connect_before': {"zh": '請先選擇儀器並按下「連線」後再開始量測', "en": 'Select an instrument and press Connect before measuring'},
    'gui_model.select_an_offline_waveform_file': {"zh": '請選擇離線波形檔案', "en": 'Select an offline waveform file'},
    'gui_app.data': {"zh": '資料 Data', "en": 'Data'},
    'gui_model.channel_bandwidth_must_be_no_limit_20': {"zh": '通道頻寬須為不限制／20 MHz', "en": 'Channel bandwidth must be No limit / 20 MHz'},
    'gui_model.channel_bandwidth_s': {"zh": '通道頻寬：%s', "en": 'Channel bandwidth: %s'},
    'gui_app.missing_ack': {"zh": '遺失確認 Missing ACK', "en": 'Missing ACK'},
    'gui_model.paired_offline_waveform_file_does_not_exist': {"zh": '配對的離線波形檔案不存在：%s', "en": 'Paired offline waveform file does not exist: %s'},
    'gui_model.measurement_in_progress': {"zh": '量測進行中', "en": 'Measurement in progress'},
    'gui_app.start_condition': {"zh": '開始條件 START', "en": 'START condition'},
    'gui_model.offline_file_s': {"zh": '離線檔案 %s', "en": 'Offline file %s'},
    'gui_model.offline_files_s_s': {"zh": '離線檔案 %s + %s', "en": 'Offline files %s + %s'},
    'gui_model.offline_waveform_file_does_not_exist_s': {"zh": '離線波形檔案不存在：%s', "en": 'Offline waveform file does not exist: %s'},
    'gui_model.not_yet_verified_on_real_hardware': {"zh": '（尚未實機驗證）', "en": ' (not yet verified on real hardware)'},
    'gui_model.not_supported': {"zh": '（尚未支援）', "en": ' (not supported)'},
    'gui_model.blank_fields_are_not_written_to_the': {"zh": '（未填欄位不寫入觸發）', "en": ' (blank fields are not written to the trigger)'},
    'gui_model.target_3g_ns': {"zh": '（目標 %.3g ns）', "en": ' (target %.3g ns)'},
    'gui_model.not_tektronix': {"zh": '（非 Tektronix）', "en": ' (not Tektronix)'},
    'gui_model.serial_s': {"zh": '，序號 %s', "en": ', serial %s'},
    'gui_model.measurement_proceeds': {"zh": '，量測照常進行', "en": '; measurement proceeds'},
    'gui_app.warning': {"zh": '\n警告：', "en": '\nWarning: '},
    'gui_app.d_instances': {"zh": ' · 實例數 %d', "en": ' - %d instances'},
    'gui_app.custom_spec_s': {"zh": ' · 自訂規格：%s', "en": ' - Custom spec: %s'},
    'gui_app.s_s_updated_and_re_judged_immediately': {"zh": '%s %s 已更新並即時重判（自訂規格：%s）', "en": '%s %s updated and re-judged immediately (custom spec: %s)'},
    'gui_app.s_min_original_formula_s_s_s': {"zh": '%s Min 原版公式 %s = %s %s（編輯限值開啟後可覆寫，覆寫以＊標示）', "en": '%s Min original formula %s = %s %s (enable Edit limits to override; overrides are marked *)'},
    'gui_app.s_s_measured_value_s_s_s': {"zh": '%s — %s · 量測值 %s %s（%s）%s', "en": '%s - %s - measured value %s %s (%s)%s'},
    'gui_app.s_is_ch_d_s_no_matching': {"zh": '%s 是 CH%d（%s），同目錄找不到配對的 CH%d 檔案。\n單通道格式須成對匯入，請再選擇 CH%d（%s）檔案。', "en": '%s is CH%d (%s); no matching CH%d file was found in the same folder.\nSingle-channel formats must be imported as a pair; select the CH%d (%s) file.'},
    'gui_app.s_instance_d_d_s_s_s': {"zh": '%s\u3000實例 %d / %d%s\u3000%s %s\u3000%.3f µs', "en": '%s  instance %d / %d%s  %s %s  %.3f µs'},
    'gui_app.address_blank_not_written_7f_is_10': {"zh": 'Address（空白＝不寫入，>7F 為 10-bit，X 為萬用字元如 5X）：', "en": 'Address (blank = not written, >7F is 10-bit, X is a wildcard e.g. 5X):'},
    'gui_app.include_rw_bit': {"zh": 'Address 含 R/W bit（8-bit 顯示 A0/A1）', "en": 'Include R/W bit in address (8-bit display A0/A1)'},
    'gui_app.include_rw_bit_hint': {"zh": '關閉＝7-bit＋R/W 標準制（50:Write）；開啟＝8-bit 慣用制（A0/A1）。搜尋兩制皆可命中，判定不變。', "en": 'Off = 7-bit + R/W standard form (50:Write); on = 8-bit form (A0/A1). Search matches both forms; judgement unchanged.'},
    'gui_model.address_wildcard_must_be_two_or_three': {"zh": 'Address 萬用字元須為 2 位（7-bit，如 5X）或 3 位（10-bit，如 15X）十六進位/X，目前輸入：%s', "en": 'Wildcard address must be 2 hex/X digits (7-bit, e.g. 5X) or 3 (10-bit, e.g. 15X); current input: %s'},
    'gui_model.address_wildcard_first_digit_out_of_range': {"zh": 'Address 萬用字元首位超出範圍（%s：首位須為 0–%s 或 X）', "en": 'Wildcard address first digit out of range (%s: first digit must be 0-%s or X)'},
    'gui_model.wildcard_suffix': {"zh": '（萬用字元）', "en": ' (wildcard)'},
    'gui_app.data_blank_not_written_bytes_separated_by': {"zh": 'Data（空白＝不寫入，多位元組空白分隔）：', "en": 'Data (blank = not written, bytes separated by spaces):'},
    'gui_app.decode_table_build_failed': {"zh": 'Decode 建表失敗', "en": 'Decode table build failed'},
    'gui_app.fail_reason_s': {"zh": 'FAIL 原因：%s', "en": 'FAIL reason: %s'},
    'gui_app.html_report_export_failed': {"zh": 'HTML 報告匯出失敗', "en": 'HTML report export failed'},
    'gui_app.html_report_exported_to_s': {"zh": 'HTML 報告已匯出至 %s', "en": 'HTML report exported to %s'},
    'gui_app.hs_requires_a_supporting_device': {"zh": 'Hs 需支援裝置', "en": 'Hs requires a supporting device'},
    'gui_app.i2c_electrical_measurement': {"zh": 'I2C 電氣量測', "en": 'I2C Electrical Measurement'},
    'gui_app.offline_test_double_offline_file_s': {"zh": 'OFFLINE TEST DOUBLE（離線檔案 %s）', "en": 'OFFLINE TEST DOUBLE (offline file %s)'},
    'gui_app.pass_n_a_d_items': {"zh": 'PASS（n/a %d 項）', "en": 'PASS (n/a: %d items)'},
    'gui_app.the_um10204_original_is_read_only_copy': {"zh": 'UM10204 原版唯讀；複製成自訂規格後可於結果頁編輯限值（VIL/VIH 比例不開放編輯）', "en": 'The UM10204 original is read-only; copy it to a custom spec to edit limits on the results page (VIL/VIH ratios are not editable)'},
    'gui_app.the_um10204_original_is_read_only_copy_2': {"zh": 'UM10204 原版為唯讀。複製成自訂規格後才可編輯限值，是否複製？', "en": 'The UM10204 original is read-only. Copy it to a custom spec before editing limits. Copy now?'},
    'gui_app.the_um10204_original_is_read_only_copy_3': {"zh": 'UM10204 原版為唯讀，請先複製成自訂規格再編輯', "en": 'The UM10204 original is read-only; copy it to a custom spec before editing'},
    'gui_app.vdd_must_be_a_number': {"zh": 'VDD 須為數字', "en": 'VDD must be a number'},
    'gui_app.prev': {"zh": '‹ 上一筆', "en": '< Prev'},
    'gui_app.arrow_key_navigation': {"zh": '← → 鍵導覽', "en": 'Arrow-key navigation'},
    'gui_app.back_to_settings': {"zh": '← 返回設定', "en": '<- Back to settings'},
    'gui_app.expand_decode': {"zh": '▸ 展開 Decode', "en": '> Expand Decode'},
    'gui_app.v_collapse': {"zh": '▾ 收合', "en": 'v Collapse'},
    'gui_app.s_connected': {"zh": '● %s 已連線', "en": '* %s connected'},
    'gui_app.s_connected_not_yet_verified_on_real': {"zh": '● %s 已連線（尚未實機驗證）', "en": '* %s connected (not yet verified on real hardware)'},
    'gui_app.s_connected_not_supported': {"zh": '● %s 已連線（尚未支援）', "en": '* %s connected (not supported)'},
    'gui_app.not_connected': {"zh": '● 未連線', "en": '* Not connected'},
    'gui_app.next': {"zh": '下一筆 ›', "en": 'Next >'},
    'gui_app.disconnect': {"zh": '中斷', "en": 'Disconnect'},
    'gui_app.source': {"zh": '來源', "en": 'Source'},
    'gui_app.e_g_50_r_a1_79_click': {"zh": '例：50 R、A1、79（點列跳封包）', "en": 'e.g. 50 R, A1, 79 (click a row to jump to the packet)'},
    'gui_app.full_window': {"zh": '全視窗', "en": 'Full window'},
    'gui_app.select_all': {"zh": '全選', "en": 'Select all'},
    'gui_app.verdict': {"zh": '判定', "en": 'Verdict'},
    'gui_app.delete_failed': {"zh": '刪除失敗', "en": 'Delete failed'},
    'gui_app.delete_custom': {"zh": '刪除自訂', "en": 'Delete custom'},
    'gui_app.delete_custom_spec': {"zh": '刪除自訂規格', "en": 'Delete custom spec'},
    'gui_app.delete_custom_spec_s_this_cannot_be': {"zh": '刪除自訂規格「%s」？此動作無法復原，將還原 UM10204 原版。', "en": 'Delete custom spec "%s"? This cannot be undone; the UM10204 original will be restored.'},
    'gui_app.add_to_list': {"zh": '加入清單', "en": 'Add to list'},
    'gui_app.select_items_to_export_all_selected_by': {"zh": '勾選要匯出的測項（預設全選；未勾選不進報告，總判定只算勾選項）', "en": 'Select items to export (all selected by default; unchecked items are excluded from the report and the overall verdict counts checked items only)'},
    'gui_app.import_file': {"zh": '匯入檔案', "en": 'Import file'},
    'gui_app.export_csv': {"zh": '匯出 CSV', "en": 'Export CSV'},
    'gui_app.export_html_report': {"zh": '匯出 HTML 報告', "en": 'Export HTML report'},
    'gui_app.export_complete': {"zh": '匯出完成', "en": 'Export complete'},
    'gui_app.export_waveform_png': {"zh": '匯出波形 PNG', "en": 'Export waveform PNG'},
    'gui_app.export_item_selection': {"zh": '匯出測項勾選', "en": 'Export item selection'},
    'gui_app.protocol': {"zh": '協定', "en": 'Protocol'},
    'gui_app.before_live_capture': {"zh": '即時擷取前', "en": 'Before live capture'},
    'gui_app.before_live_capture_select_an_instrument_and': {"zh": '即時擷取前請先選擇儀器並按下「連線」', "en": 'Before live capture, select an instrument and press Connect'},
    'gui_app.cancel': {"zh": '取消', "en": 'Cancel'},
    'gui_app.for_a_merged_csv_time_ch1_ch2': {"zh": '合併 CSV（TIME,CH1,CH2）選一檔即可；WFM／ISF／單通道 CSV 為單通道格式，選任一通道檔會自動配對同目錄的另一通道（CH1=SCL、CH2=SDA）', "en": 'For a merged CSV (TIME,CH1,CH2) select one file; WFM/ISF/single-channel CSV are single-channel formats -- selecting either channel file auto-pairs the other channel in the same folder (CH1=SCL, CH2=SDA)'},
    'gui_app.complete_measurement_data_all_instances_traceability_execution': {"zh": '完整量測數據（含全部實例、溯源、執行紀錄）', "en": 'Complete measurement data (all instances, traceability, execution log)'},
    'gui_app.customer_report_this_file': {"zh": '客戶交付報告（本檔案）', "en": 'Customer report (this file)'},
    'gui_app.instance_navigation': {"zh": '實例導覽', "en": 'Instance navigation'},
    'gui_app.instruments_not_searched_yet': {"zh": '尚未搜尋儀器', "en": 'Instruments not searched yet'},
    'gui_app.ready': {"zh": '就緒', "en": 'Ready'},
    'gui_app.disconnected_measurement_forcibly_aborted': {"zh": '已中斷連線（量測已強制中止）', "en": 'Disconnected (measurement forcibly aborted)'},
    'gui_app.connected_s': {"zh": '已連線：%s', "en": 'Connected: %s'},
    'gui_app.connected_s_s_cannot_measure_disconnect_and': {"zh": '已連線：%s；%s，無法量測，請中斷後更換儀器', "en": 'Connected: %s; %s; cannot measure -- disconnect and change instrument'},
    'gui_app.connected_s_s_measurement_proceeds_and_results': {"zh": '已連線：%s；%s，量測照常執行，結果將標示未驗證', "en": 'Connected: %s; %s; measurement proceeds and results will be labelled unverified'},
    'gui_app.selected_s_not_connected_yet_press_connect': {"zh": '已選擇：%s（尚未連線，請按「連線」）', "en": 'Selected: %s (not connected yet; press Connect)'},
    'gui_app.all_files': {"zh": '所有檔案', "en": 'All files'},
    'gui_app.manual_ip_s_probe_failed_could_not': {"zh": '手動 IP %s 探測失敗：無法完成探測，請確認 IP 與網路接線後再試', "en": 'Manual IP %s probe failed: could not complete the probe; check the IP and network cabling and retry'},
    'gui_app.manual_ip_fallback': {"zh": '手動 IP（備援）：', "en": 'Manual IP (fallback):'},
    'gui_app.no_connectable_instrument_found_check_instrument_power': {"zh": '找不到可連線儀器：請確認儀器開機與接線，先在 NI MAX 搜尋，或輸入手動 IP 後再搜尋', "en": 'No connectable instrument found: check instrument power and cabling, search in NI MAX first, or enter a manual IP and search again'},
    'gui_app.probing_manual_ip_s_hislip_and_vxi': {"zh": '探測手動 IP %s（HiSLIP 與 VXI-11）…', "en": 'Probing manual IP %s (HiSLIP and VXI-11)...'},
    'gui_app.search_instruments': {"zh": '搜尋儀器', "en": 'Search instruments'},
    'gui_app.searching_for_instruments': {"zh": '搜尋儀器中…', "en": 'Searching for instruments...'},
    'gui_app.search_failed_could_not_enumerate_instruments_check': {"zh": '搜尋失敗：無法列舉儀器，請確認接線後再按「搜尋儀器」', "en": 'Search failed: could not enumerate instruments; check cabling and press Search instruments again'},
    'gui_app.search': {"zh": '搜尋：', "en": 'Search:'},
    'gui_app.capture_s_bandwidth_s_curve': {"zh": '擷取 %s · 頻寬 %s · CURVe?', "en": 'Capture %s - Bandwidth %s - CURVe?'},
    'gui_app.capture_window': {"zh": '擷取時間', "en": 'Capture window'},
    'gui_app.zoom_in': {"zh": '放大 Zoom in', "en": 'Zoom in'},
    'gui_app.not_connected_2': {"zh": '未連線', "en": 'Not connected'},
    'gui_app.condition_enabled_for_live_capture': {"zh": '條件（即時擷取時啟用）', "en": 'Condition (enabled for live capture)'},
    'gui_app.mode': {"zh": '模式', "en": 'Mode'},
    'gui_app.horizontal_scale': {"zh": '水平刻度', "en": 'Horizontal scale'},
    'gui_app.waveform_images_exported_to_s_d_images': {"zh": '波形圖已匯出至 %s（共 %d 張）', "en": 'Waveform images exported to %s (%d images)'},
    'gui_app.waveform_files': {"zh": '波形檔案', "en": 'Waveform files'},
    'gui_app.waveform_preview': {"zh": '波形預覽', "en": 'Waveform preview'},
    'gui_app.dark': {"zh": '深色', "en": 'Dark'},
    'gui_app.light': {"zh": '淺色', "en": 'Light'},
    'gui_app.clear': {"zh": '清除', "en": 'Clear'},
    'gui_app.results': {"zh": '測試結果', "en": 'Results'},
    'gui_app.cannot_import': {"zh": '無法匯入', "en": 'Cannot import'},
    'gui_app.cannot_create_custom_spec': {"zh": '無法建立自訂規格', "en": 'Cannot create custom spec'},
    'gui_app.cannot_tell_from_the_file_name_which': {"zh": '無法由檔名判定 %s 是 Clock 還是 Data，請確認：\n「是」= Clock（%s）\n「否」= Data（%s）', "en": 'Cannot tell from the file name whether %s is Clock or Data. Please confirm:\nYes = Clock (%s)\nNo = Data (%s)'},
    'gui_app.cannot_start_measurement': {"zh": '無法開始量測', "en": 'Cannot start measurement'},
    'gui_app.effective_s_trigger': {"zh": '生效：%s 觸發', "en": 'Effective: %s trigger'},
    'gui_app.target_instrument_connectable_only': {"zh": '目標儀器（僅列可連線者）', "en": 'Target instrument (connectable only)'},
    'gui_app.export': {"zh": '確定匯出', "en": 'Export'},
    'gui_app.confirm_channel': {"zh": '確認通道', "en": 'Confirm channel'},
    'gui_app.result_table_13_core_items_value_for': {"zh": '結果表（13 核心項，與本報告逐值一致）', "en": 'Result table (13 core items, value-for-value consistent with this report)'},
    'gui_app.edit_limits': {"zh": '編輯限值', "en": 'Edit limits'},
    'gui_app.edit_limits_on_double_click_min_max': {"zh": '編輯限值開啟：雙擊 Min/Max 直接編輯，空白＝無限值，Enter 套用即時重判；tf Min 原版為公式 20*(VDD/5.5)，顯示公式值可覆寫（＊標示）', "en": 'Edit limits on: double-click Min/Max to edit directly; blank = no limit; Enter applies and re-judges immediately; the original tf Min is the formula 20*(VDD/5.5) -- the displayed formula value can be overridden (marked *)'},
    'gui_app.custom_spec_d': {"zh": '自訂規格 %d', "en": 'Custom spec %d'},
    'gui_app.custom_spec_name': {"zh": '自訂規格名稱：', "en": 'Custom spec name:'},
    'gui_app.select_at_least_one_item': {"zh": '至少須勾選一項測項', "en": 'Select at least one item'},
    'gui_app.copy_to_custom': {"zh": '複製成自訂', "en": 'Copy to custom'},
    'gui_app.copy_to_custom_spec': {"zh": '複製成自訂規格', "en": 'Copy to custom spec'},
    'gui_app.spec': {"zh": '規格', "en": 'Spec'},
    'gui_app.spec_load_failed': {"zh": '規格載入失敗', "en": 'Spec load failed'},
    'gui_app.spec_um10204_original_read_only': {"zh": '規格：UM10204 原版（唯讀）', "en": 'Spec: UM10204 original (read-only)'},
    'gui_app.decode': {"zh": '解碼', "en": 'Decode'},
    'gui_app.settings': {"zh": '設定', "en": 'Settings'},
    'gui_app.select_an_instrument_from_the_drop_down': {"zh": '請先從下拉選單選擇儀器，或輸入手動 IP', "en": 'Select an instrument from the drop-down first, or enter a manual IP'},
    'gui_app.enter_a_manual_ip_address_first': {"zh": '請先輸入手動 IP 位址', "en": 'Enter a manual IP address first'},
    'gui_app.go_to_worst': {"zh": '跳到 worst', "en": 'Go to worst'},
    'gui_app.channel_bandwidth': {"zh": '通道頻寬', "en": 'Channel bandwidth'},
    'gui_app.channels_scl_ch1_sda_ch2': {"zh": '通道：SCL = CH1\u3000SDA = CH2', "en": 'Channels: SCL = CH1  SDA = CH2'},
    'gui_app.connect': {"zh": '連線', "en": 'Connect'},
    'gui_app.connecting': {"zh": '連線中…', "en": 'Connecting...'},
    'gui_app.connection_failed_s': {"zh": '連線失敗：%s', "en": 'Connection failed: %s'},
    'gui_app.select_the_ch_d_s_waveform_file': {"zh": '選擇 CH%d（%s）波形檔案', "en": 'Select the CH%d (%s) waveform file'},
    'gui_app.select_file': {"zh": '選擇檔案', "en": 'Select file'},
    'gui_app.select_waveform_file': {"zh": '選擇波形檔案', "en": 'Select waveform file'},
    'gui_app.restore_original': {"zh": '還原原版', "en": 'Restore original'},
    'gui_app.reset': {"zh": '重設', "en": 'Reset'},
    'gui_app.measuring': {"zh": '量測中…', "en": 'Measuring...'},
    'gui_app.measured_value': {"zh": '量測值', "en": 'Measured value'},
    'gui_app.measurement_failed': {"zh": '量測失敗', "en": 'Measurement failed'},
    'gui_app.measurement_completed_and_outputs_csv_json_saved': {"zh": '量測已完成，量測輸出（CSV/JSON）已保存；失敗的是 Decode 建表：%s', "en": 'Measurement completed and outputs (CSV/JSON) saved; the Decode table build failed: %s'},
    'gui_app.start_measurement': {"zh": '開始量測', "en": 'Start measurement'},
    'gui_app.limits_are_read_only_enable_edit_limits': {"zh": '限值唯讀：開啟「編輯限值」後雙擊 Min/Max 編輯（原版須先複製成自訂規格）', "en": 'Limits are read-only: enable Edit limits, then double-click Min/Max to edit (the original must first be copied to a custom spec)'},
    'gui_app.limit_not_applied': {"zh": '限值未套用', "en": 'Limit not applied'},
    'gui_app.offline_file': {"zh": '離線檔案', "en": 'Offline file'},
    'gui_app.electrical_measurement_results': {"zh": '電氣量測結果', "en": 'Electrical measurement results'},
    'gui_app.paired_file_needed': {"zh": '需要配對檔案', "en": 'Paired file needed'},
    'gui_app.item': {"zh": '項目', "en": 'Item'},
    'gui_app.d_items_modified': {"zh": '（%d 項已修改＊）', "en": ' (%d items modified *)'},
    'gui_app.zoomed': {"zh": '（放大）', "en": ' (zoomed)'},
    'gui_app.s_custom_spec_s': {"zh": '＊ %s（自訂規格：%s）', "en": '* %s (custom spec: %s)'},
    'gui_app.fell_back_s': {"zh": '；已 fallback：%s', "en": '; fell back: %s'},
    'gui_app.selected_not_connected_yet_press_connect': {"zh": '；已選擇（尚未連線，請按「連線」）', "en": '; selected (not connected yet; press Connect)'},
    'gui_app.selected_s_not_connected_yet_press_connect_2': {"zh": '；已選擇：%s（尚未連線，請按「連線」）', "en": '; selected: %s (not connected yet; press Connect)'},
    'gui_app.current_connection_unchanged': {"zh": '；目前連線未變更', "en": '; current connection unchanged'},
    'html_report.d_entries_see_measurements_json': {"zh": '%d 筆（詳見 measurements JSON）', "en": '%d entries (see measurements JSON)'},
    'html_report.d_of_d_items_fail_pass_d': {"zh": '%d 項中 Fail %d 項（Pass %d／n/a %d）', "en": '%d items: Fail %d (Pass %d / n/a %d)'},
    'html_report.all_d_items_pass': {"zh": '%d 項全部通過', "en": 'All %d items pass'},
    'html_report.none_of_the_d_items_was_judged': {"zh": '%d 項皆未判定', "en": 'None of the %d items was judged'},
    'html_report.s_worst_instance_zoom_image_embedded_in': {"zh": '%s worst 實例 zoom 圖（本報告已內嵌）', "en": '%s worst-instance zoom image (embedded in this report)'},
    'html_report.s_actual_g_ghz': {"zh": '%s 實際 %g GHz', "en": '%s actual %g GHz'},
    'html_report.s_actual_g_mhz': {"zh": '%s 實際 %g MHz', "en": '%s actual %g MHz'},
    'html_report.s_not_recorded': {"zh": '%s 未記錄', "en": '%s not recorded'},
    'html_report.s_serial_s': {"zh": '%s，序號 %s', "en": '%s, serial %s'},
    'html_report.the_13_core_items_match_the_result': {"zh": '13 核心項與結果表 CSV 逐值一致，', "en": 'The 13 core items match the result-table CSV value for value; '},
    'html_report.i2c_electrical_verification_report_s': {"zh": '<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8"><title>I2C 電氣驗證報告 — %s</title>', "en": '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>I2C Electrical Verification Report - %s</title>'},
    'html_report.i2c_electrical_verification_report': {"zh": '<h1>I2C 電氣驗證報告</h1>', "en": '<h1>I2C Electrical Verification Report</h1>'},
    'html_report.result_table': {"zh": '<h2 id="results">結果表</h2>', "en": '<h2 id="results">Result table</h2>'},
    'html_report.verdict_summary': {"zh": '<h2 id="summary">判定總覽</h2>', "en": '<h2 id="summary">Verdict summary</h2>'},
    'html_report.decode_table_summary': {"zh": '<h2>Decode table 摘要</h2>', "en": '<h2>Decode table summary</h2>'},
    'html_report.worst_instance_details': {"zh": '<h3>Worst 實例詳情</h3>', "en": '<h3>Worst-instance details</h3>'},
    'html_report.notes': {"zh": '<h2>備註</h2><ul>', "en": '<h2>Notes</h2><ul>'},
    'html_report.execution_log_and_uncertainty': {"zh": '<h2>執行紀錄與不確定度</h2>', "en": '<h2>Execution log and uncertainty</h2>'},
    'html_report.exclusion_notes': {"zh": '<h2>排除項目註記</h2><ul>', "en": '<h2>Exclusion notes</h2><ul>'},
    'html_report.waveform_overview': {"zh": '<h2>波形總覽</h2>', "en": '<h2>Waveform overview</h2>'},
    'html_report.statistics_summary_across_acquisitions': {"zh": '<h3>統計彙整（跨多次擷取）</h3>', "en": '<h3>Statistics summary (across acquisitions)</h3>'},
    'html_report.measurement_conditions': {"zh": '<h2>量測條件</h2>', "en": '<h2>Measurement conditions</h2>'},
    'html_report.appendix': {"zh": '<h2>附錄</h2>', "en": '<h2>Appendix</h2>'},
    'html_report.attached_files': {"zh": '<h2>隨附檔案</h2><ul>', "en": '<h2>Attached files</h2><ul>'},
    'html_report.fail_related_transactions': {"zh": '<h3>Fail 相關交易</h3>', "en": '<h3>Fail-related transactions</h3>'},
    'html_report.transactions_with_unexpected_nack': {"zh": '<h3>含非預期 NACK 的交易</h3>', "en": '<h3>Transactions with unexpected NACK</h3>'},
    'html_report.complete_decode_table_d_packets_decoded': {"zh": '<h3>完整 Decode Table（%d Packets Decoded）</h3>', "en": '<h3>Complete Decode Table (%d Packets Decoded)</h3>'},
    'html_report.cross_acquisition_worst_smallest_margin': {"zh": '<h3>跨擷取 worst（margin 最小者）</h3><ul>', "en": '<h3>Cross-acquisition worst (smallest margin)</h3><ul>'},
    'html_report.text': {"zh": '<img alt="波形總覽（SDA／SCL／解碼）" src="data:image/png;base64,%s">', "en": '<img alt="Waveform overview (SDA/SCL/decode)" src="data:image/png;base64,%s">'},
    'html_report.s_same_worst_instance_as_the_combined': {"zh": '<li>%s（同合併列 worst 實例）</li>', "en": '<li>%s (same worst instance as the combined row)</li>'},
    'html_report.fail_reason_s': {"zh": '<li><span class="failtxt">FAIL 原因：%s</span></li>', "en": '<li><span class="failtxt">FAIL reason: %s</span></li>'},
    'html_report.vdd_2f_v_mode_s': {"zh": '<li>VDD：%.2f V；模式：%s</li>', "en": '<li>VDD: %.2f V; mode: %s</li>'},
    'html_report.instrument_s_firmware_s_serial_s_s': {"zh": '<li>儀器：%s（韌體 %s，序號 %s%s）</li>', "en": '<li>Instrument: %s (firmware %s, serial %s%s)</li>'},
    'html_report.frozen_spec_version_frozen_table11_2026_12': {"zh": '<li>凍結規格版本：frozen_table11_2026-12-10（UM10204 Rev. 7.0 Table 11，13 項）</li>', "en": '<li>Frozen spec version: frozen_table11_2026-12-10 (UM10204 Rev. 7.0 Table 11, 13 items)</li>'},
    'html_report.sampling_uncertainty_s': {"zh": '<li>取樣不確定度 — %s</li>', "en": '<li>Sampling uncertainty - %s</li>'},
    'html_report.instance_time_3f_s_anchors_3f_3f': {"zh": '<li>實例時間：%.3f µs（錨點 %.3f → %.3f µs，%s）</li>', "en": '<li>Instance time: %.3f µs (anchors %.3f -> %.3f µs, %s)</li>'},
    'html_report.probe_calibration_state_atten_skew_ch1_s': {"zh": '<li>探棒校準狀態（atten／skew）：CH1 %s；CH2 %s</li>', "en": '<li>Probe calibration state (atten/skew): CH1 %s; CH2 %s</li>'},
    'html_report.probes_ch1_s_ch2_s_ch1_scl': {"zh": '<li>探棒：CH1 %s；CH2 %s（CH1 SCL、CH2 SDA）</li>', "en": '<li>Probes: CH1 %s; CH2 %s (CH1 SCL, CH2 SDA)</li>'},
    'html_report.acquisition_conditions_s': {"zh": '<li>擷取條件：%s</li>', "en": '<li>Acquisition conditions: %s</li>'},
    'html_report.cannot_trace_s': {"zh": '<li>無法溯源：%s</li>', "en": '<li>Cannot trace: %s</li>'},
    'html_report.spec_version_custom_spec_s_copied_from': {"zh": '<li>規格版本：自訂規格：%s（複製自 frozen_table11_2026-12-10／UM10204 Rev. 7.0 Table 11 後修改）</li>', "en": '<li>Spec version: custom spec: %s (copied from frozen_table11_2026-12-10 / UM10204 Rev. 7.0 Table 11 and modified)</li>'},
    'html_report.decode_threshold_s': {"zh": '解碼閾值 %s', "en": 'decode threshold %s'},
    'html_report.trigger_condition_s': {"zh": '<li>觸發條件：%s</li>', "en": '<li>Trigger condition: %s</li>'},
    'html_report.channel_bandwidth_s': {"zh": '<li>通道頻寬：%s</li>', "en": '<li>Channel bandwidth: %s</li>'},
    'html_report.connection_path_s': {"zh": '<li>連線路徑：%s</li>', "en": '<li>Connection path: %s</li>'},
    'html_report.measurement_levels_0_3_0_7xvdd_2f': {"zh": '量測位準 0.3／0.7×VDD（%.2f／%.2f V）', "en": 'measurement levels 0.3/0.7xVDD (%.2f / %.2f V)'},
    'html_report.measured_value_s_s_margin_s_s': {"zh": '<li>量測值：%s %s；Margin：%s %s</li>', "en": '<li>Measured value: %s %s; Margin: %s %s</li>'},
    'html_report.measured_value_n_a': {"zh": '<li>量測值：n/a</li>', "en": '<li>Measured value: n/a</li>'},
    'html_report.measurement_scope_the_thirteen_table_11_timing': {"zh": '<li>量測範圍：Table 11 十三項時序測項%s</li>', "en": '<li>Measurement scope: the thirteen Table 11 timing items%s</li>'},
    'html_report.limits_source_s_s_table_11_official': {"zh": '<li>限值來源：%s %s Table 11 official 限值（凍結規格 frozen_table11_2026-12-10；profile i2c_profile_v2.json，schema v%s）</li>', "en": '<li>Limits source: %s %s Table 11 official limits (frozen spec frozen_table11_2026-12-10; profile i2c_profile_v2.json, schema v%s)</li>'},
    'html_report.limits_source_custom_spec_s_schema_v': {"zh": '<li>限值來源：自訂規格：%s（schema v%s JSON，複製自 i2c_profile_v2.json；＊ 為已修改限值，原版值見結果表註記；VIL/VIH 比例維持 0.3/0.7×VDD）</li>', "en": '<li>Limits source: custom spec: %s (schema v%s JSON, copied from i2c_profile_v2.json; * marks modified limits, original values in the result-table note; VIL/VIH ratios remain 0.3/0.7xVDD)</li>'},
    'html_report.back_to_verdict_summary_back_to_result': {"zh": '<p class="nav"><a href="#summary">回判定總覽</a>｜<a href="#results">回結果表</a></p>', "en": '<p class="nav"><a href="#summary">Back to verdict summary</a> | <a href="#results">Back to result table</a></p>'},
    'html_report.sample_interval_s_tr_tf_values_carry': {"zh": '<p class="note">取樣間隔 %s：tr／tf 數值帶上述旗標；判定不變，旗標為紀錄用標示。</p>', "en": '<p class="note">Sample interval %s: tr/tf values carry the flags above; verdicts are unchanged, flags are record-keeping markers.</p>'},
    'html_report.the_complete_decode_table_is_also_attached': {"zh": '<p class="note">完整 decode table 另附 CSV（%s），本節另含完整表。</p>', "en": '<p class="note">The complete decode table is also attached as CSV (%s); this section also contains the complete table.</p>'},
    'html_report.the_complete_decode_table_csv_is_not': {"zh": '<p class="note">完整 decode table 未隨附於本報告，本節另含完整表。</p>', "en": '<p class="note">The complete decode table CSV is not attached to this report; this section contains the complete table.</p>'},
    'html_report.layout_follows_um10204_figure_38_sda_top': {"zh": '<p class="note">排列依 UM10204 Figure 38：SDA（上）、SCL（次）、解碼（最下）。</p>', "en": '<p class="note">Layout follows UM10204 Figure 38: SDA (top), SCL (next), decode (bottom).</p>'},
    'html_report.no_screenshot': {"zh": '<p class="note">無截圖</p>', "en": '<p class="note">No screenshot</p>'},
    'html_report.statistics_do_not_rewrite_single_acquisition_verdicts': {"zh": '<p class="note">統計不改寫單次擷取判定；單次結果表維持該次的 worst 值。</p>', "en": '<p class="note">Statistics do not rewrite single-acquisition verdicts; the single-acquisition result table keeps that acquisition worst values.</p>'},
    'html_report.measured_values_are_worst_instance_values_smallest': {"zh": '<p class="note">量測值為 worst 實例值（單次擷取內 margin 最小者）；%str／tf 分通道 4 列為同一批實例依 SCL／SDA 拆分的 worst 明細，限值同合併列。無實例的通道顯示 n/a，不以合併值代替。</p>', "en": '<p class="note">Measured values are worst-instance values (smallest margin within the acquisition); %sthe 4 per-channel tr/tf rows are worst details of the same instances split by SCL/SDA, with the same limits as the combined rows. A channel with no instance shows n/a; the combined value is never substituted.</p>'},
    'html_report.modified_limits_s': {"zh": '<p class="note">＊ 已修改限值：%s。</p>', "en": '<p class="note">* Modified limits: %s.</p>'},
    'html_report.of_d_items_pass_d_fail_d': {"zh": '<p><strong>%d 項中 <span class="pass">Pass %d</span>／<span class="failtxt">Fail %d</span>／<span class="natxt">n/a %d</span></strong>（tr／tf 分通道 4 列為拆分明細，不計入 %d 項）</p>', "en": '<p><strong>Of %d items: <span class="pass">Pass %d</span> / <span class="failtxt">Fail %d</span> / <span class="natxt">n/a %d</span></strong> (the 4 per-channel tr/tf rows are split details and are not counted in the %d items)</p>'},
    'html_report.dut_id_s': {"zh": '<p>DUT 編號：%s</p>', "en": '<p>DUT ID: %s</p>'},
    'html_report.source_s': {"zh": '<p>來源：%s</p>', "en": '<p>Source: %s</p>'},
    'html_report.all_items_pass': {"zh": '<p>全部通過。</p>', "en": '<p>All items pass.</p>'},
    'html_report.all_selected_items_pass': {"zh": '<p>勾選項目全部通過。</p>', "en": '<p>All selected items pass.</p>'},
    'html_report.sampling_uncertainty_sample_interval_s_this_acquisition': {"zh": '<p>取樣不確定度：取樣間隔 %s，本擷取 tr／tf 無不確定度標示。</p>', "en": '<p>Sampling uncertainty: sample interval %s; this acquisition tr/tf carry no uncertainty flag.</p>'},
    'html_report.no_execution_log_provided': {"zh": '<p>執行紀錄未提供。</p>', "en": '<p>No execution log provided.</p>'},
    'html_report.customer_s': {"zh": '<p>客戶：%s</p>', "en": '<p>Customer: %s</p>'},
    'html_report.this_report_includes_d_13_items_unchecked': {"zh": '<p>本次報告包含 %d/13 項；未勾選項目：%s。總判定只計算勾選項目。</p>', "en": '<p>This report includes %d/13 items; unchecked items: %s. The overall verdict counts checked items only.</p>'},
    'html_report.total_transactions_in_this_acquisition_d_d': {"zh": '<p>本次擷取交易總數：%d（%d Packets Decoded）；位元組總數：%d</p>', "en": '<p>Total transactions in this acquisition: %d (%d Packets Decoded); total bytes: %d</p>'},
    'html_report.no_fail_items_d_n_a_items': {"zh": '<p>無 Fail 項；n/a %d 項未判定（見排除項目註記）。</p>', "en": '<p>No Fail items; %d n/a items were not judged (see exclusion notes).</p>'},
    'html_report.none': {"zh": '<p>無。</p>', "en": '<p>None.</p>'},
    'html_report.source_not_recorded_cannot_confirm_this_is': {"zh": '來源未記錄 — 無法確認是否為實機量測', "en": 'Source not recorded - cannot confirm this is a live measurement'},
    'html_report.offline_test_double_offline_test_double_not': {"zh": '離線測試替身 OFFLINE TEST DOUBLE（非實機量測）', "en": 'Offline test double OFFLINE TEST DOUBLE (not a live measurement)'},
    'html_report.index_start_time_address_h_data_h': {"zh": '<table><thead><tr><th>Index</th><th>Start Time</th><th>Address (h)</th><th>Data (h)</th><th>Ack (h)</th><th>Error</th><th>對照狀態</th></tr></thead><tbody>', "en": '<table><thead><tr><th>Index</th><th>Start Time</th><th>Address (h)</th><th>Data (h)</th><th>Ack (h)</th><th>Error</th><th>Cross-check status</th></tr></thead><tbody>'},
    'html_report.related_fail_items': {"zh": '<th>對應 Fail 項</th>', "en": '<th>Related Fail items</th>'},
    'html_report.cross_check_status': {"zh": '<th>對照狀態</th></tr></thead><tbody>', "en": '<th>Cross-check status</th></tr></thead><tbody>'},
    'html_report.bus_decode_setup': {"zh": 'Bus 解碼設定', "en": 'Bus decode setup'},
    'html_report.bus_trigger_availability_check': {"zh": 'Bus 觸發可用性確認', "en": 'Bus trigger availability check'},
    'html_report.edge_fallback_trigger_ch1_scl_rising_edge': {"zh": 'Edge 觸發（CH1 SCL 上升緣）', "en": 'Edge trigger (CH1 SCL rising edge)'},
    'html_report.live_capture_data_report_regenerated_offline_not': {"zh": 'Live 擷取資料（報告離線重新產生，非新的 live 量測）', "en": 'Live capture data (report regenerated offline, not a new live measurement)'},
    'html_report.live_measurement_oscilloscope_live_acquisition': {"zh": 'Live 量測（示波器即時擷取）', "en": 'Live measurement (oscilloscope live acquisition)'},
    'html_report.pass_d_items_no_fail_d_n': {"zh": 'Pass %d 項、無 Fail；n/a %d 項未判定', "en": 'Pass %d items, no Fail; %d n/a items not judged'},
    'html_report.start_condition_trigger_no_address_data_specified': {"zh": 'START 條件觸發（未指定位址／資料）', "en": 'START condition trigger (no address/data specified)'},
    'html_report.n_a_not_judged': {"zh": 'n/a（未判定）', "en": 'n/a (not judged)'},
    'html_report.worst_instance_zoom_images_one_per_item': {"zh": 'worst 實例 zoom 圖（每項一張，本報告已內嵌）', "en": 'Worst-instance zoom images (one per item, embedded in this report)'},
    'html_report.match': {"zh": '一致', "en": 'Match'},
    'html_report.mismatch': {"zh": '不一致', "en": 'Mismatch'},
    'html_report.not_available': {"zh": '不可用', "en": 'Not available'},
    'html_report.not_applicable_offline_file_no_instrument_channel': {"zh": '不適用（離線檔案）', "en": 'Not applicable (offline file)'},
    'html_report.event_table_retrieval': {"zh": '事件表取得', "en": 'Event table retrieval'},
    'html_report.event_table_cross_check': {"zh": '事件表對照', "en": 'Event table cross-check'},
    'html_report.event_table_cross_check_python_s_bytes': {"zh": '事件表對照：Python %s 位元組 vs 示波器 %s 位元組，一致：%s；不一致：%s', "en": 'Event table cross-check: Python %s bytes vs oscilloscope %s bytes, match: %s; mismatches: %s'},
    'html_report.event_table_cross_check_not_cross_verified': {"zh": '事件表對照：未經示波器解碼交叉驗證', "en": 'Event table cross-check: not cross-verified against oscilloscope decode'},
    'html_report.address_0x_02x': {"zh": '位址 0x%02X', "en": 'address 0x%02X'},
    'html_report.below_the_lower_limit_s_s': {"zh": '低於下限 %s %s', "en": 'below the lower limit %s %s'},
    'html_report.instrument_identification': {"zh": '儀器識別', "en": 'Instrument identification'},
    'html_report.instrument_default_setup': {"zh": '儀器預設設定', "en": 'Instrument default setup'},
    'html_report.built_in_measurement_cross_check': {"zh": '內建量測交叉比對', "en": 'Built-in measurement cross-check'},
    'html_report.sample_rate_g_gs_s': {"zh": '取樣率 %g GS/s', "en": 'sample rate %g GS/s'},
    'html_report.sample_interval': {"zh": '取樣間隔', "en": 'sample interval'},
    'html_report.sample_interval_s': {"zh": '取樣間隔 %s', "en": 'sample interval %s'},
    'html_report.available': {"zh": '可用', "en": 'Available'},
    'html_report.no': {"zh": '否', "en": 'No'},
    'html_report.single_acquisition': {"zh": '單次擷取', "en": 'Single acquisition'},
    'html_report.report_generated_s': {"zh": '報告產生：%s', "en": 'Report generated: %s'},
    'html_report.failed': {"zh": '失敗', "en": 'Failed'},
    'html_report.done': {"zh": '完成', "en": 'Done'},
    'html_report.done_partially_degraded': {"zh": '完成（部分降級）', "en": 'Done (partially degraded)'},
    'html_report.complete_decode_table_all_transactions': {"zh": '完整 decode table（全部交易）', "en": 'Complete decode table (all transactions)'},
    'html_report.complete_measurement_data_all_instances_excluded_instances': {"zh": '完整量測數據（含全部實例、排除實例、溯源、執行紀錄）', "en": 'Complete measurement data (all instances, excluded instances, traceability, execution log)'},
    'html_report.no_corresponding_packet_before_the_instance_capture': {"zh": '實例之前無對應封包（擷取片段）', "en": 'No corresponding packet before the instance (capture fragment)'},
    'html_report.instance_does_not_correspond_to_a_decoded': {"zh": '實例未對應到已解碼封包', "en": 'Instance does not correspond to a decoded packet'},
    'html_report.instance_has_no_anchor_time': {"zh": '實例無錨點時間', "en": 'Instance has no anchor time'},
    'html_report.instance_falls_outside_transactions_idle_interval_or': {"zh": '實例落在交易外（閒置區間或擷取片段）', "en": 'Instance falls outside transactions (idle interval or capture fragment)'},
    'html_report.project_i2c_automated_measurement_on_tektronix_mso46b': {"zh": '專案：I2C automated measurement on Tektronix MSO46B', "en": 'Project: I2C automated measurement on Tektronix MSO46B'},
    'html_report.packet_d': {"zh": '所屬封包 #%d', "en": 'Packet #%d'},
    'html_report.licence_s_bus_trigger_s': {"zh": '授權：%s；Bus 觸發：%s', "en": 'Licence: %s; Bus trigger: %s'},
    'html_report.licence_unconfirmed_licence_not_queried_bus_trigger': {"zh": '授權：未確認（不查驗授權）；Bus 觸發：%s（實際設定驗證；授權來源未確認）', "en": 'Licence: unconfirmed (licence not queried); Bus trigger: %s (verified by actual setup; licence source unconfirmed)'},
    'html_report.capture_name_s': {"zh": '擷取名稱：%s', "en": 'Capture name: %s'},
    'html_report.acquisition_conditions_re_applied': {"zh": '擷取條件重新套用', "en": 'Acquisition conditions re-applied'},
    'html_report.disconnect': {"zh": '斷線', "en": 'Disconnect'},
    'html_report.yes': {"zh": '是', "en": 'Yes'},
    'html_report.timebase_g_s_div': {"zh": '時基 %g µs/div', "en": 'timebase %g µs/div'},
    'html_report.not_checked': {"zh": '未查驗', "en": 'Not checked'},
    'html_report.not_cross_verified_against_oscilloscope_decode': {"zh": '未經示波器解碼交叉驗證', "en": 'Not cross-verified against oscilloscope decode'},
    'html_report.not_recorded': {"zh": '未記錄', "en": 'Not recorded'},
    'html_report.this_unit_i2c_decode_trigger_capability_comes': {"zh": '本機 I2C 解碼／觸發能力來自 DEMO-LICENCE 展示授權；正式歸屬（是否等同 SUP4-SREMBD）屬 Phase 3 待辦，本報告不作結論。', "en": 'This unit I2C decode/trigger capability comes from the DEMO-LICENCE demo licence; formal attribution (whether it equals SUP4-SREMBD) is a Phase 3 item and this report draws no conclusion.'},
    'html_report.no_s_edge_instance_in_this_acquisition': {"zh": '本次擷取無 %s 邊緣實例', "en": 'No %s edge instance in this acquisition'},
    'html_report.no_measurable_instance_in_this_acquisition': {"zh": '本次擷取無可量測實例', "en": 'No measurable instance in this acquisition'},
    'html_report.standard_um10204_rev_7_0_table_11': {"zh": 'UM10204 Rev. 7.0 Table 11（%s 模式）', "en": 'UM10204 Rev. 7.0 Table 11 (%s mode)'},
    'html_report.standard_custom_spec_s_copied_from_um10204': {"zh": '自訂規格：%s（複製自 UM10204 Rev. 7.0 Table 11 後修改；非 UM10204 官方限值）', "en": 'Custom spec: %s (copied from UM10204 Rev. 7.0 Table 11 and modified; not official UM10204 limits)'},
    'html_report.horizontal_record_length_setup': {"zh": '水平／記錄長度設定', "en": 'Horizontal / record-length setup'},
    'html_report.waveform_retrieval': {"zh": '波形取得', "en": 'Waveform retrieval'},
    'html_report.flow_step': {"zh": '流程步驟', "en": 'Flow step'},
    'html_report.cursors_and_screenshot': {"zh": '游標與截圖', "en": 'Cursors and screenshot'},
    'html_report.none_2': {"zh": '無', "en": 'None'},
    'html_report.cannot_trace_instance_falls_outside_transactions_idle': {"zh": '無法溯源：實例落在交易外（閒置區間或擷取片段）', "en": 'Cannot trace: instance falls outside transactions (idle interval or capture fragment)'},
    'html_report.no_limit': {"zh": '無限值', "en": 'No limit'},
    'html_report.status_not_recorded': {"zh": '狀態未記錄', "en": 'Status not recorded'},
    'html_report.skipped': {"zh": '略過', "en": 'Skipped'},
    'html_report.result_table_13_core_items_value_for': {"zh": '結果表（13 核心項，與本報告逐值一致；分通道 4 列見本報告結果表）', "en": 'Result table (13 core items, value-for-value consistent with this report; the 4 per-channel rows are in this report result table)'},
    'html_report.auto_setup_confirmation': {"zh": '自動設定與設定確認', "en": 'Autoset and setup confirmation'},
    'html_report.trigger_condition_not_recorded': {"zh": '觸發條件未記錄', "en": 'Trigger condition not recorded'},
    'html_report.record_length_d_points': {"zh": '記錄長度 %s 點', "en": 'record length %s points'},
    'html_report.setup_cleanup': {"zh": '設定清理', "en": 'Setup cleanup'},
    'html_report.warning_the_record_length_limit_coarsened_the': {"zh": '※ 警告：記錄長度上限使取樣間隔退化', "en": 'Warning: the record-length limit coarsened the sample interval'},
    'html_report.data': {"zh": '資料 ', "en": 'data '},
    'html_report.above_the_upper_limit_s_s': {"zh": '超過上限 %s %s', "en": 'above the upper limit %s %s'},
    'html_report.the_packet_containing_the_crossed_stop_is': {"zh": '跨越的 STOP 所屬封包不在本次擷取內', "en": 'The packet containing the crossed STOP is not in this acquisition'},
    'html_report.software_version_s': {"zh": 'I2C 電氣量測 %s', "en": 'I2C Electrical Measurement %s'},
    'html_report.channel_setup_ch1_scl_ch2_sda': {"zh": '通道設定（CH1 SCL、CH2 SDA）', "en": 'Channel setup (CH1 SCL, CH2 SDA)'},
    'html_report.measurement_level_setup': {"zh": '量測位準設定', "en": 'Measurement-level setup'},
    'html_report.measured_value_s_s_is_below_the': {"zh": '量測值 %s %s 低於下限 %s %s，差距 %s %s', "en": 'Measured value %s %s is below the lower limit %s %s by %s %s'},
    'html_report.measured_value_s_s_exceeds_the_upper': {"zh": '量測值 %s %s 超過上限 %s %s，差距 %s %s', "en": 'Measured value %s %s exceeds the upper limit %s %s by %s %s'},
    'html_report.original_spec_complete_measurement_data_at_measurement': {"zh": '量測當下原版完整量測數據（含全部實例、溯源、執行紀錄；判定為原版規格，與本報告可能不一致）', "en": 'Original-spec complete measurement data at measurement time (all instances, traceability, execution log; judged under the original spec and may differ from this report)'},
    'html_report.the_original_spec_result_table_csv_at': {"zh": '量測當下原版結果表 CSV（13 核心項）與本報告可能不一致，一致的結果表請另行匯出 CSV；', "en": 'The original-spec result-table CSV at measurement time (13 core items) may differ from this report; export the CSV separately for a consistent result table; '},
    'html_report.original_spec_result_table_at_measurement_time': {"zh": '量測當下原版結果表（13 核心項）；匯出前已編輯規格或勾選測項，與本報告可能不一致，一致的結果表請另行匯出 CSV', "en": 'Original-spec result table at measurement time (13 core items); the spec was edited or items were selected before export, so it may differ from this report -- export the CSV separately for a consistent result table'},
    'html_report.the_measurement_record_contains_no_per_channel': {"zh": '量測紀錄未含分通道實例明細，無法計算分通道 worst（不以合併值代替）', "en": 'The measurement record contains no per-channel instance detail, so the per-channel worst cannot be computed (the combined value is not substituted)'},
    'html_report.d_limits_modified_marked_in_the_table': {"zh": '（%d 項限值已修改，表中以 ＊ 標示，原版值見結果表註記）', "en": ' (%d limits modified, marked * in the table; original values in the result-table note)'},
    'html_report.event_table_retrieval_failed_no_oscilloscope_decode': {"zh": '（事件表取得失敗，未做示波器解碼交叉驗證，量測繼續）', "en": ' (event table retrieval failed; no oscilloscope-decode cross-verification; measurement continued)'},
    'html_report.same_worst_instance_as_the_combined_row': {"zh": '（同合併列 worst 實例）', "en": ' (same worst instance as the combined row)'},
    'html_report.actual_d_points_target_d_points': {"zh": '實際 %s 點，目標 %s 點', "en": 'actual %s points, target %s points'},
    'html_report.licence_source_s': {"zh": '（授權來源：%s）', "en": ' (licence source: %s)'},
    'html_report.no_matching_transaction_within_the_time_limit': {"zh": '（時限內無符合條件的交易，請檢查接線／觸發條件／DUT 是否發送）', "en": ' (no matching transaction within the time limit; check cabling / trigger condition / whether the DUT is transmitting)'},
    'html_report.see_the_measurements_json_execution_log_for': {"zh": '（詳細原因見 measurements JSON 執行紀錄）', "en": ' (see the measurements JSON execution log for details)'},
    'html_report.part_of_the_channel_setup_was_not': {"zh": '（通道設定部分未接受，沿用儀器現值繼續）', "en": ' (part of the channel setup was not accepted; continued with current instrument values)'},
    'html_report.limits_identical_to_the_um10204_original': {"zh": '（限值與 UM10204 原版相同）', "en": ' (limits identical to the UM10204 original)'},
    'html_report.7_bit_address_0x_02x': {"zh": '，7 位元位址 0x%02X', "en": ', 7-bit address 0x%02X'},
    'html_report.direction_s': {"zh": '，方向 %s', "en": ', direction %s'},
    'html_report.data_s': {"zh": '，資料 %s', "en": ', data %s'},
    'html_report.s_not_in_measurement_scope_excluded_by': {"zh": '；%s 不在量測範圍（已定案排除）', "en": '; %s not in measurement scope (excluded by ruling)'},
    'html_report.fail_reason_s_2': {"zh": '；FAIL 原因：%s', "en": '; FAIL reason: %s'},
    'html_report.hs_limits_use_the_100_pf_column': {"zh": '；Hs 限值取 100 pF 欄', "en": '; Hs limits use the 100 pF column'},
    'html_report.fallback_reason_s': {"zh": '；fallback 原因：%s', "en": '; fallback reason: %s'},
    'html_report.actual_dt_3g_ns_target_3g_ns': {"zh": '實際 dt %.3g ns，目標 %.3g ns', "en": 'actual dt %.3g ns, target %.3g ns'},
    'html_report.this_model_has_not_yet_been_verified': {"zh": '；此型號尚未實機驗證', "en": '; this model has not yet been verified on real hardware'},
    'html_report.that_byte_ack_nack_s': {"zh": '該位元組 ACK／NACK：%s', "en": 'that byte ACK/NACK: %s'},
    'registry.hs_mode_limits_are_not_yet_included': {"zh": 'Hs 模式限值尚未納入，暫無法量測（需支援 Hs 的裝置與限值確認）', "en": 'Hs mode limits are not yet included; cannot measure yet (needs a device supporting Hs and confirmed limits)'},
    'registry.long_window_timeout_reserved': {"zh": '長視窗 timeout（預留）', "en": 'Long-window timeout (reserved)'},
    'registry.no_measurable_instance_in_this_acquisition_no': {"zh": '本次擷取無可量測實例，未提供量測值', "en": 'No measurable instance in this acquisition; no measured value provided'},
    'registry.this_acquisition_contains_no_stop_next_start': {"zh": '本次擷取未包含 STOP → 下一個 START，無法量測 tBUF，請延長擷取時間或擷取含兩次交易的波形後重新量測', "en": 'This acquisition contains no STOP -> next START, so tBUF cannot be measured; extend the capture window or capture a waveform containing two transactions and measure again'},
    'registry.this_acquisition_contains_no_start_so_tvd': {"zh": '本次擷取未包含 START，無法量測 tVD，請增加水平刻度（延長擷取時間）以擷取更完整的波形後重新量測', "en": 'This acquisition contains no START, so tVD cannot be measured; increase the horizontal scale (extend the capture window) to capture a more complete waveform and measure again'},
    'registry.no_measurable_tvd_dat_instance_after_start': {"zh": '本次擷取 START 後無可量測 tVD;DAT 實例（第一個 START 之前的片段位元 {count} 個實例已排除），請增加水平刻度（延長擷取時間）以擷取更完整的波形後重新量測', "en": 'No measurable tVD;DAT instance after START in this acquisition ({count} fragment-bit instances before the first START were excluded); increase the horizontal scale (extend the capture window) to capture a more complete waveform and measure again'},
    'registry.no_measurable_tvd_dat_instance_in_this': {"zh": '本次擷取無可量測 tVD;DAT 實例，請增加水平刻度（延長擷取時間）以擷取更完整的波形後重新量測', "en": 'No measurable tVD;DAT instance in this acquisition; increase the horizontal scale (extend the capture window) to capture a more complete waveform and measure again'},
    'registry.no_measurable_tvd_ack_instance_after_start': {"zh": '本次擷取 START 後無可量測 tVD;ACK 實例（第一個 START 之前的片段位元 {count} 個實例已排除），請增加水平刻度（延長擷取時間）以擷取更完整的波形後重新量測', "en": 'No measurable tVD;ACK instance after START in this acquisition ({count} fragment-bit instances before the first START were excluded); increase the horizontal scale (extend the capture window) to capture a more complete waveform and measure again'},
    'registry.no_ack_instance_in_this_acquisition_nack': {"zh": '本次擷取無 ACK 實例（{nack} 個 NACK 實例、{frag} 個片段實例已排除），無法量測 tVD;ACK', "en": 'No ACK instance in this acquisition ({nack} NACK instances and {frag} fragment instances excluded); tVD;ACK cannot be measured'},
    'registry.no_measurable_tvd_ack_instance_in_this': {"zh": '本次擷取無可量測 tVD;ACK 實例，請增加水平刻度（延長擷取時間）以擷取更完整的波形後重新量測', "en": 'No measurable tVD;ACK instance in this acquisition; increase the horizontal scale (extend the capture window) to capture a more complete waveform and measure again'},
    'registry.no_excluded_items_this_time': {"zh": '本次無排除項目。', "en": 'No excluded items this time.'},
    'registry.exclusion_rules_follow_the_um10204_frozen_spec': {"zh": '排除規則見 UM10204 凍結規格；被排除實例不計入判定，但完整保留於 measurements JSON 備查。', "en": 'Exclusion rules follow the UM10204 frozen spec; excluded instances do not count toward the verdict but are kept in full in the measurements JSON for reference.'},
    'registry.o1_record_the_cycle_before_sr_being': {"zh": 'O1 記錄：Sr 前週期系統性偏快約 3.5% 為 DUT 特徵，不調查（Maintainer 2026-12-10 16:50 定案）。', "en": 'O1 record: the cycle before Sr being systematically about 3.5% fast is a DUT characteristic and is not investigated (Maintainer ruling 2026-12-10 16:50).'},
    'registry.hs_mode_limits_use_the_100_pf': {"zh": 'Hs 模式：限值取 100 pF 欄（合成驗證預設）；現行 DUT 不支援 Hs，Hs 驗證以合成波形離線進行（Maintainer 2026-12-10 17:01 定案）。', "en": 'Hs mode: limits use the 100 pF column (synthetic-verification default); the current DUT does not support Hs, so Hs verification is done offline with synthetic waveforms (Maintainer ruling 2026-12-10 17:01).'},
    'registry.if_102_103_152_153_appear_in': {"zh": '若示波器事件表出現 102／103／152／153，並非真實 10-bit 位址，是示波器把 7-bit 0x79 影格渲染為 10-bit 首部；本報告一律以 7-bit 解讀（0x79）為準。', "en": 'If 102/103/152/153 appear in the oscilloscope event table, they are not real 10-bit addresses; the oscilloscope renders the 7-bit 0x79 frame as a 10-bit header. This report always uses the 7-bit interpretation (0x79).'},
    'registry.item_count_excluded_instances_not_counted_toward': {"zh": '{item}：排除實例 {count} 筆，不計入判定，保留於 measurements JSON 備查。', "en": '{item}: {count} excluded instances, not counted toward the verdict, kept in the measurements JSON for reference.'},
    'registry.the_fscl_report_pool_excluded_count_suspected': {"zh": 'fSCL 報告池排除疑似 clock stretching 週期 {count} 筆；被排除週期保留備查，stretching 為允許行為，非違規。', "en": 'The fSCL report pool excluded {count} suspected clock-stretching cycles; excluded cycles are kept for reference -- stretching is permitted behaviour, not a violation.'},
    'registry.tvd_ack_counts_ack_instances_only_this': {"zh": 'tVD;ACK 只計 ACK 實例：本次{parts}（ACK 池 n={n}），排除實例保留於 measurements JSON 備查。', "en": 'tVD;ACK counts ACK instances only: this time {parts} (ACK pool n={n}); excluded instances are kept in the measurements JSON for reference.'},
    'registry.excluded_count_nack': {"zh": '排除 NACK {count} 筆', "en": 'excluded {count} NACK'},
    'registry.excluded_count_capture_fragment_instances': {"zh": '排除擷取片段實例 {count} 筆', "en": 'excluded {count} capture-fragment instances'},
    'registry.tvd_ack_counts_ack_instances_only_excluded': {"zh": 'tVD;ACK 只計 ACK 實例：本次排除 NACK {count} 筆（ACK 池 n={n}），排除實例保留於 measurements JSON 備查。', "en": 'tVD;ACK counts ACK instances only: excluded {count} NACK this time (ACK pool n={n}); excluded instances are kept in the measurements JSON for reference.'},
    'run_live.channel_bandwidth_limit_both_channels_miles_2026': {"zh": "channel bandwidth limit, both channels (Maintainer 2026-12-23): 'full' = no limit (default), '20mhz' = CH<x>:BANdwidth 20 with BANdwidth? readback verification (~20 MHz). Default: the settings file value when --settings is given, else full. The GUI 通道頻寬 option maps to this parameter.", "en": "channel bandwidth limit, both channels (Maintainer 2026-12-23): 'full' = no limit (default), '20mhz' = CH<x>:BANdwidth 20 with BANdwidth? readback verification (~20 MHz). Default: the settings file value when --settings is given, else full. The GUI channel-bandwidth option maps to this parameter."},
    'registry.tbuf_n_a_prompt': {"zh": 'tBUF：n/a。{prompt}', "en": 'tBUF: n/a. {prompt}'},
    'registry.item_n_a_reason': {"zh": '{item}：n/a。{reason}', "en": '{item}: n/a. {reason}'},
    'registry.reason': {"zh": '（{reason}）', "en": ' ({reason})'},

    # -- v34 additions (probe reminder / language switch / MDO34) --
    "gui.probe_reminder_title": {"zh": "探棒校正提醒",
                                "en": "Probe check reminder"},
    "gui.probe_reminder_body": {
        "zh": "開始即時擷取前，請確認 CH1（SCL）與 CH2（SDA）探棒：\n"
              "1. 已做探棒補償校正（probe compensation），方波平坦、無過衝或圓角；\n"
              "2. 探棒衰減設定（如 10×）與示波器通道衰減設定一致；\n"
              "3. 接地線盡量短、接點確實。\n"
              "電壓擺幅異常（如低於 0 V 或高於 VDD 許多）多半來自探棒側，請先檢查探棒再量測。",
        "en": "Before live acquisition, check the CH1 (SCL) and CH2 (SDA) probes:\n"
              "1. Probe compensation has been adjusted (flat square wave, no overshoot or rounding);\n"
              "2. Probe attenuation (e.g. 10x) matches the oscilloscope channel attenuation setting;\n"
              "3. Ground leads are as short as possible with solid contact.\n"
              "An abnormal voltage swing (e.g. well below 0 V or above VDD) usually comes from the probe side -- check the probes before measuring."},
    "gui.probe_reminder_dont_show": {"zh": "不再提醒",
                                     "en": "Do not show again"},
    "gui.probe_reminder_continue": {"zh": "繼續量測",
                                    "en": "Continue measurement"},
    "gui.language_zh": {"zh": "繁體中文", "en": "Traditional Chinese"},
    "gui.language_en": {"zh": "English", "en": "English"},
    "cli.hislip_timing_hint": {
        "zh": "HiSLIP 連不上時的檢查清單（本程式只做 HiSLIP 1.0 明文，不做 2.0 TLS／認證）：\n"
              "  1. 儀器韌體：MSO2/4B/5B v2.30.14 起 HiSLIP 2.0＋保留 1.0；非 B 版 4/5 系列與 MDO3 無 HiSLIP，不在此計時；較舊韌體的 1.0 支援度以實機為準。\n"
              "  2. 儀器端 HiSLIP 1.0（明文）是否啟用、是否被設成只允許安全連線（TLS／認證）——只允許安全連線時本程式無法連。\n"
              "  3. VISA 後端：NI-VISA 5.1 以上支援 HiSLIP（NI 官方 KB，且明言不支援 HiSLIP 2.0）；pyvisa-py（@py）內建 HiSLIP 實作，zeroconf 只影響 HiSLIP 探索（mDNS），手動 resource 連線不需要。\n"
              "  4. 網路：HiSLIP 用 TCP 4880，防火牆／網段是否放行；先用 tools/test_discovery.py --host <IP> 確認 LAN-HiSLIP 列是否可連線。",
        "en": "Checklist when HiSLIP does not connect (this program implements HiSLIP 1.0 plaintext only, not 2.0 TLS/authentication):\n"
              "  1. Instrument firmware: MSO2/4B/5B from v2.30.14 provide HiSLIP 2.0 and retain 1.0; non-B 4/5 Series and MDO3 have no HiSLIP and are not timed here; HiSLIP 1.0 support on older firmware must be verified on the instrument.\n"
              "  2. Whether HiSLIP 1.0 (plaintext) is enabled on the instrument, or it is set to allow secure connections only (TLS/authentication) -- this program cannot connect in secure-only mode.\n"
              "  3. VISA backend: NI-VISA 5.1 and later support HiSLIP (per the official NI KB, which also states HiSLIP 2.0 is not supported); pyvisa-py (@py) includes a HiSLIP implementation, and zeroconf affects only HiSLIP discovery (mDNS), not a manual resource connection.\n"
              "  4. Network: HiSLIP uses TCP 4880; check the firewall/subnet, and first use tools/test_discovery.py --host <IP> to confirm that the LAN-HiSLIP row is reachable."},


    # -- v35 HTML report redesign (compact customer layout) --
    "html_report.offline": {"zh": "離線", "en": "Offline"},
    "html_report.mode_s": {"zh": "%s 模式", "en": "%s mode"},
    "html_report.serial_s": {"zh": "序號 %s", "en": "serial %s"},
    "html_report.firmware_s": {"zh": "韌體 %s", "en": "firmware %s"},
    "html_report.customer_label_s": {"zh": "客戶：%s", "en": "Customer: %s"},
    "html_report.dut_label_s": {"zh": "DUT 編號：%s", "en": "DUT ID: %s"},
    "html_report.this_report_includes_d_13_items": {
        "zh": "本次報告包含 %d/13 項",
        "en": "This report includes %d/13 items"},
    "html_report.unchecked_items_s": {
        "zh": "未包含：%s", "en": "not included: %s"},
    "html_report.cond_instrument": {"zh": "儀器", "en": "Instrument"},
    "html_report.cond_channels": {"zh": "通道", "en": "Channels"},
    "html_report.cond_capture": {"zh": "擷取", "en": "Capture"},
    "html_report.cond_trigger": {"zh": "觸發", "en": "Trigger"},
    "html_report.cond_standard": {"zh": "標準", "en": "Standard"},
    "html_report.connection_s": {"zh": "%s 連線", "en": "%s connection"},
    "html_report.bandwidth_limit_s": {
        "zh": "頻寬限制 %s", "en": "bandwidth limit %s"},
    "html_report.capture_window_us": {
        "zh": "%g µs 窗口", "en": "%g µs window"},
    "html_report.limits_source_table_11_official": {
        "zh": "限值來源：UM10204 Table 11 official 限值",
        "en": "limits source: UM10204 Table 11 official limits"},
    "html_report.limits_source_custom_s": {
        "zh": "限值來源：自訂規格：%s（＊ 為已修改限值，原版值見結果表註記）",
        "en": "limits source: custom spec: %s (* marks modified limits; original values in the result-table note)"},
    "html_report.result_note_worst": {
        "zh": "量測值為單次擷取內 worst 實例（margin 最小者）",
        "en": "Measured values are the worst instance in the acquisition (smallest margin)"},
    "html_report.result_note_per_channel": {
        "zh": "%s 分通道：%s（限值同合併列；無實例的通道為 n/a）",
        "en": "%s per channel: %s (same limits as the combined row; a channel with no instance is n/a)"},
    "html_report.result_note_na": {"zh": "%s：n/a。%s", "en": "%s: n/a. %s"},
    "html_report.decode_heading": {"zh": "<h2>Decode</h2>", "en": "<h2>Decode</h2>"},
    "html_report.decode_no_errors": {
        "zh": "<p class=\"note\">無 decode 錯誤（%d 列）。</p>",
        "en": "<p class=\"note\">No decode errors (%d rows).</p>"},
    "html_report.decode_error_summary": {
        "zh": "<p class=\"note\">Decode 錯誤彙總：%s</p>",
        "en": "<p class=\"note\">Decode error summary: %s</p>"},
    "gui_app.decode_no_errors": {
        "zh": "無 decode 錯誤（%d 列）",
        "en": "No decode errors (%d rows)"},
    "gui_app.decode_radix": {
        "zh": "進制", "en": "Radix"},
    "gui_app.decode_radix_note": {
        "zh": "目前 %s（CSV/報告固定 Hex）",
        "en": "Now %s (CSV/report fixed Hex)"},
    "html_report.decode_radix_note": {
        "zh": "<p class=\"note\">Decode 表固定以 Hex 顯示（GUI 進制切換不影響報告與 CSV）。</p>",
        "en": "<p class=\"note\">Decode table is fixed in Hex (the GUI radix switch does not affect the report or CSV).</p>"},
    "html_report.decode_table_head": {
        "zh": "<table><thead><tr><th>Index</th><th>Start Time</th><th>Address (h)</th><th>Data (h)</th><th>Ack (h)</th><th>Error</th></tr></thead><tbody>",
        "en": "<table><thead><tr><th>Index</th><th>Start Time</th><th>Address (h)</th><th>Data (h)</th><th>Ack (h)</th><th>Error</th></tr></thead><tbody>"},
    "html_report.decode_packets_note": {
        "zh": "<p class=\"note\">%d Packets Decoded（共 %d bytes）。</p>",
        "en": "<p class=\"note\">%d Packets Decoded (%d bytes total).</p>"},
    "html_report.decode_none_note": {
        "zh": "<p class=\"note\">0 Packets Decoded（本次擷取無封包）。</p>",
        "en": "<p class=\"note\">0 Packets Decoded (no packets in this acquisition).</p>"},
    "html_report.appendix_worst_intro": {
        "zh": "<p class=\"note\">每項 worst 實例的限值、時間、所屬交易與 zoom 圖；完整實例數據見隨附 measurements JSON。</p>",
        "en": "<p class=\"note\">Limits, time, owning transaction and zoom image for each worst instance; complete instance data is in the attached measurements JSON.</p>"},
    "html_report.transaction_index_d": {
        "zh": "所屬交易 Index %d", "en": "Transaction Index %d"},
    "html_report.transaction": {"zh": "所屬交易", "en": "Transaction"},
    "html_report.back_to_result_table": {
        "zh": "<p class=\"nav\"><a href=\"#results\">回結果表</a></p>",
        "en": "<p class=\"nav\"><a href=\"#results\">Back to result table</a></p>"},
    "html_report.exclusion_heading": {
        "zh": "<h3>排除項目註記</h3>", "en": "<h3>Exclusion notes</h3>"},
    "html_report.exclusion_fscl_stretch": {
        "zh": "fSCL 排除疑似 clock stretching 週期（stretching 為允許行為，非違規）",
        "en": "fSCL excludes suspected clock-stretching cycles (stretching is permitted behaviour, not a violation)"},
    "html_report.exclusion_tvdack_ack_only": {
        "zh": "tVD;ACK 只計 ACK 實例，NACK 與擷取片段實例不計入判定",
        "en": "tVD;ACK counts ACK instances only; NACK and capture-fragment instances do not count toward the verdict"},
    "html_report.exclusion_generic": {
        "zh": "部分測項有排除實例，不計入判定",
        "en": "Some items have excluded instances that do not count toward the verdict"},
    "html_report.exclusion_none": {
        "zh": "本次無排除項目。", "en": "No excluded items this time."},
    "html_report.exclusion_json_note": {
        "zh": "被排除實例不計入判定；完整實例與排除數據保留於 measurements JSON。",
        "en": "Excluded instances do not count toward the verdict; complete instance and exclusion data is kept in the measurements JSON."},
    "html_report.sentence_end": {"zh": "。", "en": "."},
    "html_report.attached_files_s": {
        "zh": "隨附檔案：%s", "en": "Attached files: %s"},
    "html_report.attached_may_differ_note": {
        "zh": "量測當下原版結果表（13 核心項）與本報告可能不一致，一致的結果表請另行匯出 CSV",
        "en": "The original-spec result table at measurement time (13 core items) may differ from this report; export the CSV separately for a consistent result table"},
    "html_report.offline_file_no_instrument": {
        "zh": "離線檔案（無儀器連線）",
        "en": "Offline file (no instrument connection)"},
    "html_report.capture_duration_us": {
        "zh": "擷取長度 %g µs", "en": "capture length %g µs"},
    "sep.dot": {"zh": " · ", "en": " · "},
    "sep.sentence": {"zh": "。", "en": ". "},

    # -- separators / punctuation formats (zh fullwidth, en ASCII) --
    "sep.list": {"zh": "、", "en": ", "},
    "sep.semicolon": {"zh": "；", "en": "; "},
    "sep.colon": {"zh": "：", "en": ": "},
    "sep.slash": {"zh": "／", "en": "/"},
    "sep.comma": {"zh": "，", "en": ", "},
    "fmt.colon_pair": {"zh": "%s：%s", "en": "%s: %s"},
    "fmt.paren_pair": {"zh": "%s（%s）", "en": "%s (%s)"},
    "fmt.paren_pair_suffix": {"zh": "%s（%s）%s", "en": "%s (%s)%s"},
    "fmt.paren": {"zh": "（%s）", "en": " (%s)"},
    "fmt.paren_close": {"zh": "）", "en": ")"},
    "fmt.modified_mark": {"zh": "＊", "en": "*"},
    "fmt.label_resource": {"zh": "%s\u3000%s", "en": "%s  %s"},
    "gui_app.vdd_label": {"zh": "VDD (V)：", "en": "VDD (V):"},
    "gui_app.thresholds_label": {
        "zh": "VIL = %.2f V\u3000VIH = %.2f V",
        "en": "VIL = %.2f V  VIH = %.2f V"},
    "html_report.pass_limits_line": {
        "zh": "<li>Pass Limits：%s</li>",
        "en": "<li>Pass Limits: %s</li>"},
    "html_report.fail_summary_line": {
        "zh": '<li><span class="failtxt"><a href="#%s">%s</a> — %s %s（Fail）</span>%s</li>',
        "en": '<li><span class="failtxt"><a href="#%s">%s</a> - %s %s (Fail)</span>%s</li>'},
    "html_report.decode_threshold_value": {
        "zh": "%g V（0.5×VDD）", "en": "%g V (0.5xVDD)"},
    "html_report.modified_note_line": {
        "zh": "<li>＊ %s</li>", "en": "<li>* %s</li>"},
    "html_report.cross_capture_worst_line": {
        "zh": "<li>%s：%s（%s，%.3f µs，margin %.4g）</li>",
        "en": "<li>%s: %s (%s, %.3f µs, margin %.4g)</li>"},

    # -- v36 sampling note, customer wording (appendix only;
    #    verdict cell stays plain Pass/Fail/n/a) --
    "html_report.sampling_note_s": {
        "zh": "<li>取樣說明：%s</li>",
        "en": "<li>Sampling note: %s</li>"},
    "html_report.unc_edge_faster_than_interval": {
        "zh": "%s：邊緣快於取樣間隔（取樣間隔 %s），顯示的量測值 %s %s 為估計值；即使計入取樣間隔的不確定度，量測值仍%s，Fail 判定不受影響。",
        "en": "%s: the edge is faster than the sample interval (%s), so the reported value %s %s is an estimate; even allowing for one sample interval of uncertainty, the value is still %s, so the Fail verdict is unaffected."},
    "html_report.unc_edge_within_interval": {
        "zh": "%s：邊緣快於取樣間隔，在一個取樣間隔內完成（取樣間隔 %s），實際邊緣時間小於取樣間隔，仍%s；顯示的量測值 %s %s 為估計值，Fail 判定不受影響。",
        "en": "%s: the edge is faster than the sample interval and completes within one sample interval (%s), so the actual edge time is shorter than the sample interval and still %s; the reported value %s %s is an estimate, and the Fail verdict is unaffected."},
    "html_report.unc_value_estimate": {
        "zh": "%s：顯示的量測值 %s %s 為估計值（取樣間隔 %s）；即使計入一個取樣間隔的不確定度，量測值仍%s，Fail 判定不受影響。",
        "en": "%s: the reported value %s %s is an estimate (sample interval %s); even allowing for one sample interval of uncertainty, the value is still %s, so the Fail verdict is unaffected."},
    "html_report.unc_close_to_limit": {
        "zh": "%s：量測值 %s %s 距%s 僅 %s %s，差距小於取樣解析度可分辨的範圍（兩個取樣間隔；取樣間隔 %s）；在此取樣率下尚不能確認判定是否成立，建議提高取樣率後重測。結果表判定維持原量測判定。",
        "en": "%s: the measured value %s %s, against the %s, leaves a gap of only %s %s, smaller than the sampling resolution can distinguish (two sample intervals; sample interval %s); at this sample rate the verdict cannot yet be confirmed, so retesting at a higher sample rate is recommended. The result-table verdict remains the original measurement verdict."},
    "html_report.lower_limit_s_s": {
        "zh": "下限 %s %s", "en": "lower limit %s %s"},
    "html_report.upper_limit_s_s": {
        "zh": "上限 %s %s", "en": "upper limit %s %s"},

    # -- v37 SMBus protocol --
    "gui_app.smbus_speed_class": {
        "zh": "裝置最高速度級（依 DUT 額定，非目前 bus 頻率）",
        "en": "Device maximum speed class (per DUT rating, not the current bus frequency)"},
    "gui_app.smbus_speed_class_hint": {
        "zh": "限值依裝置最高額定速度級：bus 跑 100 kHz 但裝置額定 400 kHz 時選 400 kHz，否則 tLOW／tHD;STA／tSU;STA 會以 100 kHz 級限值誤判 Fail。",
        "en": "Limits follow the device maximum rated class: a 400 kHz-rated device on a 100 kHz bus must use the 400 kHz class, otherwise tLOW / tHD;STA / tSU;STA are judged against 100 kHz-class limits and falsely Fail."},
    "gui_app.smbus_vih_version": {
        "zh": "VIH 版本", "en": "VIH version"},
    "gui_app.smbus_vih_current": {
        "zh": "1.35 V（3.0 以後）", "en": "1.35 V (3.0 and later)"},
    "gui_app.smbus_vih_legacy": {
        "zh": "2.1 V（2.0 以前舊裝置）",
        "en": "2.1 V (legacy, 2.0 and earlier)"},
    "gui_model.protocol_smbus_speed_s_vih_2f_v": {
        "zh": "協定：SMBus　裝置最高速度級：%s　VIL 0.80 V／VIH %.2f V（固定門檻）",
        "en": "Protocol: SMBus  Device max speed class: %s  VIL 0.80 V / VIH %.2f V (fixed thresholds)"},
    "gui_model.capture_window_must_be_smbus": {
        "zh": "擷取時間須為 400 µs／1 ms／2 ms／50 ms／100 ms",
        "en": "Capture window must be 400 µs / 1 ms / 2 ms / 50 ms / 100 ms"},
    "gui_model.unknown_protocol_s": {
        "zh": "未知協定：%s", "en": "Unknown protocol: %s"},
    "gui_model.unknown_smbus_speed_class_s": {
        "zh": "未知 SMBus 速度級：%s",
        "en": "Unknown SMBus speed class: %s"},
    "gui_model.unknown_smbus_vih_version_s": {
        "zh": "未知 VIH 版本：%s", "en": "Unknown VIH version: %s"},

    # -- v37.2 offline level normalization --
    "gui_app.offline_normalize_levels": {
        "zh": "電位正規化（波形電位未跨門檻時）",
        "en": "Level normalization (when waveform levels do not cross the thresholds)"},
    "gui_app.offline_normalize_levels_hint": {
        "zh": "離線檔電位若未跨 VIL/VIH 門檻（如 reference WFM 電位偏移），勾選後將偵測到的低/高電位映射至 0 V/電源電壓再量測；僅供時序與 decode 驗證，絕對電壓合規不成立，報告會明示。",
        "en": "If an offline file's levels do not cross the VIL/VIH thresholds (e.g. an offset-shifted reference WFM), checking this maps the detected low/high levels to 0 V / rail voltage before measuring; for timing and decode verification only -- absolute-voltage compliance is not established, and the report states this."},
    "gui_app.levels_do_not_cross_thresholds": {
        "zh": "波形電位未跨門檻：時脈低/高 %.2f/%.2f V、資料低/高 %.2f/%.2f V，門檻 VIL %.2f V／VIH %.2f V，因此無封包、測項 n/a。可勾選「電位正規化」後重量，或以正確 offset/衰減重新存檔。",
        "en": "Waveform levels do not cross the thresholds: clock low/high %.2f/%.2f V, data low/high %.2f/%.2f V, thresholds VIL %.2f V / VIH %.2f V -- hence no packets and n/a items. Enable level normalization and re-measure, or re-save with the correct offset/attenuation."},
    # -- v37.5 segment timing (Maintainer 2026-12-30) --
    "gui_app.timing_summary": {
        "zh": "計時 總計 %.2f s；最慢：%s",
        "en": "Timing total %.2f s; slowest: %s"},
    "gui_app.timing_seg_startup": {"zh": "啟動", "en": "startup"},
    "gui_app.timing_seg_discovery": {
        "zh": "儀器搜尋", "en": "discovery"},
    "gui_app.timing_seg_manual_probe": {
        "zh": "手動 IP 探測", "en": "manual IP probe"},
    "gui_app.timing_seg_connect": {"zh": "連線", "en": "connect"},
    "gui_app.timing_seg_scope_setup": {
        "zh": "儀器設定", "en": "scope setup"},
    "gui_app.timing_seg_auto_set": {
        "zh": "Autoset", "en": "Autoset"},
    "gui_app.timing_seg_reapply_setup": {
        "zh": "設定重套", "en": "setup re-apply"},
    "gui_app.timing_seg_trigger_wait": {
        "zh": "觸發等待", "en": "trigger wait"},
    "gui_app.timing_seg_fetch": {
        "zh": "取波形傳輸", "en": "waveform fetch"},
    "gui_app.timing_seg_file_load": {
        "zh": "檔案讀取解析", "en": "file load/parse"},
    "gui_app.timing_seg_level_normalize": {
        "zh": "電位評估正規化", "en": "level assess/normalize"},
    "gui_app.timing_seg_measure_core": {
        "zh": "量測核心", "en": "measurement core"},
    "gui_app.timing_seg_write_outputs": {
        "zh": "輸出寫檔", "en": "write outputs"},
    "gui_app.timing_seg_decode_build": {
        "zh": "decode 建表", "en": "decode build"},
    "gui_app.timing_seg_preview_draw": {
        "zh": "波形預覽繪製", "en": "preview draw"},
    "gui_app.timing_seg_results_render": {
        "zh": "結果頁渲染", "en": "results render"},
    "gui_app.timing_seg_export_csv": {
        "zh": "CSV 匯出", "en": "CSV export"},
    "gui_app.timing_seg_export_png": {
        "zh": "PNG 匯出", "en": "PNG export"},
    "gui_app.timing_seg_export_html": {
        "zh": "HTML 匯出", "en": "HTML export"},
    "gui_app.timing_seg_export_decode_csv": {
        "zh": "decode CSV 匯出", "en": "decode CSV export"},
    "gui_app.levels_normalized_status": {
        "zh": "已電位正規化量測（低/高電位映射至 0/%.1f V）：時序與 decode 驗證用，絕對電壓合規不成立。",
        "en": "Measured with level normalization (low/high mapped to 0/%.1f V): timing and decode verification only; absolute-voltage compliance is not established."},
    "gui_app.smbus_electrical_measurement": {
        "zh": "SMBus 電氣量測", "en": "SMBus Electrical Measurement"},
    "gui_app.smbus_spec_original_label": {
        "zh": "SMBus Specification 3.3.1 原版",
        "en": "SMBus Specification 3.3.1 original"},
    "html_report.level_normalization_note": {
        "zh": "電位正規化：離線檔原始電位未跨門檻，偵測低/高電位（時脈 %.2f/%.2f V、資料 %.2f/%.2f V）已映射至 0/%.1f V 後量測；本報告僅供時序與 decode 驗證，絕對電壓合規不成立",
        "en": "level normalization: the offline file's stored levels did not cross the thresholds; detected low/high levels (clock %.2f/%.2f V, data %.2f/%.2f V) were mapped to 0/%.1f V before measuring; this report is for timing and decode verification only and does not establish absolute-voltage compliance"},
    "html_report.smbus_electrical_verification_report_s": {
        "zh": "<!DOCTYPE html><html lang=\"zh-Hant\"><head><meta charset=\"utf-8\"><title>SMBus 電氣驗證報告 — %s</title>",
        "en": "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>SMBus Electrical Verification Report - %s</title>"},
    "html_report.smbus_electrical_verification_report": {
        "zh": "<h1>SMBus 電氣驗證報告</h1>",
        "en": "<h1>SMBus Electrical Verification Report</h1>"},
    "html_report.standard_smbus_specification_3_3_1": {
        "zh": "SMBus Specification 3.3.1（%s 速度級）",
        "en": "SMBus Specification 3.3.1 (%s speed class)"},
    "html_report.limits_source_smbus_table_2": {
        "zh": "限值來源 SMBus Specification 3.3.1 Table 2",
        "en": "limits source: SMBus Specification 3.3.1 Table 2"},
    "html_report.measurement_levels_smbus_fixed": {
        "zh": "量測位準 VIL 0.80 V／VIH %.2f V（固定門檻）",
        "en": "measurement levels VIL 0.80 V / VIH %.2f V (fixed thresholds)"},
    "html_report.this_report_includes_d_of_d_items": {
        "zh": "本次報告包含 %d/%d 項",
        "en": "This report includes %d/%d items"},
    "html_report.result_table_d_core_items": {
        "zh": "結果表（%d 核心項，與本報告逐值一致）",
        "en": "Result table (%d core items, value-for-value consistent with this report)"},
    "html_report.exclusion_fsmb_non_periodic": {
        "zh": "fSMB 下限只判定週期性時脈，單次非週期延伸週期改由 tLOW:TEXT／tLOW:CEXT／tTIMEOUT 判定",
        "en": "the fSMB lower limit judges periodic clocking only; isolated non-periodic extended cycles are judged by tLOW:TEXT / tLOW:CEXT / tTIMEOUT"},
    "html_report.exclusion_stretch_incomplete": {
        "zh": "未完成的訊息／位元組區間尚無法判定延伸時間",
        "en": "incomplete message/byte segments cannot yet be judged for clock extension"},
    "registry.smbus_fsmb_non_periodic_only": {
        "zh": "本次擷取的時脈週期皆為單次延伸週期，無法判定 fSMB，請延長擷取時間後重新量測",
        "en": "Every clock period in this capture is an isolated extended cycle, so fSMB cannot be judged; extend the capture and measure again"},
    "registry.smbus_text_incomplete": {
        "zh": "本次擷取含未完成的訊息區間（擷取結束時尚未 STOP）且延伸時間尚未超限，無法判定 tLOW:TEXT，請使用長視窗（50 ms 以上）重新擷取",
        "en": "This capture contains an incomplete message segment (no STOP before the capture ended) whose extension has not yet exceeded the limit, so tLOW:TEXT cannot be judged; recapture with a long window (50 ms or more)"},
    "registry.smbus_cext_incomplete": {
        "zh": "本次擷取含未完成的位元組區間且延伸時間尚未超限，無法判定 tLOW:CEXT，請使用長視窗（50 ms 以上）重新擷取",
        "en": "This capture contains an incomplete byte segment whose extension has not yet exceeded the limit, so tLOW:CEXT cannot be judged; recapture with a long window (50 ms or more)"},
    "html_report.smbus_excluded_items_note": {
        "zh": "未列測項：tPOR（電源開啟重置，Table 2 上限 500 ms，無法由 bus 波形判定）；tSPIKE（Table 2，400 kHz／1 MHz 速度級 0–50 ns，為接收端雜訊抑制能力，非波形時序判定，不列測項）。",
        "en": "Items not measured: tPOR (power-on reset, Table 2 max 500 ms; not measurable from a bus waveform); tSPIKE (Table 2, 0-50 ns at the 400 kHz / 1 MHz classes; a receiver noise-suppression capability, not a waveform timing judgement, so it is not a measured item)."},
    "registry.smbus_timeout_ongoing": {
        "zh": "擷取結束時 SCL 仍為低電位且尚未超過 25 ms，無法判定 tTIMEOUT，請使用長視窗（50 ms 以上）重新擷取",
        "en": "SCL is still low at the end of the capture and has not yet exceeded 25 ms, so tTIMEOUT cannot be judged; recapture with a long window (50 ms or more)"},
    "html_report.layout_smbus_smbdat_top": {
        "zh": "<p class=\"note\">排列：SMBDAT（上）、SMBCLK（次）、解碼（最下）。</p>",
        "en": "<p class=\"note\">Layout: SMBDAT (top), SMBCLK (next), decode (bottom).</p>"},
    "html_report.decode_threshold_value_smbus": {
        "zh": "%g V", "en": "%g V"},
    "gui_app.channels_smbclk_ch1_smbdat_ch2": {
        "zh": "通道：SMBCLK = CH1\u3000SMBDAT = CH2",
        "en": "Channels: SMBCLK = CH1  SMBDAT = CH2"},
    "gui_app.thresholds_label_smbus": {
        "zh": "門檻（固定）：VIL 0.80 V／VIH %.2f V",
        "en": "Thresholds (fixed): VIL 0.80 V / VIH %.2f V"},
    "gui_app.spec_smbus_original_read_only": {
        "zh": "規格：SMBus Specification 3.3.1 原版（唯讀）",
        "en": "Spec: SMBus Specification 3.3.1 original (read-only)"},
    "html_report.smbus_dc_scope_line": {
        "zh": "本報告依 SMBus 3.3.1 Table 2 AC 項目判定；Table 3/4 DC 項目需專用測試條件，不在本工具量測範圍。",
        "en": "This report judges the SMBus 3.3.1 Table 2 AC items; the Table 3/4 DC items need dedicated test setups and are outside this tool's measurement scope."},
    "html_report.smbus_decode_table_head": {
        "zh": "<table><thead><tr><th>Start Time</th><th>Protocol Type</th><th>Address(h)</th><th>RD/WR(h)</th><th>Command Code(h)</th><th>Byte Count(h)</th><th>Data_LSB_MSB(h)</th><th>Acknowledgement(h)</th><th>PEC(h)</th><th>Unframed(h)</th><th>Error</th><th>Stop Time</th></tr></thead><tbody>",
        "en": "<table><thead><tr><th>Start Time</th><th>Protocol Type</th><th>Address(h)</th><th>RD/WR(h)</th><th>Command Code(h)</th><th>Byte Count(h)</th><th>Data_LSB_MSB(h)</th><th>Acknowledgement(h)</th><th>PEC(h)</th><th>Unframed(h)</th><th>Error</th><th>Stop Time</th></tr></thead><tbody>"},
    "html_report.smbus_timeout_note": {
        "zh": "tTIMEOUT：Table 2 規格 25 ms（min）／35 ms（max）。25 ms 是裝置可中止／重置的偵測門檻，35 ms 是重置後須能接收 START 的期限，不是合法的 clock low 時間；本工具判定單一 clock low 超過 25 ms 為 bus 層級 timeout event（總判定 Fail、不歸咎單一裝置），結果表 Min/Max 顯示規格範圍 25–35 ms。",
        "en": "tTIMEOUT: Table 2 specifies 25 ms (min) / 35 ms (max). 25 ms is the detect threshold at which devices may abort/reset; 35 ms is the deadline to be ready for a new START, not an allowed clock-low time. This tool judges a single clock low over 25 ms as a bus-level timeout event (overall Fail, no single device blamed); the result table shows the spec range 25-35 ms."},
    "gui_app.smbus_capture_note": {
        "zh": "擷取與解碼沿用 I2C Bus trigger／decode；判定依 SMBus 限值。",
        "en": "Capture and decode use the I2C bus trigger/decode; judgement follows SMBus limits."},
    "gui_app.result_table_d_core_items": {
        "zh": "結果表（%d 核心項，與本報告逐值一致）",
        "en": "Result table (%d core items, value-for-value consistent with this report)"},
    # -- v37.6 speed / custom window / HiSLIP 2.0 switch --
    "gui_model.capture_window_range_i2c": {
        "zh": "擷取時間須為 100 µs–10 ms（固定選項或自訂 µs）",
        "en": "Capture window must be 100 µs - 10 ms (fixed choice or custom µs)"},
    "gui_model.capture_window_range_smbus": {
        "zh": "擷取時間須為 100 µs–200 ms（固定選項或自訂 µs）",
        "en": "Capture window must be 100 µs - 200 ms (fixed choice or custom µs)"},
    "gui_app.custom_capture_window": {
        "zh": "自訂", "en": "Custom"},
    "gui_app.custom_capture_window_hint_i2c": {
        "zh": "自訂欄位填 µs（100–10000），填入即採用；點數上限 3.125M，寬窗 dt 變粗會明示。",
        "en": "Custom field in us (100-10000), applied as typed; points cap 3.125M, coarser dt on wide windows is stated."},
    "gui_app.custom_capture_window_hint_smbus": {
        "zh": "自訂欄位填 µs（100–200000），填入即採用；點數上限 3.125M（50 ms 以上 1.25M），寬窗 dt 變粗會明示。",
        "en": "Custom field in us (100-200000), applied as typed; points cap 3.125M (1.25M at 50 ms+), coarser dt on wide windows is stated."},
    "gui_app.save_waveform_csv": {
        "zh": "保存波形 CSV（大擷取寫檔約 15–20 秒）",
        "en": "Save waveform CSV (large captures take ~15-20 s to write)"},
    "gui_app.save_waveform_csv_hint": {
        "zh": "預設關閉：量測結果照常產出，只是不留存整段波形 CSV；需要日後重載波形時再開啟。",
        "en": "Off by default: results are produced as usual, only the full waveform CSV is not retained; enable it to reload the waveform later."},
    "gui_app.hislip2_enabled": {
        "zh": "HiSLIP 2.0（LAN）",
        "en": "HiSLIP 2.0 (LAN)"},
    "gui_app.hislip2_hint": {
        "zh": "預設關閉，LAN 走 VXI-11 且不探測 HiSLIP。開啟後以 LAN 連接優先走 HiSLIP 2.0。使用條件：示波器 HiSLIP Encryption 改成 Controlled by client、韌體 v2.30 以上、適用 MSO4B／MSO5B／MSO6B series；Mandatory（需 TLS）會 fallback VXI-11 並明示。是否開啟由用戶決定。",
        "en": "Off by default: LAN uses VXI-11 and HiSLIP is not probed. When enabled, LAN connections prefer HiSLIP 2.0. Requirements: scope HiSLIP Encryption set to Controlled by client, firmware v2.30 or later, MSO4B / MSO5B / MSO6B series; Mandatory (TLS required) falls back to VXI-11 and says so. Enabling it is the user's choice."},
    "gui_app.hislip_fallback_short": {
        "zh": "HiSLIP 需 TLS 或未接受明文，已 fallback VXI-11",
        "en": "HiSLIP needs TLS or refused plaintext; fell back to VXI-11"},
    "html_report.waveform_retention_csv": {
        "zh": "波形留存：CSV", "en": "waveform retained as CSV"},
    "html_report.waveform_retention_wfm": {
        "zh": "波形留存：WFM", "en": "waveform retained as WFM"},
    "html_report.waveform_retention_none": {
        "zh": "波形留存：未保存波形檔（結果與判定不受影響）",
        "en": "waveform file not retained (results and judgement unaffected)"},

    # -- v37.11 settings three-step clean layout (Maintainer
    # 2026-12-30): step cards, advanced folds, summary bar --
    "gui_app.step1_title": {
        "zh": "1　波形從哪裡來？",
        "en": "1  Where does the waveform come from?"},
    "gui_app.step2_title": {
        "zh": "2　用什麼規格判定？",
        "en": "2  Which spec judges it?"},
    "gui_app.step3_title": {
        "zh": "3　怎麼擷取？",
        "en": "3  How to capture?"},
    "gui_app.adv_conn_title": {
        "zh": "進階連線（手動 IP、HiSLIP 2.0）",
        "en": "Advanced connection (manual IP, HiSLIP 2.0)"},
    "gui_app.adv_spec_title": {
        "zh": "進階：編輯限值／自訂規格",
        "en": "Advanced: edit limits / custom spec"},
    "gui_app.adv_acq_title": {
        "zh": "進階（頻寬、存 CSV、探棒提醒、正規化）",
        "en": "Advanced (bandwidth, CSV, probe, normalization)"},
    "gui_app.step1_conn_hint": {
        "zh": "下拉只選目標，按「連線」後才能即時擷取；中斷立即斷線。",
        "en": "The dropdown only selects a target; press Connect before live capture. Disconnect is immediate."},
    "gui_app.probe_reminder_setting": {
        "zh": "量測前提醒確認探棒補償／衰減",
        "en": "Remind to check probe compensation/attenuation before measuring"},
    "gui_app.summary_missing_connect": {
        "zh": "尚缺：請先在步驟 1 連線儀器",
        "en": "Missing: connect an instrument in step 1 first"},
    "gui_app.summary_missing_file": {
        "zh": "尚缺：請先在步驟 1 選擇波形檔",
        "en": "Missing: select a waveform file in step 1 first"},
    "gui_app.summary_missing_fix": {
        "zh": "尚缺：請修正 %s",
        "en": "Missing: fix %s"},
    "gui_app.summary_ready": {
        "zh": "可開始量測",
        "en": "Ready to measure"},
    "gui_app.summary_spec_s": {
        "zh": "規格 %s",
        "en": "Spec %s"},
    # v37.12 results-page clean layout + non-required items
    "gui_app.locate_fail": {"zh": "定位到失敗點", "en": "Go to failure"},
    "gui_app.remeasure": {"zh": "重新量測", "en": "Measure again"},
    "gui_app.export_menu": {"zh": "匯出…", "en": "Export…"},
    "gui_app.filter_all": {"zh": "全部", "en": "All"},
    "gui_app.filter_fail_only": {"zh": "只看 Fail", "en": "Fail only"},
    "gui_app.limit": {"zh": "限值", "en": "Limit"},
    "gui_app.margin_pct": {"zh": "餘裕 %", "en": "Margin %"},
    "gui_app.no_fail_to_locate": {
        "zh": "沒有 Fail 項目可定位",
        "en": "No Fail item to locate"},
    "gui_app.req_group": {
        "zh": "必測需求", "en": "Requirement"},
    "html_report.req_heading": {
        "zh": "<h2>必測需求（Requirement）</h2>",
        "en": "<h2>Requirement</h2>"},
    "gui_app.sq_group": {
        "zh": "選測",
        "en": "Optional"},
    "gui_app.sq_note": {
        "zh": "選測項目（參考協定分析儀呈現）：無限值、無 Pass/Fail、不影響總判定；匯出預設不含，可在匯出勾選中含入。",
        "en": "Optional items (analyser-style reference): no limit, no Pass/Fail, no effect on the verdict; excluded from exports by default."},
    "gui_app.sq_def_overshoot": {
        "zh": "Overshoot＝最高取樣點超出穩態高電位（≥VIH 取樣中位數）的量。",
        "en": "Overshoot = highest sample minus the steady high level (median of samples at/above VIH)."},
    "gui_app.sq_def_undershoot": {
        "zh": "Undershoot＝穩態低電位（≤VIL 取樣中位數）減最低取樣點的量。",
        "en": "Undershoot = steady low level (median of samples at/below VIL) minus the lowest sample."},
    "gui_app.sq_def_spike": {
        "zh": "Spike Width＝跨越中間門檻 (VIL+VIH)/2、寬度小於 50 ns 的毛刺脈衝最大寬度（50 ns 為觀察門檻、非規格限值；未跨中間門檻的擾動不計）。取樣間隔大於 25 ns 時解析度不足，顯示 n/a；未偵測到顯示 n/a（n=0，非量測值 0）。",
        "en": "Spike Width = widest glitch pulse crossing the mid threshold (VIL+VIH)/2 and narrower than 50 ns (50 ns is an observation threshold, not a spec limit; excursions not crossing the mid threshold are not counted). Sample interval above 25 ns cannot resolve it (n/a); none detected shows n/a (n=0, not a measured 0)."},
    "gui_app.sq_detail": {
        "zh": "%s：%s %s（選測，僅供參考）",
        "en": "%s: %s %s (optional, reference only)"},
    "gui_app.sq_peak": {
        "zh": "峰值 %s V，穩態電位 %s V，位置 %.3f µs",
        "en": "Peak %s V, steady level %s V, at %.3f µs"},
    "gui_app.sq_spikes_found": {
        "zh": "偵測到 %d 個毛刺，最寬者位置 %.3f µs",
        "en": "%d spike(s) detected, widest at %.3f µs"},
    "gui_app.sq_none": {
        "zh": "未偵測到毛刺（n=0，顯示 n/a）",
        "en": "No spike detected (n=0, shown as n/a)"},
    "gui_app.sq_na_dt": {
        "zh": "取樣間隔 %.1f ns 大於 25 ns，Spike Width 解析度不足（n/a）",
        "en": "Sample interval %.1f ns exceeds 25 ns; Spike Width cannot be resolved (n/a)"},
    "gui_app.sq_na_level": {
        "zh": "擷取內無穩態電位取樣，無法計算（n/a）",
        "en": "No steady-level samples in the capture (n/a)"},
    "gui_app.export_sq_hint": {
        "zh": "選測項目（預設不勾選，避免誤讀為規格判定）",
        "en": "Optional items (unchecked by default, so they are not read as spec verdicts)"},
    "html_report.sq_heading": {
        "zh": "<h2>選測（Optional）</h2>",
        "en": "<h2>Optional</h2>"},
    "html_report.sq_note": {
        "zh": "<p class=\"note\">以下為波形觀察值（參考協定分析儀呈現），非 UM10204／SMBus 規格判定項：無規格限值、無 Pass/Fail，不影響上方總判定。Overshoot＝最高取樣點超出穩態高電位（≥VIH 取樣中位數）；Undershoot＝穩態低電位（≤VIL 取樣中位數）減最低取樣點；Spike Width＝跨越中間門檻 (VIL+VIH)/2 且寬度小於 50 ns 的毛刺最大寬度（50 ns 為觀察門檻、非規格限值，未跨中間門檻者不計；取樣間隔大於 25 ns 或未偵測到（n=0）顯示 n/a）。</p>",
        "en": "<p class=\"note\">Waveform observations below (analyser-style presentation), not UM10204 / SMBus judgement items: no spec limit, no Pass/Fail, no effect on the overall verdict above. Overshoot = highest sample minus steady high level (median of samples at/above VIH); Undershoot = steady low level (median at/below VIL) minus lowest sample; Spike Width = widest glitch crossing the mid threshold (VIL+VIH)/2 and narrower than 50 ns (50 ns is an observation threshold, not a spec limit; excursions not crossing the mid threshold are not counted; sample interval above 25 ns or none detected (n=0) shows n/a).</p>"},
    "html_report.sq_verdict": {
        "zh": "—（選測）", "en": "— (optional)"},
    # v37.17 wide limit editor + information detail
    "gui_app.edit_limit_title": {
        "zh": "編輯限值 — %s %s", "en": "Edit limit — %s %s"},
    "gui_app.edit_limit_hint": {
        "zh": "單位 %s；空白＝無限值；Enter 套用並即時重判，Esc 取消。目前限值：%s",
        "en": "Unit %s; blank = no limit; Enter applies and re-judges, Esc cancels. Current limit: %s"},
    "gui_app.apply": {"zh": "套用", "en": "Apply"},
    "gui_app.sq_detail_peak": {
        "zh": "峰值 %.3f V · 穩態 %.3f V @ %.3f µs",
        "en": "peak %.3f V · steady %.3f V @ %.3f µs"},
    "gui_app.sq_detail_spikes": {
        "zh": "n=%d · 最寬 @ %.3f µs",
        "en": "n=%d · widest @ %.3f µs"},
    "gui_app.sq_detail_none": {
        "zh": "未偵測到（n=0）", "en": "none detected (n=0)"},
    "html_report.sq_detail_peak": {
        "zh": "峰值 %.3f V，穩態 %.3f V，位置 %.3f µs",
        "en": "Peak %.3f V, steady %.3f V, at %.3f µs"},
    "html_report.sq_detail_spikes": {
        "zh": "偵測到 %d 個，最寬位置 %.3f µs",
        "en": "%d detected, widest at %.3f µs"},
    "html_report.sq_detail_none": {
        "zh": "未偵測到（n=0）", "en": "None detected (n=0)"},
    "html_report.sq_detail_na": {
        "zh": "n/a（%s）", "en": "n/a (%s)"},
    # -- v37.15 SMBus stretch grading --
    "gui_app.smbus_attribution_premise": {
        "zh": "歸屬前提已確立（full-speed 對手＋唯一 target，使用者宣告）",
        "en": "Attribution premise established (full-speed counterpart + sole target, user-declared)"},
    "gui_app.smbus_attribution_premise_hint": {
        "zh": "預設未宣告：combined 延伸超限只判 Indeterminate（unattributed），不判定裝置 Fail（target 單 byte 延伸 10–25 ms 合法）。勾選後超限才判對應裝置 Fail（CEXT→controller、TEXT→target）。每次開啟程式回到未宣告，避免忘記宣告狀態。",
        "en": "Undeclared by default: an over-limit combined extension is Indeterminate (unattributed), never a device Fail (a target stretching one byte by 10-25 ms is legal). Check this only when the premise holds; over-limit then Fails the corresponding device (CEXT -> controller, TEXT -> target). Resets to undeclared at every launch."},
    "gui_model.smbus_attribution_declared": {
        "zh": "歸屬前提：已宣告（full-speed 對手＋唯一 target）",
        "en": "Attribution premise: declared (full-speed counterpart + sole target)"},
    "gui_model.smbus_attribution_undeclared": {
        "zh": "歸屬前提：未宣告（超限為 Indeterminate／unattributed）",
        "en": "Attribution premise: undeclared (over-limit is Indeterminate / unattributed)"},
    "gui_model.stretch_note_pass": {
        "zh": "combined 總和 %.3f ms、扣 tLOW,MIN 估計 %.3f ms（偏高估），窗口 %s；combined 未超限，Pass 表示任一裝置皆未超限",
        "en": "combined total %.3f ms, estimate after deducting tLOW,MIN %.3f ms (biased high), window %s; combined is under the limit, so Pass means neither device exceeded it"},
    "gui_model.stretch_note_unattributed": {
        "zh": "combined 總和 %.3f ms、扣 tLOW,MIN 估計 %.3f ms（偏高估）超過 %.3f ms，窗口 %s；波形無法分辨 controller／target 拉低（unattributed），未宣告歸屬前提，不判定裝置 Fail",
        "en": "combined total %.3f ms, estimate after deducting tLOW,MIN %.3f ms (biased high) exceeds %.3f ms, window %s; the waveform cannot tell whether controller or target held the clock low (unattributed) and no attribution premise was declared, so no device Fail is judged"},
    "gui_model.stretch_note_critical": {
        "zh": "combined 總和 %.3f ms、扣 tLOW,MIN 估計 %.3f ms（偏高估）落在 %.3f ms 臨界帶（±%.3f ms，每 byte tLOW,MIN 累計量）內，窗口 %s；規格未定義延伸基準公式，判 Indeterminate",
        "en": "combined total %.3f ms, estimate after deducting tLOW,MIN %.3f ms (biased high) falls in the critical band around %.3f ms (+/- %.3f ms, the per-byte tLOW,MIN cumulative amount), window %s; the spec defines no extension baseline formula, so this is Indeterminate"},
    "gui_model.stretch_note_declared": {
        "zh": "combined 總和 %.3f ms、扣 tLOW,MIN 估計 %.3f ms（偏高估）超過 %.3f ms，窗口 %s；歸屬前提已宣告，判對應裝置 Fail（%s）",
        "en": "combined total %.3f ms, estimate after deducting tLOW,MIN %.3f ms (biased high) exceeds %.3f ms, window %s; the attribution premise was declared, so the corresponding device Fails (%s)"},
    "gui_model.timeout_event_note": {
        "zh": "單一 clock low %.3f ms 超過 25 ms（tTIMEOUT,MIN）：bus 層級 timeout event，總判定 Fail，不歸咎單一裝置",
        "en": "single clock low %.3f ms exceeds 25 ms (tTIMEOUT,MIN): a bus-level timeout event; the overall verdict is Fail and no single device is blamed"},
    "gui_model.timeout_reset_note": {
        "zh": "已超過 35 ms（tTIMEOUT,MAX）：所有裝置應已 reset 並能接收新 START",
        "en": "over 35 ms (tTIMEOUT,MAX): every device should already have reset and be ready for a new START"},
    "html_report.verdict_counts": {
        "zh": "%d 項：Pass %d／Fail %d／Indeterminate %d／Timeout event %d／n/a %d",
        "en": "%d items: Pass %d / Fail %d / Indeterminate %d / Timeout event %d / n/a %d"},
    "html_report.indeterminate_banner_sub": {
        "zh": "無 Fail／Timeout event，但有 Indeterminate 項未判定裝置合規（不計 Pass）",
        "en": "No Fail / Timeout event, but Indeterminate items leave device compliance unjudged (not counted as Pass)"},
    "html_report.stretch_detail_line": {
        "zh": "<li>combined 總和 %s ms；扣 tLOW,MIN 估計 %s ms（偏高估）；窗口 %s；attribution %s</li>",
        "en": "<li>combined total %s ms; estimate after deducting tLOW,MIN %s ms (biased high); window %s; attribution %s</li>"},
    "html_report.smbus_stretch_grading_note": {
        "zh": "clock extension 分級：tLOW:CEXT（controller、每 byte，≤10 ms）與 tLOW:TEXT（target、每 message，≤25 ms）分開窗口計算；每項並呈 combined 總和（窗口內 clock low 總和）與扣 tLOW,MIN 估計（偏高估，規格未定義延伸基準公式）。combined 未超限即 Pass（任一裝置必未超限）；估計落臨界帶（每 byte tLOW,MIN 累計量）或超限但未宣告歸屬前提（full-speed 對手＋唯一 target）為 Indeterminate（unattributed），不計 Pass、不判定裝置 Fail；前提已宣告才判對應裝置 Fail。Repeated START 不重置 TEXT 窗口（initial START 至 STOP 跨段累加；依 Table 2 Note 5 用語推論，規格無明文），分段值僅供參考。單一 clock low 超過 25 ms 為 bus 層級 timeout event（總判定 Fail）；超過 35 ms 所有裝置應已 reset。",
        "en": "Clock-extension grading: tLOW:CEXT (controller, per byte, <= 10 ms) and tLOW:TEXT (target, per message, <= 25 ms) use separate windows; each item shows the combined total (sum of clock lows in the window) and the estimate after deducting tLOW,MIN (biased high; the spec defines no extension baseline formula). Combined under the limit is Pass (neither device can have exceeded it); an estimate in the critical band (the per-byte tLOW,MIN cumulative amount), or over the limit without a declared attribution premise (full-speed counterpart + sole target), is Indeterminate (unattributed) -- not counted as Pass and not a device Fail; only with the premise declared does the corresponding device Fail. Repeated START does not reset the TEXT window (initial START to STOP, accumulated across segments; inferred from the Table 2 Note 5 wording, no explicit spec sentence); per-segment values are reference only. A single clock low over 25 ms is a bus-level timeout event (overall Fail); over 35 ms every device should already have reset."},
    "html_report.smbus_attribution_premise_line": {
        "zh": "歸屬前提：%s",
        "en": "attribution premise: %s"},
    "html_report.attribution_declared": {
        "zh": "已宣告（full-speed 對手＋唯一 target）",
        "en": "declared (full-speed counterpart + sole target)"},
    "html_report.attribution_undeclared": {
        "zh": "未宣告（超限為 Indeterminate／unattributed）",
        "en": "undeclared (over-limit is Indeterminate / unattributed)"},
    "html_report.indeterminate_summary_line": {
        "zh": "<li><a href=\"#%s\">%s</a> %s %s — Indeterminate（unattributed／臨界帶，不判定裝置 Fail）</li>",
        "en": "<li><a href=\"#%s\">%s</a> %s %s - Indeterminate (unattributed / critical band; no device Fail judged)</li>"},
}
