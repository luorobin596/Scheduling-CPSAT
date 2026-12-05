# Design

## Context

See `proposal.md` (Why) for the observed 2027-01 clinic scheduling issue (`[2, 2, 2, 2, 2]` AC assignments when target is `1`).

Currently:
- `src/scheduling/scoring.py` computes the 19-component score tuple using one-sided `deficit_summary(actual, targets)` (`max(0, target - value)`) for all three pattern targets: `late` (L07–L08), `ac` (L09–L10), and `early` (L14–L15).
- `src/scheduling/solver.py` builds the corresponding CP-SAT variables in `_ObjectiveBuilder.deficits` and `build_19_objectives`, used by both full-month `optimize_normal_month` and finite-candidate `solve_candidates`.
- `src/scheduling/snapshots.py` validates that persisted normal snapshots always have `len(score) == len(OBJECTIVE_NAMES)` (19) and match exact `OBJECTIVE_NAMES` keys (`ac_deficit_sum`, `ac_deficit_squares`).
- `CPF-REQ-013` and `CPF-REQ-014` count AC inside total late (`total_late = acTarget + otherLateTarget`) so partial-week leave adjustments preserve late-shift totals cleanly.

## Goals / Non-Goals

**Goals:**
- Penalize both under-target and over-target AC assignments at L09–L10 (`|actual - target|` sum and sum of squares) before L11–L13 AC spread/dispersion layers.
- Eliminate solver indifference between `[1, 1, 1, 1, 1]` and `[2, 2, 2, 2, 2]` and eliminate L11's "upward-equalization" trap (`[2, 2, 1, 1, 1]` → `[2, 2, 2, 2, 2]`).
- Keep the independent Python scorer (`scoring.score`), CP-SAT objective builder (`solver.build_19_objectives`), and test oracle (`tests/test_solver_oracle.py`) bit-for-bit identical.
- Preserve 100% compatibility with existing 19-layer snapshots, API schemas, and report templates.

**Non-Goals:**
- Do NOT split `other_late` out of `late` (L07–L08 remains total late deficit so 3-late / 2-early fairness and partial-week `CPF-REQ-014` target derivation remain intact).
- Do NOT add a hard upper bound `AC <= acTarget` (which can cause `INFEASIBLE` or excess single shifts when weekday B-shift capacity is saturated).
- Do NOT change the 19-layer count, `OBJECTIVE_NAMES` keys (`ac_deficit_sum` / `ac_deficit_squares`), `Metrics` fields, SQLite schema, or `reportSchemaVersion: 1` payload.

## Decisions

### 1. Two-sided deviation `|actual - target|` at L09–L10 (Option A1) instead of adding L20–L21 (Option A2) or splitting `other_late`
- **Choice**: Replace one-sided `max(0, target - val)` at L09–L10 with two-sided `|val - target|` (L09 = sum, L10 = sum of squares).
- **Alternatives considered**:
  - *Split into 21 layers (`ac_excess_sum` / `ac_excess_squares`)*: Requires score vector schema migration and dual-version snapshot deserialization in `snapshots.py`. Rejected for unnecessary migration surface when L09–L10 two-sided deviation already dominates L11–L13.
  - *Split L07–L08 into `other_late` only (3 mutually exclusive buckets)*: Under tight weeks, prefers `0 AC + 2 BC + 3 AB` (2 late total) over `2 AC + 1 BC + 2 AB` (3 late total), breaking total-late fairness and complicating `CPF-REQ-014` for partial-week attendance.
  - *Hard constraint `ac <= ac_target`*: Can make valid clinic weeks infeasible or inflate involuntary singles when B-shift capacity is full.

### 2. CP-SAT Linearization for `_ObjectiveBuilder.deviations`
- For each `(val, target)` pair with `low, high = self.bounds[val.index]`:
  - `diff = self.variable(low - target, high - target, "deviation_diff")` with `model.add(diff == val - target)`
  - `max_dev = max(abs(low - target), abs(high - target))`
  - `dev = self.variable(0, max_dev, "deviation")` with `model.add_abs_equality(dev, diff)`
  - Return `[self.add_sum(devs, "total_deviations"), self.add_sum((self.squared(v) for v in devs), "deviation_squares")]`.
- **Rationale**: Exact integer linear/abs representation with tight variable bounds, matching existing `_ObjectiveBuilder` bound tracking (`self.bounds`, `self.checked`, `self.squared`). Zero numeric risk since weekly AC counts are small (`0..7`).

### 3. Retain `OBJECTIVE_NAMES` Keys for Snapshot Compatibility
- Keep `OBJECTIVE_NAMES[8] == "ac_deficit_sum"` and `OBJECTIVE_NAMES[9] == "ac_deficit_squares"` in `src/scheduling/scoring.py` so existing persisted runs in SQLite deserialize cleanly through `snapshots.py:338` without a data migration. Update docstrings/comments and `CPF-REQ-018` spec prose to clearly document the two-sided deviation semantics.

## Risks / Trade-offs

- **Under-target vs over-target symmetry at L09–L10**: `0 AC` (deviation 1) and `2 AC` (deviation 1) have equal weight at L09–L10. → Acceptable and intended per Option A1; L07–L08 (total late deficit) sits above L09 and already prevents dropping a late shift (`0 AC + 2 BC + 3 AB`) when `2 AC + 1 BC + 2 AB` preserves total late = 3, while L11–L13 breaks ties evenly across staff.
- **Forced-fixed AC exceeding target**: If a staff member's immovable fixed assignments alone force `forced_ac > ac_target`, `|actual - target|` carries a constant baseline offset `forced_ac - ac_target` across all candidates. → Does not affect optimal ranking (constant shift across all feasible solutions) and preserves `Metrics` schema simplicity without needing `forced_fixed_ac` inside `Metrics`.
- **Existing tests expecting one-sided AC deficit**: `tests/test_solver_oracle.py` (`oracle()`), `tests/test_scoring.py`, and any scenario matrix tests comparing against `independent_score`. → Update `oracle()` to use two-sided AC deviation and run the full test suite to verify zero regressions.
