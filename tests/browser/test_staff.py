import re
from playwright.sync_api import expect

from tests.browser.conftest import login_fresh_account, seed_split_config, unlock_clinic_settings
from tests.conftest import uid


def test_staff_identity_qualifications_and_availability(page, live_url, live_db_path, artificial):
    login_fresh_account(page, live_url, live_db_path)
    artificial["period"]["month"] = "2027-03"
    artificial["staff"].append(
        {
            **artificial["staff"][0],
            "staffId": uid(80),
            "name": "既有兼職",
            "employmentType": "PT",
        }
    )
    seed_split_config(page, live_url, artificial)
    page.goto(live_url + "/settings?month=2027-03")
    unlock_clinic_settings(page)
    staff = page.get_by_role("table", name="員工清單", exact=True)
    expect(staff.get_by_role("columnheader")).to_have_text(["編號", "姓名", "正職別", "職務", "常態可排時段", "操作"])
    existing = staff.get_by_role("row").filter(has=page.get_by_role("rowheader", name="既有兼職", exact=True))
    expect(existing.get_by_role("cell", name="兼職（既有）", exact=True)).to_be_visible()
    expect(page.get_by_role("group", name="既有兼職", exact=True)).to_have_count(0)

    page.get_by_label("新增員工姓名").fill("人工全職")
    page.get_by_role("button", name="新增員工", exact=True).click()
    employee = page.get_by_role("group", name="人工全職", exact=True)
    row = staff.get_by_role("row").filter(has=page.get_by_role("rowheader", name="人工全職", exact=True))
    edit = row.get_by_role("button", name="編輯員工 人工全職", exact=True)
    expect(edit).to_have_attribute("aria-expanded", "true")
    expect(row.get_by_role("cell", name="全部營業時段", exact=True)).to_be_visible()
    employment = employee.get_by_label("正職別")
    expect(employment).to_have_value("FT")
    expect(employment.get_by_role("option", name="3/4 職（未開放）")).to_be_disabled()
    expect(employment.get_by_role("option", name="1/2 職（未開放）")).to_be_disabled()
    expect(employment.get_by_role("option", name="兼職", exact=False)).to_have_count(0)
    employee.get_by_label("人工職務0", exact=True).check()
    employee.get_by_label("人工職務1", exact=True).check()
    employee.get_by_text("調整常態可排時段", exact=True).click()
    expect(employee.get_by_label("全選常態時段")).to_be_checked()
    expect(employee.get_by_label("週一 人工早班")).to_be_checked()
    edit.click()
    expect(employee).to_have_count(0)
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    number = row.get_by_role("cell").first
    expect(number).to_have_text(re.compile(r"^\d+$"))
    saved_number = number.inner_text()
    assert saved_number != "1"
    page.reload()
    expect(number).to_have_text(saved_number)
    expect(edit).to_have_attribute("aria-expanded", "false")
    expect(row.get_by_role("cell", name="全部營業時段", exact=True)).to_be_visible()
    unlock_clinic_settings(page)
    existing.get_by_role("button", name="編輯員工 既有兼職", exact=True).click()
    legacy = page.get_by_role("group", name="既有兼職", exact=True)
    expect(legacy.get_by_label("正職別")).to_have_value("PT")
    expect(legacy.get_by_label("正職別").get_by_role("option", name="兼職（既有）")).to_be_disabled()


def test_staff_keeps_number_and_protects_fixed_assignments(page, live_url, live_db_path, artificial):
    login_fresh_account(page, live_url, live_db_path)
    artificial["period"]["month"] = "2027-09"
    artificial["fixedAssignments"] = [
        {
            "templateId": uid(30),
            "weekday": 1,
            "shiftId": uid(1),
            "roleId": uid(2),
            "staffId": uid(4),
            "allowSubstitution": True,
        }
    ]
    seed_split_config(page, live_url, artificial)
    page.goto(live_url + "/settings?month=2027-09")
    unlock_clinic_settings(page)
    staff_section = page.get_by_role("region", name="員工與固定班")
    row = staff_section.get_by_role("row").filter(has=page.get_by_role("rowheader", name="人工甲", exact=True))
    emp = page.get_by_role("group", name="人工甲", exact=True)
    expect(row.get_by_role("cell").first).to_have_text("1")

    row.get_by_role("button", name="刪除員工 人工甲", exact=True).click()
    expect(staff_section.get_by_role("alert")).to_contain_text("每週固定班")

    row.get_by_role("button", name="編輯員工 人工甲", exact=True).click()
    emp.get_by_label("人工職務0", exact=True).click()
    expect(staff_section.get_by_role("alert")).to_contain_text("每週固定班")
    expect(emp.get_by_label("人工職務0", exact=True)).to_be_checked()
    emp.get_by_text("調整常態可排時段", exact=True).click()
    emp.get_by_label("週一 人工早班").click()
    expect(staff_section.get_by_role("alert")).to_contain_text("每週固定班")
    expect(emp.get_by_label("週一 人工早班")).to_be_checked()

    emp.get_by_label("姓名", exact=True).fill("人工甲改")
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()
    renamed = staff_section.get_by_role("row").filter(has=page.get_by_role("rowheader", name="人工甲改", exact=True))
    expect(renamed.get_by_role("cell").first).to_have_text("1")
