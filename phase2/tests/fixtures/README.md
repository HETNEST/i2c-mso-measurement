# Test fixtures (v37.9)

Shipped so the package verifies standalone (clean extraction,
no files outside the package):

- `example_waveforms/i2c_ALL.csv`, `Tek000_ALL.csv` — Maintainer'
  MSO46B I2C captures (own recordings, 2026-12), golden
  measurement inputs.
- `event_table_TEK000.csv` — oscilloscope event-table export
  for the Tek000 capture.
- `golden/` — Phase 1 golden result CSV / measurements JSON
  for i2c_ALL and Tek000; `golden/tek001/` is a trimmed
  summary (value/margin/pass/worst only) of the Tek001 golden
  JSON.
- `Tek001_ALL.csv` (555 MB) is NOT shipped; tests needing it
  skip cleanly when absent.

In the shipped package these are also placed at
`files/example_waveforms/`, `files/event_table_TEK000.csv`
and `phase1/output/` so test paths resolve unchanged.
