from copy import deepcopy
from uuid import UUID
from dataclasses import replace

from scheduling.calendar import expand
from scheduling.contracts import Configuration
from scheduling.normal import normal
from scheduling.validation import violations
from tests.conftest import uid


def three_role_fixture(artificial):
    first=artificial["staff"][0]
    artificial["staff"]=[{**deepcopy(first),"staffId":uid(i),"roleIds":[uid(3) if i==6 else uid(2)]}
                         for i in (4,5,6,7)]
    artificial["staff"][-1]["employmentType"]="PT"
    return Configuration.model_validate(artificial)


def test_shared_three_with_minimum_one_and_part_timer(artificial):
    c=three_role_fixture(artificial)
    days=[d for d in expand(c) if d.date.isoformat()=="2026-11-02"]
    rows=normal(c,days,{})
    assert rows is not None and len(rows)==3
    assert {r.staff_id for r in rows}=={UUID(uid(i)) for i in (4,5,6)}
    assert {r.role_id for r in rows if r.staff_id==UUID(uid(6))}=={UUID(uid(3))}
    assert not violations(c,days,{},rows)


def test_validator_rejects_arbitrary_off_and_duplicate_assignment(artificial):
    c=three_role_fixture(artificial)
    days=[d for d in expand(c) if d.date.isoformat()=="2026-11-02"]
    assert violations(c,days,{},[])
    rows=normal(c,days,{})
    assert violations(c,days,{},rows+rows[:1])
    assert violations(c,days,{},[replace(rows[0],staff_id=UUID(uid(7))),*rows[1:]])


def test_preserve_shared_minimum_when_fixed_role_closes(artificial):
    # The other role must absorb the entire shared hard minimum.
    c=three_role_fixture(artificial)
    config=c.model_dump(by_alias=True,mode="json")
    config["coverage"]["slots"][0]["minimumFullTime"]=2
    config["fixedAssignments"]=[{"templateId":uid(33),"weekday":1,"shiftId":uid(1),"roleId":uid(3),
                                 "staffId":uid(6),"allowSubstitution":False}]
    config["requests"]=[{"staffId":uid(6),"submissionState":"SUBMITTED","days":[
        {"date":"2026-11-02","kind":"FULL_OFF","offShiftIds":[]}]}]
    c=Configuration.model_validate(config)
    days=[d for d in expand(c) if d.date.isoformat()=="2026-11-02"]
    rows=normal(c,days,{})
    assert len(rows)==2 and all(r.role_id==UUID(uid(2)) for r in rows)
    assert not violations(c,days,{},rows)
    config["fixedAssignments"][0]["allowSubstitution"]=True
    c=Configuration.model_validate(config)
    days=[d for d in expand(c) if d.date.isoformat()=="2026-11-02"]
    assert normal(c,days,{}) is None
    config["staff"][0]["roleIds"].append(uid(3))
    c=Configuration.model_validate(config)
    rows=normal(c,days,{})
    assert any(r.staff_id==UUID(uid(4)) and r.role_id==UUID(uid(3)) for r in rows)
    assert not violations(c,days,{},rows)
