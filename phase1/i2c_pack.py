#!/usr/bin/env python3
"""I2C protocol pack: interface object (stage 1.8).

Stage 1 milestone: the I2C pack is the original behaviour
behind one interface, and platform glue (live_measure /
run_live) dispatches through it instead of importing the pack
engine directly. A second protocol supplies an object with
the same surface; platform code gains no if-protocol branch.

Surface (the stage-0 frozen interface, as landed by 1.1-1.8):
  registry() / registry_path   schema v2 registry (lazy handle;
                               importing never reads the file,
                               waveform-first save semantics)
  load_items(vdd, mode)        items dict, re-read + validated
                               from the registry file per call
                               (historical load_profile path)
  items_from_registry(reg, vdd, mode)
  measure(t, scl, sda, vdd, items, reg=None)
                               reg is passed EXPLICITLY to the
                               engine on every product dispatch
                               (stage 1.8 ruling): when the
                               caller supplies none, this pack
                               resolves its registry handle and
                               passes that object -- the same
                               object the engine's lazy default
                               would have used, so values are
                               unchanged. measure(reg=None) keeps
                               its default for existing callers
                               and tests; no product path relies
                               on the implicit default any more.
  item_order(reg=None) / runnable_modes(reg=None)
  decode_declaration(reg=None)
  write_result_csv(path, results, items, mode, name)
  load_waveform_csv(path)      Tek merged-CSV reader
  build_packets(detail)        two-wire skeleton + this pack's
                               annotate hook
  build_traceability(results, detail, packets)
                               two-wire skeleton + this pack's
                               anchor-rule policy
  fake_content(bus_trigger_ok=True)
                               FakeSession scripted content
                               object (injection point, F-B)
  synth_waveform(params, vdd=5.0, dt=...)

The pack is stateless apart from the engine's lazy registry
handle; default_pack() returns the shared instance.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import i2c_annotation  # noqa: E402
import i2c_fake_content  # noqa: E402
import i2c_phase1 as _engine  # noqa: E402
import registry_loader  # noqa: E402
import twowire_packetizer  # noqa: E402
import twowire_traceability  # noqa: E402


class I2CProtocolPack:
    """The I2C pack behind the protocol-pack interface."""

    protocol_id = "i2c"

    # -- registry / items -------------------------------------
    @property
    def registry_path(self):
        return _engine.REGISTRY_PATH

    def registry(self):
        """Validated product registry (lazy, cached handle)."""
        return _engine.registry()

    def load_items(self, vdd, mode):
        """Items for mode/vdd, registry file re-read and
        re-validated on every call (historical semantics)."""
        return _engine.load_profile(_engine.REGISTRY_PATH,
                                    vdd, mode)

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
    def measure(self, t, scl_v, sda_v, vdd, items, reg=None):
        """Measure one capture. `reg` is always passed
        explicitly to the engine (stage 1.8 ruling); resolving
        the pack registry here yields the identical object the
        engine default would have used."""
        if reg is None:
            reg = self.registry()
        return _engine.measure(t, scl_v, sda_v, vdd, items,
                               reg=reg)

    def write_result_csv(self, path, results, items, mode, name):
        return _engine.write_result_csv(path, results, items,
                                        mode, name)

    def load_waveform_csv(self, path):
        return _engine.load_tek_merged(path)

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
        return i2c_fake_content.I2CFakeContent(
            bus_trigger_ok=bus_trigger_ok)

    def synth_waveform(self, params, vdd=5.0, dt=2e-9):
        return _engine.synth_waveform(params, vdd=vdd, dt=dt)


_DEFAULT_PACK = I2CProtocolPack()


def default_pack():
    """The shipped product's protocol pack (I2C). Composition
    roots (run_live, GUI entry) take the pack from here and
    pass it down; platform glue accepts a pack parameter and
    only falls back to this default for existing callers."""
    return _DEFAULT_PACK
