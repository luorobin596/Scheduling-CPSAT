# Tasks

## 1. Independent Scorer & Oracle (L09–L10 Two-Sided AC Deviation)

- [x] 1.1 Update `src/scheduling/scoring.py` (`score`) to compute two-sided AC deviation `|actual - target|` (sum and sum of squares) at L09–L10 while keeping `late` (L07–L08) and `early` (L14–L15) one-sided and preserving `OBJECTIVE_NAMES` keys; update `tests/test_scoring.py` and `tests/test_solver_oracle.py` (`oracle`) with unit tests verifying `[1, 1, 1, 1, 1]` beats `[2, 2, 2, 2, 2]` and `[2, 2, 1, 1, 1]` beats both `[3, 1, 1, 1, 1]` and `[2, 2, 2, 2, 2]`, and verify `uv run pytest tests/test_scoring.py` passes.

## 2. CP-SAT Solver Objectives

- [x] 2.1 Add `_ObjectiveBuilder.deviations` in `src/scheduling/solver.py` using exact integer `add_abs_equality` linearization and wire it into `build_19_objectives` for L09–L10 (`ac_vars`, `ac_targets`); verify `uv run pytest tests/test_solver_oracle.py tests/test_month_optimization.py` passes with exact parity between CP-SAT and `scoring.score`.

## 3. Clinic 2027-01 Regression & Full Verification

- [x] 3.1 Add an end-to-end regression test covering the 2027-01 clinic parameters (specifically the seeds that previously produced `[2, 2, 2, 2, 2]` in normal schedules) verifying `ac_deficit_sum == 0` (`AC = [1, 1, 1, 1, 1]` for all target-1 weeks) and zero hard-constraint violations across normal and backfill snapshots; verify `uv run pytest` passes across the full suite.

## Workflow follow-up

- Sync specs / archive `2026-12-05-two-sided-ac-deviation` into `openspec/specs/comfort-scheduling/spec.md` once implementation and review are complete.
