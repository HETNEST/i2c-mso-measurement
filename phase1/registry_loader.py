#!/usr/bin/env python3
"""Schema v2 measurement-registry loader + validator (stage 1.4).

Platform layer, protocol-agnostic: this module knows the registry
SHAPE (limits, threshold mode, modes, anchors, copy, presets,
decode columns, trigger fields, per-item pool policy) and nothing
about any specific protocol. Protocol content lives in the
registry JSON shipped beside the engine; extraction behaviour and
pool-policy execution stay in protocol-pack code.

Stdlib only: the product must not gain a jsonschema dependency just
to check a registry. The JSON Schema file kept with the stage-0
design material is the editor/tooling contract, synchronised with
this module at stage 1.2 (Verifier F-A); where the two ever diverge,
THIS module is authoritative — it is the testable enforcement the
product actually runs, including cross-field rules JSON Schema
cannot express (limits exactly the runnable modes, group vs
presentation consistency, order without gaps).

The load-bearing rule: EVERY item must declare its own
pool_policy explicitly. There is no platform default and no
inheritance between protocols or items — a missing pool_policy is
a hard error, because silently inheriting one protocol's report
exclusions into a protocol where the same phenomenon is bounded
would exclude violations and report a false Pass.

Public API:
  load_registry(path) -> validated registry dict
  validate_registry(reg) -> list of error strings (empty = valid)
  evaluate_limit(value, vdd) -> float | None
  items_from_registry(reg, vdd, mode) -> ordered items dict with
      the legacy profile shape {item: {unit, parameter, min, max}}
      so existing engine/report/GUI consumers are unchanged.
  load_registry_items(path, vdd, mode) -> items_from_registry(
      load_registry(path), vdd, mode)
  declared_modes(reg) / runnable_modes(reg) -> mode id lists in
      registry order (declared includes shown-but-not-runnable
      modes, e.g. a future mode the GUI lists disabled; limits
      are declared exactly for the runnable modes)
  item_order(reg) -> item ids in registry (result-table) order
  decode_declaration(reg) -> the decode column/filter/search
      declaration the platform decode engine is driven by
      (stage 1.3: columns carry CSV read-back types, filters
      carry column+match semantics)
  evaluate_thresholds(reg, vdd, signal=None) -> (lo, hi, mid)
      volts (stage 1.4: ratio mode keeps the declared
      fraction*vdd operation order bit-for-bit; absolute mode
      returns the declared volts; per-signal overrides apply)
  registry_item(reg, item_id) / na_prompt(reg, item_id)
  candidate_paths(base_dir, name, extra) / find_data_file(...)
      shipped-data-file resolution (stage 1.4, moved from the
      pack engine; the pack supplies its own fallback paths)
  RegistryHandle(path, searched) -> lazy cached registry
      access; importing or constructing it never reads the
      file, so a broken install still reaches the caller's
      save-first path before the searched-paths error
  load_items_from_path(path, vdd, mode, searched) -> items
      dict, with the pack-facing file errors
"""
import json
import os
import re
import string

ITEM_KINDS = {"interval", "edge_interval", "frequency_interval",
              "transaction_aggregate", "protocol_check", "level",
              "timeout"}
THRESHOLD_MODES = {"ratio", "absolute"}
ANCHOR_EDGES = {"rising", "falling", "either", "valid_output"}
ANCHOR_THRESHOLDS = {"low", "high",
                     "worse_of_falling_low_rising_high"}
PRESET_STATUSES = {"implemented", "reserved_not_implemented"}
GUI_ROW_KINDS = {"core", "core_with_nested_children"}
GUI_GROUP_DEFAULTS = {"collapsed", "expanded"}
DECODE_COLUMN_TYPES = {"int", "int_or_none", "float_or_none",
                       "bool", "string", "string_or_none",
                       "string_or_empty", "list_pipe"}
DECODE_FILTER_MATCHES = {"nonempty", "token", "equals"}
REPORT_NOTE_WHEN = {"always", "mode_hs", "decode_address_0x79"}
_FORMULA_RE = re.compile(r"^[0-9\.\+\-\*/\(\) VDD]+$")


class RegistryError(ValueError):
    """Registry file unreadable, malformed, or invalid."""


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _template_placeholders(text):
    """Placeholder names in a str.format template, or None if
    the template is malformed or uses anything but simple
    named fields ({name}: no positional/auto fields, no
    attribute/index access, no conversion or format spec —
    the renderers supply plain values by name)."""
    names = set()
    try:
        parsed = list(string.Formatter().parse(text))
    except ValueError:
        return None
    for _literal, field, spec, conversion in parsed:
        if field is None:
            continue
        if not field.isidentifier() or spec or conversion:
            return None
        names.add(field)
    return names


def _check_limit_value(errors, where, value):
    if value is None or _is_number(value):
        return
    if isinstance(value, dict) and set(value) == {"formula"}:
        formula = value["formula"]
        if not isinstance(formula, str) or not _FORMULA_RE.match(
                formula):
            errors.append("%s: unsupported limit formula %r"
                          % (where, formula))
        return
    errors.append("%s: limit must be number, null, or "
                  "{\"formula\": ...}, got %r" % (where, value))


def _check_threshold_cell(errors, where, mode, cell):
    """One low/high threshold cell, mode fields must not mix."""
    if not isinstance(cell, dict):
        errors.append("%s: must be an object" % where)
        return
    if mode == "ratio":
        if not _is_number(cell.get("fraction_of_vdd")):
            errors.append("%s.fraction_of_vdd required in ratio "
                          "mode" % where)
        elif not 0 < cell["fraction_of_vdd"] < 1:
            errors.append("%s.fraction_of_vdd must be between "
                          "0 and 1" % where)
        if "value_v" in cell:
            errors.append("%s: value_v is absolute-mode only"
                          % where)
    elif mode == "absolute":
        if not _is_number(cell.get("value_v")):
            errors.append("%s.value_v (volts) required in "
                          "absolute mode" % where)
        if "fraction_of_vdd" in cell:
            errors.append("%s: fraction_of_vdd is ratio-mode only"
                          % where)


def validate_registry(reg):
    """Return a list of error strings; empty means valid."""
    errors = []
    if not isinstance(reg, dict):
        return ["registry root must be an object"]
    if reg.get("schema_version") != 2:
        errors.append("schema_version must be 2, got %r"
                      % reg.get("schema_version"))
    for key in ("protocol", "standard", "signals", "thresholds",
                "judgment", "modes", "acquisition_presets", "items",
                "trigger", "decode", "capability", "presentation"):
        if key not in reg:
            errors.append("missing top-level key: %s" % key)
    if errors:
        return errors

    protocol = reg["protocol"]
    if not isinstance(protocol, dict) \
            or not protocol.get("id") or not protocol.get("label"):
        errors.append("protocol: id and label are required")
    standard = reg["standard"]
    if not isinstance(standard, dict) or not all(
            standard.get(k) for k in ("name", "version", "source")):
        errors.append("standard: name, version and source are "
                      "required")
    judgment = reg["judgment"]
    if not isinstance(judgment, dict) or not all(
            isinstance(judgment.get(k), str) and judgment.get(k)
            for k in ("rule", "margin", "pass_when", "tie_break",
                      "blank_limit")):
        errors.append("judgment: rule, margin, pass_when, "
                      "tie_break and blank_limit text are required")
    for key in ("capability", "presentation"):
        if not isinstance(reg[key], dict) or not reg[key]:
            errors.append("%s: non-empty object required" % key)
    presentation = reg["presentation"] \
        if isinstance(reg["presentation"], dict) else {}
    for key in ("result_csv_rows", "html_result_rows"):
        if not _is_number(presentation.get(key)):
            errors.append("presentation.%s (number) required"
                          % key)
    if not isinstance(presentation.get("lane_order"), list) \
            or not presentation.get("lane_order"):
        errors.append("presentation.lane_order: non-empty list "
                      "required")
    if not presentation.get("decode_band_position"):
        errors.append("presentation.decode_band_position "
                      "required")
    # Report-note copy is registry-declared (stage 1.3): the
    # exclusion-section empty/footer lines, the always/conditional
    # report notes, and the per-generator note templates. The
    # report renderer formats templates; it owns no note text.
    for key in ("exclusion_notes_empty", "exclusion_notes_footer"):
        if not isinstance(presentation.get(key), str) \
                or not presentation.get(key):
            errors.append("presentation.%s (text) required" % key)
    report_notes = presentation.get("report_notes")
    if not isinstance(report_notes, list) or not report_notes:
        errors.append("presentation.report_notes: non-empty list "
                      "required")
        report_notes = []
    note_ids = [n.get("id") for n in report_notes
                if isinstance(n, dict)]
    if len(set(note_ids)) != len(note_ids):
        errors.append("presentation.report_notes: ids must be "
                      "unique")
    for note in report_notes:
        if not isinstance(note, dict) or not note.get("id") \
                or note.get("when") not in REPORT_NOTE_WHEN \
                or not isinstance(note.get("text"), str) \
                or not note.get("text"):
            errors.append("presentation.report_notes: each entry "
                          "needs id, when in %s and text, got %r"
                          % (sorted(REPORT_NOTE_WHEN), note))
    templates = presentation.get("report_note_templates")
    if not isinstance(templates, dict) or not templates:
        errors.append("presentation.report_note_templates: "
                      "non-empty object required")
        templates = {}
    for gen_id, tmpl in templates.items():
        if not isinstance(tmpl, dict) or not tmpl or not all(
                isinstance(v, str) and v for v in tmpl.values()):
            errors.append("presentation.report_note_templates[%r]: "
                          "non-empty object of text templates "
                          "required" % (gen_id,))
    # Template contract (stage 1.4, Verifier 1.3 F-1): the registry
    # declares, per generator, exactly which note keys exist
    # and exactly which placeholders each template carries.
    # The loader stays protocol-agnostic — it enforces the
    # declared contract, so a deleted/renamed note key or a
    # dropped/renamed placeholder fails at load instead of
    # crashing (or silently losing a count) at render time.
    contract = presentation.get(
        "report_note_template_contract")
    if not isinstance(contract, dict) or not contract:
        errors.append("presentation."
                      "report_note_template_contract: non-empty "
                      "object required")
        contract = {}
    if set(contract) != set(templates):
        errors.append("presentation."
                      "report_note_template_contract: generators "
                      "%r must match report_note_templates %r"
                      % (sorted(contract), sorted(templates)))
    for gen_id, notes in contract.items():
        if not isinstance(notes, dict) or not notes:
            errors.append("presentation."
                          "report_note_template_contract[%r]: "
                          "non-empty object required" % (gen_id,))
            continue
        declared = templates.get(gen_id)
        declared = declared if isinstance(declared, dict) else {}
        if set(notes) != set(declared):
            errors.append("presentation."
                          "report_note_template_contract[%r]: "
                          "note keys %r must match templates %r"
                          % (gen_id, sorted(notes),
                             sorted(declared)))
        for key, placeholders in notes.items():
            where = ("presentation.report_note_templates[%r][%r]"
                     % (gen_id, key))
            if not isinstance(placeholders, list) \
                    or len(set(placeholders)) != len(placeholders) \
                    or not all(isinstance(p, str)
                               and p.isidentifier()
                               for p in placeholders):
                errors.append("%s: contract placeholders must "
                              "be a list of unique names" % where)
                continue
            text = declared.get(key)
            if not isinstance(text, str):
                continue  # missing/non-text already reported
            actual = _template_placeholders(text)
            if actual is None:
                errors.append("%s: template must use simple "
                              "named placeholders only" % where)
            elif actual != set(placeholders):
                errors.append("%s: placeholders %r must match "
                              "the declared contract %r"
                              % (where, sorted(actual),
                                 sorted(placeholders)))

    signals = reg["signals"] if isinstance(reg["signals"], list) \
        else []
    if not signals:
        errors.append("signals: non-empty list required")
    roles = [s.get("role") for s in signals if isinstance(s, dict)]
    if not roles or len(set(roles)) != len(roles):
        errors.append("signals: roles must be non-empty and unique")
    for s in signals:
        if not isinstance(s, dict):
            errors.append("signals: entries must be objects")
            continue
        if not _is_number(s.get("default_channel")):
            errors.append("signal %r: default_channel must be a "
                          "number" % s.get("role"))
        if not _is_number(s.get("lane_order")):
            errors.append("signal %r: lane_order must be a "
                          "number" % s.get("role"))

    thr = reg["thresholds"] if isinstance(reg["thresholds"], dict) \
        else {}
    mode = thr.get("mode")
    if mode not in THRESHOLD_MODES:
        errors.append("thresholds.mode must be one of %s, got %r"
                      % (sorted(THRESHOLD_MODES), mode))
    else:
        for side in ("low", "high"):
            _check_threshold_cell(errors, "thresholds.%s" % side,
                                  mode, thr.get(side) or {})
        field = "fraction_of_vdd" if mode == "ratio" else "value_v"
        lo = (thr.get("low") or {}).get(field)
        hi = (thr.get("high") or {}).get(field)
        if _is_number(lo) and _is_number(hi) and not lo < hi:
            errors.append("thresholds: low must be < high")
    overrides = thr.get("per_signal_overrides") or {}
    if not isinstance(overrides, dict):
        errors.append("thresholds.per_signal_overrides must be "
                      "an object")
        overrides = {}
    for role, override in overrides.items():
        where = "thresholds.per_signal_overrides[%r]" % role
        if role not in roles:
            errors.append("%s: unknown signal" % where)
        if not isinstance(override, dict):
            errors.append("%s must be an object" % where)
            continue
        for side, cell in override.items():
            if side not in ("low", "high"):
                errors.append("%s: only low/high overrides are "
                              "allowed, got %r" % (where, side))
            elif mode in THRESHOLD_MODES:
                _check_threshold_cell(
                    errors, "%s.%s" % (where, side), mode, cell)

    mode_entries = reg["modes"] if isinstance(reg["modes"], list) \
        else []
    modes = [m.get("id") for m in mode_entries
             if isinstance(m, dict)]
    if not modes or len(set(modes)) != len(modes):
        errors.append("modes: ids must be non-empty and unique")
    for m in mode_entries:
        if not isinstance(m, dict) or not m.get("id") \
                or not m.get("label") \
                or not isinstance(m.get("runnable"), bool):
            errors.append("modes: each entry needs id, label "
                          "and boolean runnable, got %r" % (m,))
    runnable = [m["id"] for m in mode_entries
                if isinstance(m, dict) and m.get("runnable") is True
                and m.get("id")]
    if not runnable:
        errors.append("modes: at least one runnable mode required")

    presets = reg["acquisition_presets"] \
        if isinstance(reg["acquisition_presets"], list) else []
    preset_ids = [p.get("id") for p in presets
                  if isinstance(p, dict)]
    if len(set(preset_ids)) != len(preset_ids):
        errors.append("acquisition_presets: ids must be unique")
    defaults = [p for p in presets
                if isinstance(p, dict) and p.get("default")]
    if len(defaults) != 1:
        errors.append("acquisition_presets: exactly one default "
                      "required, got %d" % len(defaults))
    for p in presets:
        if not isinstance(p, dict):
            errors.append("acquisition_presets: entries must be "
                          "objects")
            continue
        if p.get("status") not in PRESET_STATUSES:
            errors.append("preset %r: status must be one of %s"
                          % (p.get("id"), sorted(PRESET_STATUSES)))
        if p.get("status") == "reserved_not_implemented" \
                and p.get("default"):
            errors.append("preset %r: a reserved preset cannot be "
                          "the default" % p.get("id"))
        if p.get("status") == "implemented" and not (
                _is_number(p.get("window_us"))
                or _is_number(p.get("window_ms"))):
            errors.append("preset %r: implemented preset needs "
                          "window_us or window_ms" % p.get("id"))

    items = reg["items"] if isinstance(reg["items"], list) else []
    if not items:
        errors.append("items: at least one item required")
    ids = [i.get("id") for i in items if isinstance(i, dict)]
    orders = [i.get("order") for i in items if isinstance(i, dict)]
    if len(set(ids)) != len(ids):
        errors.append("items: ids must be unique")
    if sorted(orders) != list(range(1, len(items) + 1)):
        errors.append("items: order must be 1..%d without gaps, "
                      "got %r" % (len(items), orders))
    for it in items:
        if not isinstance(it, dict):
            errors.append("items: entries must be objects")
            continue
        where = "item %r" % it.get("id")
        for key in ("id", "order", "parameter", "unit", "kind",
                    "limits", "anchors", "pool_policy", "na_policy",
                    "report_notes_generator", "presentation"):
            if key not in it:
                errors.append("%s: missing %s" % (where, key))
        if it.get("kind") not in ITEM_KINDS:
            errors.append("%s: kind must be one of %s"
                          % (where, sorted(ITEM_KINDS)))
        limits = it.get("limits") or {}
        if not isinstance(limits, dict) \
                or set(limits) != set(runnable):
            errors.append("%s: limits must declare exactly the "
                          "runnable modes %r, got %r"
                          % (where, runnable,
                             sorted(limits)
                             if isinstance(limits, dict) else limits))
            limits = limits if isinstance(limits, dict) else {}
        for m, cell in limits.items():
            if not isinstance(cell, dict) \
                    or set(cell) != {"min", "max"}:
                errors.append("%s limits[%s]: must be "
                              "{\"min\": ..., \"max\": ...} with "
                              "null for a blank side" % (where, m))
                continue
            _check_limit_value(errors, "%s limits[%s].min"
                               % (where, m), cell["min"])
            _check_limit_value(errors, "%s limits[%s].max"
                               % (where, m), cell["max"])
        judge = it.get("judge_limits")
        if judge is not None:
            if not isinstance(judge, dict) \
                    or set(judge) != set(runnable):
                errors.append("%s: judge_limits must declare "
                              "exactly the runnable modes" % where)
            for m, cell in (judge or {}).items() \
                    if isinstance(judge, dict) else []:
                if isinstance(cell, dict):
                    _check_limit_value(
                        errors, "%s judge_limits[%s].min"
                        % (where, m), cell.get("min"))
                    _check_limit_value(
                        errors, "%s judge_limits[%s].max"
                        % (where, m), cell.get("max"))
        anchors = it.get("anchors") or []
        if len(anchors) != 2:
            errors.append("%s: exactly two anchors (start, end) "
                          "required for interval kinds" % where)
        elif [a.get("role") if isinstance(a, dict) else None
              for a in anchors] != ["start", "end"]:
            errors.append("%s: anchor roles must be "
                          "['start', 'end'] in order" % where)
        for a in anchors:
            if not isinstance(a, dict):
                errors.append("%s: anchors must be objects" % where)
                continue
            if a.get("signal") not in roles + ["per_line"]:
                errors.append("%s: anchor signal %r is not a "
                              "declared signal" % (where,
                                                   a.get("signal")))
            if a.get("edge") not in ANCHOR_EDGES:
                errors.append("%s: anchor edge %r invalid"
                              % (where, a.get("edge")))
            if a.get("threshold") not in ANCHOR_THRESHOLDS:
                errors.append("%s: anchor threshold %r invalid"
                              % (where, a.get("threshold")))
        # Group / presentation inner shape (stage 1.2: the GUI
        # collapse structure is read from here, so it is
        # validated, not merely declared).
        group = it.get("group")
        item_pres = it.get("presentation")
        if not isinstance(item_pres, dict):
            errors.append("%s: presentation must be an object"
                          % where)
            item_pres = {}
        if not isinstance(item_pres.get("csv_row"), bool):
            errors.append("%s presentation.csv_row must be a "
                          "boolean" % where)
        if not isinstance(item_pres.get("html_rows"), list) \
                or not item_pres.get("html_rows"):
            errors.append("%s presentation.html_rows: non-empty "
                          "list required" % where)
        gui_row = item_pres.get("gui_row")
        if gui_row not in GUI_ROW_KINDS:
            errors.append("%s presentation.gui_row must be one "
                          "of %s" % (where, sorted(GUI_ROW_KINDS)))
        if group is not None:
            if not isinstance(group, dict):
                errors.append("%s: group must be an object or "
                              "null" % where)
            else:
                if group.get("id") != it.get("id"):
                    errors.append("%s group.id must equal the "
                                  "item id" % where)
                children = group.get("children_per_line")
                if not isinstance(children, list) or not children \
                        or len(set(children)) != len(children) \
                        or any(c not in roles for c in children):
                    errors.append(
                        "%s group.children_per_line must be "
                        "unique declared signals, got %r"
                        % (where, children))
                if group.get("gui_default") \
                        not in GUI_GROUP_DEFAULTS:
                    errors.append(
                        "%s group.gui_default must be one of %s"
                        % (where, sorted(GUI_GROUP_DEFAULTS)))
                child_tmpl = group.get("child_parameter_template")
                if not isinstance(child_tmpl, str) \
                        or _template_placeholders(child_tmpl) \
                        != {"line"}:
                    errors.append(
                        "%s group.child_parameter_template must "
                        "be text whose only placeholder is {line}"
                        % where)
        if (gui_row == "core_with_nested_children") \
                != (group is not None):
            errors.append("%s: gui_row "
                          "'core_with_nested_children' requires "
                          "a group, and a group requires that "
                          "gui_row" % where)
        # Report notes dispatch (stage 1.3): every item names a
        # generator id ('none' = generic only) and the registry
        # must declare that generator's note templates, so the
        # renderer never falls back to built-in note text.
        gen_id = it.get("report_notes_generator")
        if not isinstance(gen_id, str) or not gen_id:
            errors.append("%s report_notes_generator must be a "
                          "non-empty string" % where)
        elif gen_id not in templates:
            errors.append("%s report_notes_generator %r has no "
                          "declared templates in presentation."
                          "report_note_templates"
                          % (where, gen_id))
        # The load-bearing rule: explicit per-item pool policy.
        pool = it.get("pool_policy")
        if not isinstance(pool, dict):
            errors.append("%s: pool_policy is REQUIRED per item "
                          "(no platform default, no inheritance)"
                          % where)
        else:
            for key in ("policy_id", "description", "exclusions",
                        "fragment_policy", "worst_selection",
                        "excluded_instances_retained_in_json",
                        "inheritance"):
                if key not in pool:
                    errors.append("%s pool_policy: missing %s"
                                  % (where, key))
            if "excluded_instances_retained_in_json" in pool \
                    and not isinstance(
                        pool["excluded_instances_retained_in_json"],
                        bool):
                errors.append(
                    "%s pool_policy."
                    "excluded_instances_retained_in_json must be "
                    "a boolean" % where)
            if pool.get("inheritance") != \
                    "none_explicit_per_item":
                errors.append("%s pool_policy.inheritance must be "
                              "'none_explicit_per_item'" % where)
            if not isinstance(pool.get("exclusions"), list):
                errors.append("%s pool_policy.exclusions must be "
                              "a list (empty = explicitly none)"
                              % where)
            else:
                for excl in pool["exclusions"]:
                    if not isinstance(excl, dict) \
                            or not excl.get("id") \
                            or not excl.get("description"):
                        errors.append("%s pool_policy exclusion "
                                      "needs id + description"
                                      % where)
        na = it.get("na_policy") or {}
        if not isinstance(na, dict) \
                or na.get("when_pool_empty") != "na_with_prompt" \
                or not na.get("prompt"):
            errors.append("%s: na_policy must declare "
                          "na_with_prompt + prompt text" % where)
            na = na if isinstance(na, dict) else {}
        # Per-na_code prompt templates (stage 1.6; per-code
        # placeholder contract + prompt==no_start, Verifier 1.6
        # F-1, stage 1.7): an item that declares na_codes must
        # declare exactly one live template per code --
        # declared copy the extractor never renders (a dead
        # declaration) is a load error, as is a template for
        # an undeclared code. The registry also declares, per
        # code, exactly which placeholders that code's
        # template carries (prompt_template_contract, the
        # report-note contract precedent): the extractor
        # supplies counts per code, so a placeholder added to
        # a code that supplies none would crash at render
        # time and a dropped count placeholder would silently
        # lose the count -- both are load errors here. The
        # generic fallback prompt must equal the no_start
        # template verbatim, so the fallback copy cannot
        # drift from the live template. The loader stays
        # protocol-agnostic: it enforces the declared
        # contract, never a built-in code/placeholder table.
        na_codes = na.get("na_codes") or []
        na_templates = na.get("prompt_templates")
        na_contract = na.get("prompt_template_contract")
        if na_codes or na_templates is not None \
                or na_contract is not None:
            if not isinstance(na_codes, list) \
                    or not all(isinstance(c, str) and c
                               for c in na_codes) \
                    or len(set(na_codes)) != len(na_codes):
                errors.append("%s: na_policy.na_codes must be a "
                              "list of unique code strings" % where)
                na_codes = []
            if not isinstance(na_contract, dict) \
                    or set(na_contract) != set(na_codes):
                errors.append(
                    "%s: na_policy.prompt_template_contract must "
                    "declare exactly one placeholder list per "
                    "na_code %r" % (where, na_codes))
                na_contract = {}
            if not isinstance(na_templates, dict) \
                    or set(na_templates) != set(na_codes):
                errors.append(
                    "%s: na_policy.prompt_templates must declare "
                    "exactly one template per na_code %r"
                    % (where, na_codes))
            else:
                for code, text in na_templates.items():
                    if not isinstance(text, str) or not text:
                        errors.append(
                            "%s: prompt_templates[%r] must be "
                            "non-empty text" % (where, code))
                        continue
                    declared = na_contract.get(code)
                    if not isinstance(declared, list) \
                            or len(set(declared)) != len(declared) \
                            or not all(
                                isinstance(x, str)
                                and x.isidentifier()
                                for x in declared):
                        errors.append(
                            "%s: prompt_template_contract[%r] "
                            "must be a list of unique placeholder "
                            "names" % (where, code))
                        continue
                    fields = _template_placeholders(text)
                    if fields is None:
                        errors.append(
                            "%s: prompt_templates[%r] must use "
                            "simple named placeholders only"
                            % (where, code))
                    elif fields != set(declared):
                        errors.append(
                            "%s: prompt_templates[%r] placeholders "
                            "%r must match the declared per-code "
                            "contract %r"
                            % (where, code, sorted(fields),
                               sorted(declared)))
                if "no_start" in na_templates \
                        and na.get("prompt") \
                        != na_templates["no_start"]:
                    errors.append(
                        "%s: na_policy.prompt must equal "
                        "prompt_templates['no_start'] verbatim "
                        "(generic fallback == live no_start "
                        "template)" % where)

    trigger = reg["trigger"] if isinstance(reg["trigger"], dict) \
        else {}
    field_ids = {f.get("id") for f in trigger.get("fields", [])
                 if isinstance(f, dict)}
    for cond in trigger.get("conditions", []):
        if not isinstance(cond, dict):
            continue
        for f in cond.get("fields", []):
            if f not in field_ids:
                errors.append("trigger condition %r references "
                              "undeclared field %r"
                              % (cond.get("id"), f))
    # Decode declaration (stage 1.3): the platform decode engine
    # is driven by this — column order/labels/CSV read-back
    # types and filter column+match semantics are declared, so
    # the inner shape is validated, not merely present.
    decode = reg["decode"] if isinstance(reg["decode"], dict) \
        else {}
    column_entries = decode.get("columns")
    if not isinstance(column_entries, list) or not column_entries:
        errors.append("decode.columns: non-empty list required")
        column_entries = []
    columns = [c.get("id") for c in column_entries
               if isinstance(c, dict)]
    if not columns or len(set(columns)) != len(columns) \
            or not all(columns):
        errors.append("decode.columns: ids must be non-empty "
                      "and unique")
    for col in column_entries:
        if not isinstance(col, dict) or not col.get("id") \
                or not col.get("label") \
                or col.get("type") not in DECODE_COLUMN_TYPES:
            errors.append("decode.columns: each entry needs id, "
                          "label and type in %s, got %r"
                          % (sorted(DECODE_COLUMN_TYPES), col))
        elif "presentation" in col and not isinstance(
                col["presentation"], str):
            errors.append("decode column %r: presentation must "
                          "be text" % col.get("id"))
    filter_entries = decode.get("filters")
    if not isinstance(filter_entries, list):
        errors.append("decode.filters: list required")
        filter_entries = []
    filter_ids = [f.get("id") for f in filter_entries
                  if isinstance(f, dict)]
    if len(set(filter_ids)) != len(filter_ids) \
            or not all(filter_ids):
        errors.append("decode.filters: ids must be non-empty "
                      "and unique")
    for flt in filter_entries:
        if not isinstance(flt, dict) or not flt.get("id") \
                or flt.get("column") not in columns \
                or flt.get("match") not in DECODE_FILTER_MATCHES:
            errors.append("decode.filters: each entry needs id, "
                          "a declared column and match in %s, "
                          "got %r"
                          % (sorted(DECODE_FILTER_MATCHES), flt))
        elif flt["match"] == "token" and not flt.get("value"):
            errors.append("decode filter %r: token match needs "
                          "a value" % flt.get("id"))
        elif flt["match"] != "token" and "value" in flt:
            errors.append("decode filter %r: value is token-"
                          "match only" % flt.get("id"))
    if not isinstance(decode.get("search"), str) \
            or not decode.get("search"):
        errors.append("decode.search: text required (search "
                      "semantics ownership declaration)")
    return errors


def evaluate_limit(value, vdd):
    """Registry limit cell -> float or None (formula over VDD).

    Formula values are evaluated, never replaced by a rounded
    literal; the arithmetic is the same expression the legacy
    profile evaluator used, so results are bit-identical.
    """
    if value is None:
        return None
    if _is_number(value):
        return float(value)
    expr = value["formula"].replace("VDD", repr(float(vdd)))
    if not re.fullmatch(r"[0-9\.\+\-\*/\(\) ]+", expr):
        raise ValueError("unsupported limit formula: %r" % value)
    return float(eval(expr, {"__builtins__": {}}, {}))


def load_registry(path):
    """Read + validate a schema v2 registry JSON file.

    FileNotFoundError propagates (callers list searched paths);
    malformed JSON or validation failure raises RegistryError
    listing every problem found — an invalid registry must never
    silently degrade into blank limits.
    """
    with open(path, encoding="utf-8") as f:
        try:
            reg = json.load(f)
        except ValueError as exc:
            raise RegistryError(
                "registry JSON malformed: %s (%s)" % (path, exc))
    errors = validate_registry(reg)
    if errors:
        raise RegistryError(
            "registry invalid: %s (%d error(s))\n  %s"
            % (path, len(errors), "\n  ".join(errors)))
    return reg


def declared_modes(reg):
    """All declared mode ids, registry order (runnable or not)."""
    return [m["id"] for m in reg["modes"]]


def runnable_modes(reg):
    """Runnable mode ids, registry order."""
    return [m["id"] for m in reg["modes"] if m.get("runnable")]


def item_order(reg):
    """Item ids in registry order (the result-table order)."""
    return [e["id"] for e in sorted(reg["items"],
                                     key=lambda e: e["order"])]


def decode_declaration(reg):
    """Decode column/filter/search declaration (stage 1.3).

    Handed to the platform decode engine by callers; the engine
    itself stays protocol-agnostic and never reads a registry."""
    return reg["decode"]


def items_from_registry(reg, vdd, mode):
    """Registry -> legacy items dict for one mode/VDD.

    Returns {item_id: {unit, parameter, min, max}} in registry
    order (the result-table order), limits evaluated for `mode`
    at `vdd`, null limit = blank side = None. Exactly the shape
    the legacy profile loader returned, so no consumer changes.
    An undeclared or declared-but-not-runnable mode is an error
    (the retired legacy loader silently returned all-blank
    limits; no runnable path relied on that).
    """
    declared = declared_modes(reg)
    if mode not in declared:
        raise ValueError("mode %r not declared in registry "
                         "(declared: %s)" % (mode, declared))
    if mode not in runnable_modes(reg):
        raise ValueError("mode %r is declared but not runnable "
                         "(runnable: %s)"
                         % (mode, runnable_modes(reg)))
    items = {}
    for entry in sorted(reg["items"], key=lambda e: e["order"]):
        cell = entry["limits"][mode]
        items[entry["id"]] = {
            "unit": entry["unit"],
            "parameter": entry["parameter"],
            "min": evaluate_limit(cell["min"], vdd),
            "max": evaluate_limit(cell["max"], vdd),
        }
        # v37.3: optional spec display range that differs from
        # the judge limits (SMBus tTIMEOUT: Table 2 shows
        # 25-35 ms, judgement is single-low > 25 ms). Display
        # only; min/max above stay the judge limits.
        disp = entry.get("display_limits")
        if disp:
            items[entry["id"]]["display_min"] = disp.get("min")
            items[entry["id"]]["display_max"] = disp.get("max")
    return items


def load_registry_items(path, vdd, mode):
    """load_registry + items_from_registry in one call."""
    return items_from_registry(load_registry(path), vdd, mode)


def registry_item(reg, item_id):
    """Registry entry for one item id, or None."""
    for entry in reg["items"]:
        if entry["id"] == item_id:
            return entry
    return None


def na_prompt(reg, item_id):
    """Declared n/a prompt text for one item (hard error for an
    undeclared item: an empty pool must never invent copy)."""
    entry = registry_item(reg, item_id)
    if entry is None:
        raise ValueError("item %r not declared in registry"
                         % (item_id,))
    return entry["na_policy"]["prompt"]


def evaluate_thresholds(reg, vdd, signal=None):
    """Registry threshold declaration -> (lo, hi, mid) volts.

    Ratio mode: lo = fraction_of_vdd * vdd and likewise hi,
    in that operation order — for the declared 0.3/0.7
    fractions this is bit-identical to the historical
    0.3*vdd / 0.7*vdd evaluation (the JSON fractions parse to
    the same doubles as the literals). Mid is the
    event-classification midpoint, 0.5*vdd, exactly as before.
    Absolute mode: lo/hi are the declared fixed volts and mid
    is their mean. Per-signal overrides replace the low/high
    cell for that signal role; an undeclared signal role is
    an error, never a silent fall-back to the global cells.
    """
    thr = reg["thresholds"]
    cells = {"low": thr["low"], "high": thr["high"]}
    if signal is not None:
        roles = [s["role"] for s in reg["signals"]]
        if signal not in roles:
            raise ValueError("signal %r not declared in "
                             "registry (declared: %s)"
                             % (signal, roles))
        override = (thr.get("per_signal_overrides")
                    or {}).get(signal) or {}
        for side, cell in override.items():
            cells[side] = cell
    mode = thr["mode"]
    if mode == "ratio":
        lo = cells["low"]["fraction_of_vdd"] * vdd
        hi = cells["high"]["fraction_of_vdd"] * vdd
        mid = 0.5 * vdd
    elif mode == "absolute":
        lo = float(cells["low"]["value_v"])
        hi = float(cells["high"]["value_v"])
        mid = (lo + hi) / 2.0
    else:
        raise ValueError("thresholds.mode %r not supported"
                         % (mode,))
    return lo, hi, mid


# ------------------------------------------------- shipped-file access
# Layout-independent data-file resolution (stage 1.4: moved
# from the pack engine, which supplies its own legacy fallback
# paths via `extra`). Candidate order: beside the pack module
# (shipped package layout), then ../files (workspace layout),
# then caller-supplied extras.
def candidate_paths(base_dir, name, extra=()):
    """Candidate paths for a shipped data file, in order."""
    return [
        os.path.join(base_dir, name),
        os.path.normpath(os.path.join(base_dir, "..", "files",
                                      name)),
    ] + list(extra)


def find_data_file(candidates):
    """First existing candidate; if none exists, the first
    candidate (so the caller's error can list them all)."""
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[0]


class RegistryHandle:
    """Lazy cached access to one product registry file.

    Construction never reads the file and registry() loads +
    validates on first use, then caches: importing the pack
    engine must not require the registry file, so a broken
    install still reaches the caller's save-first path and
    only then fails with the searched-paths error.
    """

    def __init__(self, path, searched=()):
        self.path = path
        self.searched = list(searched) or [path]
        self._cache = None

    def registry(self):
        """Validated registry dict (cached after first load)."""
        if self._cache is None:
            if not os.path.isfile(self.path):
                raise FileNotFoundError(
                    "registry JSON not found: %s\nsearched:\n  %s"
                    % (self.path, "\n  ".join(self.searched)))
            self._cache = load_registry(self.path)
        return self._cache


def load_items_from_path(path, vdd, mode, searched=()):
    """Items dict from a registry file path, re-read and
    re-validated on every call (never the cached copy).

    A non-JSON path is an error (the legacy profile/template
    path retired at stage 1.2), never a silent fallback; a
    missing file lists the searched paths.
    """
    if not str(path).lower().endswith(".json"):
        raise ValueError(
            "legacy profile/template retired at platform stage "
            "1.2; pass the schema v2 registry JSON "
            "(REGISTRY_PATH), got: %s" % path)
    if not os.path.isfile(path):
        raise FileNotFoundError(
            "registry JSON not found: %s\nsearched:\n  %s"
            % (path, "\n  ".join(searched or [path])))
    return load_registry_items(path, vdd, mode)
