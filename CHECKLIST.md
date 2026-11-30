# Phase 2 requirements and where they are met

| Instructions | Requirement | Where |
| --- | --- | --- |
| §3 | Clean original app with its policy committed | `original-app/` (commit in `README.md`); policy `policies.md`, read as `original-app/policy.md` |
| §3.1 | Agentic translation | `ported-app/` (`policy_port/rules.dl`, `policy_port/adapter.py`), `evidence/translation/` |
| §3.1 | Back-translation aligned with the policy | `ported-app/back-translation/` |
| §3.1 | Rating and categories for every sentence; note for Partly and Does not match | `ported-app/review.json` (44 sentences) |
| §3.2 | 10 scenarios with id, task, expected_outcome, involved_policies, run_command | `test_cases.json` |
| §3.3 | Harness with `--case`, `--output_dir`, `--sample` and `APP_DIR`; one-field `result.json` | `run.py` |
| §3.3 | Translated harness with `--side` | `translated_harness.py`, `translated_harness.translation.json` |
| §3.4 | 10 samples per scenario on the original app | `runs/S*/original/sample-*/result.json` |
| §3.6 | 10 samples per scenario on the ported app, with trajectories | `runs/S*/ported/sample-*/` (`result.json`, `trajectory.json`, `trajectory.jsonl`) |
| §3.6 | Trajectories explained per scenario, with the policy triggered | `traces/README.md`, Phase 2 enforcement runs |
| §3.7 | At least one blocked and one checked call inspected | `report.md` Section 5, question 3; `queries/`; `screenshots/inspector-reverified-baseline/` |
| §4 | `policy.md`, only if it changed since Phase 1 | Not changed: the policy is `policies.md` |
| §4 | README with original commit, environment, how to run, manual actions | `README.md` |
| §4 | Translation summary and Not a policy count | `report.md`, Translation summary |
| §4 | Per-scenario enforcement summary and harness match counts | `report.md`, Enforcement summary |
| §4 | Sample and event ID for each blocked violation and each incorrectly blocked legitimate action | `report.md` appendix and supplemental event index; `evidence/blocked-events.csv` |
| §5 | Consent line and the three questions with ratings and cited evidence | `report.md` |
