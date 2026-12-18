"""Phase 2 live SCPI measurement package (Stage 0 + Stage 1).

Modules: live_session (VISA transport), capability (capability
profile), instrument (SCPI builders), waveform_fetch (CURVe?
fetch/convert/validate), fake_session (offline test double),
acquisition (Stage 1 flow), live_measure (Phase 1 engine adapter),
statistics (D-1 cross-capture statistics), event_table (G6 schema
discovery + cross-check), wfm_isf (D-4 offline formats).
Entry point: run_live.py. Tests: tests/test_phase2_stage1.py.
"""
