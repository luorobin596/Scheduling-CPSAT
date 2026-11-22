import re
from playwright.sync_api import expect


def test_staff_identity_qualifications_and_availability(page, live_url, artificial):
    artificial["period"]["month"] = "2027-03"
    assert page.request.put(live_url+"/api/configuration",data={"baseConfigurationId":None,"configuration":artificial},
                            headers={"Idempotency-Key":"setup-staff"}).ok
    page.goto(live_url+"/settings?month=2027-03")
    page.get_by_label("新增員工姓名").fill("人工兼職")
    page.get_by_role("button", name="新增員工", exact=True).click()
    employee = page.get_by_role("group", name="人工兼職", exact=True)
    employee.get_by_label("正兼職別").select_option("PT")
    employee.get_by_label("人工職務0",exact=True).check()
    employee.get_by_label("人工職務1",exact=True).check()
    employee.get_by_label("全選常態時段").check()
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    badge = employee.get_by_text(re.compile(r"^編號 \d+$")).inner_text()
    assert badge != "編號 1"
    page.reload()
    expect(employee.get_by_label("正兼職別")).to_have_value("PT")
    expect(employee.get_by_label("週一 人工早班")).to_be_checked()
    expect(employee.get_by_text(badge, exact=True)).to_be_visible()


def test_staff_keeps_number_and_blocks_referenced_delete_or_pt_change(page, live_url, artificial):
    from tests.conftest import uid

    artificial["period"]["month"] = "2027-09"
    artificial["fixedAssignments"] = [{
        "templateId": uid(30), "weekday": 1, "shiftId": uid(1),
        "roleId": uid(2), "staffId": uid(4), "allowSubstitution": True,
    }]
    assert page.request.put(live_url + "/api/configuration",
                            data={"baseConfigurationId": None, "configuration": artificial},
                            headers={"Idempotency-Key": "setup-staff-ref"}).ok
    page.goto(live_url + "/settings?month=2027-09")
    staff_section = page.get_by_role("region", name="員工與固定班")
    emp = page.get_by_role("group", name="人工甲", exact=True)
    expect(emp.get_by_text("編號 1")).to_be_visible()

    emp.get_by_role("button", name="刪除員工").click()
    expect(staff_section.get_by_role("alert")).to_contain_text("每週固定班")

    emp.get_by_label("正兼職別").select_option("PT")
    expect(staff_section.get_by_role("alert")).to_contain_text("每週固定班")
    expect(emp.get_by_label("正兼職別")).to_have_value("FT")

    emp.get_by_label("姓名", exact=True).fill("人工甲改")
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()
    renamed = page.get_by_role("group", name="人工甲改", exact=True)
    expect(renamed.get_by_text("編號 1")).to_be_visible()
