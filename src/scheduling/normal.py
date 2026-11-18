"""Build first-round assignment variables; the feasibility entry point has no objectives."""

from collections import defaultdict
from itertools import combinations

from ortools.sat.python import cp_model

from .contracts import IndependentSlot
from .domain import Assignment


def build_normal(config, days, rests):
    model = cp_model.CpModel()
    variables = {}
    shifts = {s.shift_id:s for s in config.shifts}
    for day in days:
        staffing = defaultdict(list)
        at_shift = defaultdict(list)
        staff_work = defaultdict(list)
        role_day = defaultdict(list)
        unavailable_fixed = [f for f in day.fixed if f.shift_id not in day.available[f.staff_id]
                             or f.shift_id in day.off.get(f.staff_id,())]
        closed = {(f.shift_id,f.role_id) for f in unavailable_fixed if not f.allow_substitution}
        slots = [s for s in config.coverage.slots if s.weekday==day.weekday and s.shift_id in day.open_shifts]
        for slot in slots:
            shift = slot.shift_id
            roles = [(slot.role_id,slot.maximum_count)] if isinstance(slot,IndependentSlot) else [
                (r.role_id,r.maximum_count) for r in slot.role_requirements]
            for role, upper in roles:
                if (shift,role) in closed or not upper or not slot.maximum_count:
                    continue
                for s in config.staff:
                    person = s.staff_id
                    if (s.employment_type!="FT" or role not in s.role_ids or shift not in day.available[person]
                            or day.date in rests.get(person,()) or shift in day.off.get(person,())):
                        continue
                    row = Assignment(person,day.date,shift,role)
                    assigned = model.new_bool_var("assignment")
                    variables[row] = assigned
                    staffing[shift,role].append(assigned)
                    at_shift[person,shift].append(assigned)
                    staff_work[person].append((shift,assigned))
                    role_day[role,person].append(assigned)
        for s in config.staff:
            person=s.staff_id
            if s.employment_type!="FT":
                continue
            work=staff_work[person]
            if work:
                model.add_linear_constraint(sum(v for _,v in work),1,2)
            for (a,x),(b,y) in combinations(work,2):
                if shifts[a].start_time < shifts[b].end_time and shifts[b].start_time < shifts[a].end_time:
                    model.add(x+y<=1)
            for shift in day.required.get(person,()):
                model.add(sum(at_shift[person,shift])==1)
        replacements=defaultdict(int)
        for f in day.fixed:
            if f in unavailable_fixed:
                if f.allow_substitution:
                    replacements[f.shift_id,f.role_id]+=1
            else:
                model.add(variables.get(Assignment(f.staff_id,day.date,f.shift_id,f.role_id),0)==1)
                replacements[f.shift_id,f.role_id]+=1
        for cell,minimum in replacements.items():
            model.add(sum(staffing[cell])>=minimum)
        for slot in slots:
            shift=slot.shift_id
            if isinstance(slot,IndependentSlot):
                if (shift,slot.role_id) in closed:
                    continue
                total=sum(staffing[shift,slot.role_id])
            else:
                total=0
                for r in slot.role_requirements:
                    if (shift,r.role_id) not in closed:
                        count=sum(staffing[shift,r.role_id])
                        model.add_linear_constraint(count,r.minimum_count,r.maximum_count)
                        total+=count
            model.add_linear_constraint(total,slot.minimum_full_time,slot.maximum_count)
        for req in config.coverage.daily_distinct_minimums:
            if req.weekday!=day.weekday or not day.open_shifts:
                continue
            if not any((shift,req.role_id) not in closed and any(r.role_id==req.role_id and
                       any(w.weekday==day.weekday and shift in w.shift_ids for w in r.weekly_open)
                       for r in config.roles) for shift in day.open_shifts):
                continue
            present=[]
            for (role,_),work in role_day.items():
                if role==req.role_id:
                    worked=model.new_bool_var("distinct_person")
                    model.add_max_equality(worked,work)
                    present.append(worked)
            model.add(sum(present)>=req.minimum_count)
    return model,variables


def normal(config, days, rests):
    model,variables=build_normal(config,days,rests)
    error=model.validate()
    if error:
        raise ValueError(error)
    solver=cp_model.CpSolver()
    solver.parameters.num_search_workers=1
    solver.parameters.max_time_in_seconds=5
    status=solver.solve(model)
    if status==cp_model.INFEASIBLE:
        return None
    if status not in (cp_model.OPTIMAL,cp_model.FEASIBLE):
        raise RuntimeError(solver.status_name(status))
    return [row for row,var in variables.items() if solver.value(var)]
