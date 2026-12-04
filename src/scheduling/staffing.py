"""Daily distinct staffing bounds implied by the open shift requirements."""

from collections import defaultdict
from collections.abc import Set
from uuid import UUID

from .contracts import Configuration, IndependentSlot


def daily_role_minimums(
    config: Configuration,
    weekday: int,
    open_shifts: Set[UUID],
    closed_cells: Set[tuple[UUID, UUID]],
    max_shifts: int,
) -> dict[UUID, int]:
    """Use explicit rules for saved legacy inputs or derive bounds for the actual day."""
    by_role: dict[UUID, dict[UUID, int]] = defaultdict(dict)
    for slot in config.coverage.slots:
        shift = slot.shift_id
        if slot.weekday != weekday or shift not in open_shifts:
            continue
        if isinstance(slot, IndependentSlot):
            if (shift, slot.role_id) not in closed_cells:
                by_role[slot.role_id][shift] = slot.minimum_full_time
        else:
            active = [req for req in slot.role_requirements if (shift, req.role_id) not in closed_cells]
            capacity = sum(req.maximum_count for req in active)
            for req in active:
                other_capacity = capacity - req.maximum_count
                by_role[req.role_id][shift] = max(req.minimum_count, slot.minimum_full_time - other_capacity)

    explicit = config.coverage.daily_distinct_minimums
    if explicit is not None:
        return {req.role_id: req.minimum_count for req in explicit if req.weekday == weekday and req.role_id in by_role}

    shifts = {shift.shift_id: shift for shift in config.shifts}
    per_person = max(1, max_shifts)
    result = {}
    for role, minimums in by_role.items():
        # Overlapping shifts need separate staff, and each person covers at most max_shifts.
        times = [(shifts[shift].start_time, shifts[shift].end_time, minimum) for shift, minimum in minimums.items()]
        peak = max(sum(n for start, end, n in times if start <= point < end) for point, _, _ in times)
        minimum = max(peak, (sum(minimums.values()) + per_person - 1) // per_person)
        if minimum:
            result[role] = minimum
    return result
