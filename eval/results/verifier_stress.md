# Verifier Grounding Stress Test (Tampered DEV Findings, Deterministic No-LLM)

Compares **B3 (deterministic AST / single-rule Semgrep Verifier)** against **A1 (`verify=False`)** when real verifiable findings from DEV are systematically tampered.
Without verification (`A1`), 100% of tampered claims remain unchallenged in the report.

| Tamper Type | N | Contradicted / Dropped | Inconclusive / Downgraded | Wrongly Confirmed | A1 (no verify) Kept |
|---|---:|---:|---:|---:|---:|
| `a_shift_line_plus_20` | 10 | 10 (100.0%) | 0 (0.0%) | 0 (0.0%) | 10 (100.0%) |
| `b_wrong_target_edge` | 8 | 8 (100.0%) | 0 (0.0%) | 0 (0.0%) | 8 (100.0%) |
| `c_mismatch_semgrep_rule` | 2 | 2 (100.0%) | 0 (0.0%) | 0 (0.0%) | 2 (100.0%) |
| `d_wrong_existing_file` | 10 | 10 (100.0%) | 0 (0.0%) | 0 (0.0%) | 10 (100.0%) |
| **Total** | **30** | **30 (100.0%)** | **0** | **0** | **30 (100.0%)** |
