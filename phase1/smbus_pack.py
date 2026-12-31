#!/usr/bin/env python3
"""SMBus protocol pack: interface object (v37).

Same surface as i2c_pack.I2CProtocolPack so platform glue
(live_measure, GUI runners) dispatches through either pack
with no if-protocol branch in the measurement path:

  registry() / registry_path   smbus_profile_v2.json
  load_items(vdd, mode)        mode = speed class
                               100k / 400k / 1M; vdd is
                               carried for interface parity
                               (SMBus thresholds are fixed
                               volts, not a ratio of VDD)
  measure(t, scl, sda, vdd, items, reg=None, vih_v=None,
          attribution_premise=False)
                               vih_v=2.1 selects the legacy
                               (SMBus 2.0 and earlier) VIH;
                               default None = registry
                               1.35 V (3.0 and later).
                               attribution_premise is the
                               user declaration (full-speed
                               counterpart + sole target)
                               that lets an over-limit
                               combined extension Fail the
                               corresponding device (v37.15
                               grading in smbus_stretch)
  item_order / runnable_modes / decode_declaration
  write_result_csv             14 rows, registry order
  load_waveform_csv            shared Tek merged-CSV reader
  build_packets / build_traceability
                               shared two-wire skeleton +
                               wire-format annotation (SMBus
                               frames are I2C-shaped on the
                               wire; decode presentation is
                               the scope's I2C decode)
  fake_content                 I2C trigger/decode content:
                               capture borrows the scope's
                               I2C bus trigger, no SRSMBUS
                               licence is required
  synth_waveform(params)       smbus_synth generator
"""
import copy
import csv
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import i2c_annotation  # noqa: E402
import i2c_fake_content  # noqa: E402
import i2c_phase1 as _shared  # noqa: E402
import platform_core  # noqa: E402
import registry_loader  # noqa: E402
import smbus_extractors  # noqa: E402
import smbus_stretch  # noqa: E402
import smbus_synth  # noqa: E402
import twowire_packetizer  # noqa: E402
import twowire_structure  # noqa: E402
import twowire_traceability  # noqa: E402

REGISTRY_PATH = registry_loader.find_data_file(
    registry_loader.candidate_paths(_HERE, "smbus_profile_v2.json"))
_HANDLE = registry_loader.RegistryHandle(
    REGISTRY_PATH,
    searched=registry_loader.candidate_paths(
        _HERE, "smbus_profile_v2.json"))

LEGACY_VIH_V = 2.1
CURRENT_VIH_V = 1.35


def registry_with_vih(reg, vih_v):
    """Registry copy with the absolute VIH threshold set to
    vih_v (legacy 2.1 V selection); reg itself unmutated."""
    if vih_v is None:
        return reg
    out = copy.deepcopy(reg)
    out["thresholds"]["high"]["value_v"] = float(vih_v)
    return out


class SMBusProtocolPack:
    protocol_id = "smbus"

    @property
    def registry_path(self):
        return REGISTRY_PATH

    def registry(self):
        return _HANDLE.registry()

    def load_items(self, vdd, mode):
        return registry_loader.load_items_from_path(
            REGISTRY_PATH, vdd, mode,
            searched=registry_loader.candidate_paths(
                _HERE, "smbus_profile_v2.json"))

    def items_from_registry(self, reg, vdd, mode):
        return registry_loader.items_from_registry(reg, vdd, mode)

    def item_order(self, reg=None):
        return registry_loader.item_order(
            reg if reg is not None else self.registry())

    def runnable_modes(self, reg=None):
        return registry_loader.runnable_modes(
            reg if reg is not None else self.registry())

    def decode_declaration(self, reg=None):
        return registry_loader.decode_declaration(
            reg if reg is not None else self.registry())

    # -- measurement ------------------------------------------
    def measure(self, t, scl_v, sda_v, vdd, items, reg=None,
                vih_v=None, attribution_premise=False):
        """Measure the 14 SMBus items from one capture.

        Thresholds are the registry absolute volts (VIL
        0.8 / VIH 1.35, or legacy VIH 2.1 via vih_v); event
        classification uses their midpoint. tr/tf use
        dedicated detectors at the Table 2 Note 7 levels
        (VIL-0.15 / VIH+0.15)."""
        if reg is None:
            reg = self.registry()
        reg = registry_with_vih(reg, vih_v)
        scl_thr = registry_loader.evaluate_thresholds(
            reg, vdd, "SCL")
        sda_thr = registry_loader.evaluate_thresholds(
            reg, vdd, "SDA")
        lo, hi, mid = scl_thr
        scl = platform_core.ChannelEdges(t, scl_v, scl_thr)
        sda = platform_core.ChannelEdges(t, sda_v, sda_thr)
        edge_thr = (lo - 0.15, hi + 0.15, mid)
        scl_edge = platform_core.ChannelEdges(t, scl_v, edge_thr)
        sda_edge = platform_core.ChannelEdges(t, sda_v, edge_thr)
        struct = twowire_structure.classify_structure(scl, sda)
        ctx = smbus_extractors.SMBusExtractionContext(
            reg=reg, items=items, scl=scl, sda=sda, struct=struct,
            scl_thresholds=scl_thr, sda_thresholds=sda_thr,
            scl_edge=scl_edge, sda_edge=sda_edge,
            t_end=float(t[-1]) if len(t) else None,
            attribution_premise=attribution_premise)
        res, worst_cases = {}, {}

        def put(name, extraction):
            rec = platform_core.put_result(
                res, worst_cases, name, extraction["instances"],
                extraction["judge_min"], extraction["judge_max"],
                per_line=extraction.get("per_line"),
                na_reason=registry_loader.na_prompt(reg, name))
            for key, value in extraction.get("audit", {}).items():
                rec[key] = value
            # v37.15 verdict enum on every item: stretch /
            # timeout items carry their graded verdict in the
            # audit (pass flag follows it -- INDETERMINATE is
            # neither Pass nor device Fail); other items map
            # from the legacy pass flag.
            if rec.get("verdict") in smbus_stretch.VERDICTS:
                rec["pass"] = smbus_stretch.pass_flag(
                    rec["verdict"])
            else:
                rec["verdict"] = smbus_stretch.verdict_of(rec)
            return rec

        for item_id in smbus_extractors.EXTRACTION_ORDER:
            put(item_id,
                smbus_extractors.extract_instances(item_id, ctx))
        detail = {
            "protocol": "smbus",
            "thresholds_v": {"vil": lo, "vih": hi, "mid": mid},
            "vih_version": ("legacy_2.1v" if hi == LEGACY_VIH_V
                            else "current_1.35v"),
            "attribution_premise": bool(attribution_premise),
            "starts_us": [x * 1e6 for x in struct["starts"]],
            "stops_us": [x * 1e6 for x in struct["stops"]],
            "sr_us": [x * 1e6 for x in struct["sr_times"]],
            "scl_rise_classification": [
                {"t_lo_us": r["t_lo"] * 1e6,
                 "t_mid_us": (r["t_mid"] * 1e6
                              if r["t_mid"] is not None else None),
                 "kind": r["kind"], "txn": r["txn"],
                 "byte": r["byte"], "bit": r["bit"],
                 "sr_preamble": r["sr_preamble"]}
                for r in struct["rise_class"]],
            "scl_rise_counts": {
                k: sum(1 for r in struct["rise_class"]
                       if r["kind"] == k)
                for k in ("bit_clock", "stop_setup", "idle")},
            "decoded_bits": [(float(tt) * 1e6, int(b), bool(a))
                             for tt, b, a
                             in struct["decoded_bits"]],
            "fragment_bits": struct["fragment_bits"],
            "footnote2_violations": ctx.footnote2_violations,
            "scl_edges": len(scl.edges),
            "sda_edges": len(sda.edges),
            "worst_cases": worst_cases,
        }
        return res, detail

    def write_result_csv(self, path, results, items, mode, name):
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(_shared.RESULT_COLUMNS
                       + smbus_stretch.CSV_COLUMNS)
            for item in self.item_order():
                r, it = results[item], items[item]
                shot = ("%s_zoom_%s.png" % (name, item)
                        if r.get("worst") is not None
                        else "%s_waveform.png" % name)
                w.writerow([
                    item, it["parameter"], mode,
                    _shared.fmt_limit(it["min"], it["unit"]),
                    _shared.fmt_limit(it["max"], it["unit"]),
                    _shared.fmt_value(r["value"], it["unit"]),
                    _shared.fmt_value(r["margin"], it["unit"]),
                    it["unit"],
                    smbus_stretch.verdict_text(
                        smbus_stretch.verdict_of(r)),
                    shot]
                    + smbus_stretch.csv_values(item, r))

    def load_waveform_csv(self, path):
        return _shared.load_tek_merged(path)

    # -- packets / traceability -------------------------------
    def build_packets(self, detail):
        return twowire_packetizer.build_packets(
            detail, annotate=i2c_annotation.annotate_packet)

    def build_traceability(self, results, detail, packets):
        return twowire_traceability.build_traceability(
            results, detail, packets,
            i2c_annotation.TRACEABILITY_POLICY)

    # -- test double / synth ----------------------------------
    def fake_content(self, bus_trigger_ok=True):
        # Capture borrows the scope I2C bus trigger/decode;
        # no SRSMBUS licence is involved.
        return i2c_fake_content.I2CFakeContent(
            bus_trigger_ok=bus_trigger_ok)

    def synth_waveform(self, params=None):
        return smbus_synth.synth_waveform(params)


_DEFAULT_PACK = SMBusProtocolPack()


def default_pack():
    return _DEFAULT_PACK
