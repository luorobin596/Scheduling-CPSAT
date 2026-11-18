"""Check decoded assignments against source configuration; no CP model imports."""
from collections import Counter
from itertools import combinations

from .calendar import expand
from .contracts import IndependentSlot


def violations(config, days, rests, assignments):
    checks=[]
    dates={d.date for d in days}
    if any(a.date not in dates for a in assignments):
        checks.append("DATE_OUTSIDE_RUN")
    people={s.staff_id:s for s in config.staff}
    shifts={s.shift_id:s for s in config.shifts}
    for day in expand(config):
        if day.date not in dates:
            continue
        rows=[r for r in assignments if r.date==day.date]
        counts=Counter((r.shift_id,r.role_id) for r in rows)
        blocked=set()
        obligatory=Counter()
        for f in day.fixed:
            cell=(f.shift_id,f.role_id)
            if f.shift_id in day.available[f.staff_id]-day.off.get(f.staff_id,frozenset()):
                if not any(r.staff_id==f.staff_id and (r.shift_id,r.role_id)==cell for r in rows):
                    checks.append("MISSING_FIXED")
                obligatory[cell]+=1
            elif f.allow_substitution:
                obligatory[cell]+=1
            else:
                blocked.add(cell)
        if any(counts[cell]<n for cell,n in obligatory.items()):
            checks.append("MISSING_SUBSTITUTE")
        allowed=set()
        for slot in config.coverage.slots:
            if slot.weekday!=day.weekday or slot.shift_id not in day.open_shifts:
                continue
            shift=slot.shift_id
            if isinstance(slot,IndependentSlot):
                cell=(shift,slot.role_id)
                if cell in blocked:
                    continue
                n=counts[cell]
                if slot.maximum_count:
                    allowed.add(cell)
            else:
                n=sum(r.shift_id==shift for r in rows)
                for req in slot.role_requirements:
                    cell=(shift,req.role_id)
                    if cell not in blocked:
                        if req.maximum_count and slot.maximum_count:
                            allowed.add(cell)
                        if not req.minimum_count<=counts[cell]<=req.maximum_count:
                            checks.append("ROLE_COUNT")
            if not slot.minimum_full_time<=n<=slot.maximum_count:
                checks.append("SHIFT_COUNT")
        for row in rows:
            staff=people.get(row.staff_id)
            if (staff is None or staff.employment_type!="FT" or row.role_id not in staff.role_ids or
                    (row.shift_id,row.role_id) not in allowed or row.shift_id not in day.available[row.staff_id]
                    or row.shift_id in day.off.get(row.staff_id,()) or day.date in rests.get(row.staff_id,())):
                checks.append("ILLEGAL_ASSIGNMENT")
        for person,s in people.items():
            if s.employment_type!="FT":
                continue
            assigned=[shifts[r.shift_id] for r in rows if r.staff_id==person and r.shift_id in shifts]
            if len(assigned)>2 or any(a.start_time<b.end_time and b.start_time<a.end_time for a,b in combinations(assigned,2)):
                checks.append("DAILY_LIMIT_OR_OVERLAP")
            if not day.required.get(person,frozenset()) <= {a.shift_id for a in assigned}:
                checks.append("MISSING_REQUESTED_SHIFT")
            if not assigned and day.date not in rests.get(person,()) and any(
                r in s.role_ids and shift in day.available[person]-day.off.get(person,frozenset()) for shift,r in allowed):
                checks.append("UNREQUESTED_OFF")
        for req in config.coverage.daily_distinct_minimums:
            if req.weekday!=day.weekday or not day.open_shifts:
                continue
            role=next(r for r in config.roles if r.role_id==req.role_id)
            if any((shift,req.role_id) not in blocked for w in role.weekly_open if w.weekday==day.weekday
                   for shift in w.shift_ids if shift in day.open_shifts):
                if len({r.staff_id for r in rows if r.role_id==req.role_id})<req.minimum_count:
                    checks.append("DAILY_ROLE_MINIMUM")
    return checks
