from dataclasses import dataclass
from datetime import date
from uuid import UUID


@dataclass(frozen=True)
class Metrics:
    singles: tuple[int, ...]
    hours: tuple[int, ...]
    capacities: tuple[int, ...]
    weekly_singles: tuple[tuple[int, ...], ...]
    late: tuple[tuple[int, ...], ...]
    ac: tuple[tuple[int, ...], ...]
    early: tuple[tuple[int, ...], ...]
    bc: tuple[tuple[int, ...], ...]
    ab: tuple[tuple[int, ...], ...]
    late_targets: tuple[tuple[int, ...], ...]
    ac_targets: tuple[tuple[int, ...], ...]
    early_targets: tuple[tuple[int, ...], ...]
    other_patterns: tuple[tuple[tuple[int, ...], ...], ...] | None = None


@dataclass(frozen=True)
class Assignment:
    staff_id: UUID
    date: date
    shift_id: UUID
    role_id: UUID
