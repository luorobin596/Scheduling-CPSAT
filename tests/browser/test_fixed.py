from copy import deepcopy
from datetime import date as _date
import time
from playwright.sync_api import expect

from tests.browser.conftest import login_fresh_account, seed_split_config, unlock_clinic_settings
from tests.conftest import uid


def test_weekly_fixed_assignment_inline_rows_and_default_substitution(page, live_url, live_db_path, artificial):
    login_fresh_account(page, live_url, live_db_path)
    artificial["period"]["month"] = "2027-04"
    second_ft = deepcopy(artificial["staff"][0])
    second_ft.update(staffId=uid(6), name="人工乙", roleIds=[artificial["roles"][1]["roleId"]])
    artificial["staff"].append(second_ft)
    seed_split_config(page, live_url, artificial)
    page.goto(live_url + "/settings?month=2027-04")
    unlock_clinic_settings(page)
    group = page.get_by_role("group", name="每週固定班")
    expect(group.get_by_role("button", name="加入週模板")).to_have_count(0)

    # Click '+' to add the first inline row; allowSubstitution defaults to checked.
    group.get_by_role("button", name="新增固定班").click()
    row1 = group.locator(".fixed-row").nth(0)
    expect(row1.get_by_label("允許代班")).to_be_checked()
    row1.get_by_label("固定職務").select_option(label="人工職務0")
    row1.get_by_label("固定時段").select_option(label="週一 人工早班")
    row1.get_by_label("固定人員").select_option(label="人工甲")

    # Click '+' again to add a second row for 人工乙 and uncheck allowSubstitution on it.
    group.get_by_role("button", name="新增固定班").click()
    row2 = group.locator(".fixed-row").nth(1)
    expect(row2.get_by_label("允許代班")).to_be_checked()
    row2.get_by_label("固定職務").select_option(label="人工職務1")
    row2.get_by_label("固定時段").select_option(label="週一 人工早班")
    row2.get_by_label("固定人員").select_option(label="人工乙")
    row2.get_by_label("允許代班").uncheck()

    # Clicking '+' and leaving a completely blank row should be ignored on save.
    group.get_by_role("button", name="新增固定班").click()
    expect(group.locator(".fixed-row")).to_have_count(3)

    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()

    expect(group.locator(".fixed-row")).to_have_count(2)
    saved_row1 = group.locator(".fixed-row").nth(0)
    saved_row2 = group.locator(".fixed-row").nth(1)
    expect(saved_row1.get_by_label("固定職務")).to_have_value(artificial["roles"][0]["roleId"])
    expect(saved_row1.get_by_label("固定人員")).to_have_value(artificial["staff"][0]["staffId"])
    expect(saved_row1.get_by_label("允許代班")).to_be_checked()
    expect(saved_row2.get_by_label("固定職務")).to_have_value(artificial["roles"][1]["roleId"])
    expect(saved_row2.get_by_label("固定人員")).to_have_value(second_ft["staffId"])
    expect(saved_row2.get_by_label("允許代班")).not_to_be_checked()

    data = page.request.get(live_url + "/api/clinic-settings").json()["data"]
    assert len(data["clinicSettings"]["fixedAssignments"]) == 2
    assert [f["allowSubstitution"] for f in data["clinicSettings"]["fixedAssignments"]] == [True, False]


def test_fixed_validation_excludes_pt_blocks_business_close_and_supports_removal(page, live_url, live_db_path, artificial):
    login_fresh_account(page, live_url, live_db_path)
    artificial["period"]["month"] = "2027-10"
    pt = deepcopy(artificial["staff"][0])
    pt.update(staffId=uid(5), name="人工兼職人", employmentType="PT")
    artificial["staff"].append(pt)
    seed_split_config(page, live_url, artificial)
    page.goto(live_url + "/settings?month=2027-10")
    unlock_clinic_settings(page)
    group = page.get_by_role("group", name="每週固定班")

    group.get_by_role("button", name="新增固定班").click()
    row1 = group.locator(".fixed-row").nth(0)
    row1.get_by_label("固定職務").select_option(label="人工職務0")
    row1.get_by_label("固定時段").select_option(label="週一 人工早班")

    # Partial row blocks save with a clear error pointing to section-fixed.
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("alert", name="設定錯誤摘要")).to_contain_text("每週固定班")

    options = row1.get_by_label("固定人員").locator("option").all_inner_texts()
    assert "人工甲" in options and "人工兼職人" not in options

    row1.get_by_label("固定人員").select_option(label="人工甲")
    row1.get_by_label("允許代班").uncheck()

    # Duplicate row blocks save.
    group.get_by_role("button", name="新增固定班").click()
    row2 = group.locator(".fixed-row").nth(1)
    row2.get_by_label("固定職務").select_option(label="人工職務0")
    row2.get_by_label("固定時段").select_option(label="週一 人工早班")
    row2.get_by_label("固定人員").select_option(label="人工甲")
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("alert", name="設定錯誤摘要")).to_contain_text("重複")

    # Remove duplicate row and save cleanly.
    row2.get_by_role("button", name="移除固定班").click()
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()
    expect(group.locator(".fixed-row")).to_have_count(1)
    expect(group.locator(".fixed-row").nth(0).get_by_label("允許代班")).not_to_be_checked()

    # Closing Monday is blocked while a Monday fixed template exists.
    unlock_clinic_settings(page)
    business = page.get_by_role("region", name="班別及每週營業")
    monday_closed = business.get_by_label("週一休診", exact=True)
    monday_closed.click()
    expect(monday_closed).not_to_be_checked()
    expect(business.get_by_role("alert")).to_contain_text("每週固定班")

    group.locator(".fixed-row").nth(0).get_by_role("button", name="移除固定班").click()
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()
    expect(group.locator(".fixed-row")).to_have_count(0)


def test_pediatric_inline_fixed_shifts_render_red_and_match_schedule_times(page, live_url, live_db_path):
    """End-to-end regression test: configure 骨科+兒童 and 2 staff fixed shifts via UI -> solve -> red text & exact times."""
    login_fresh_account(page, live_url, live_db_path)
    page.goto(live_url + "/settings?month=2031-03")
    biz = page.locator("#section-business")
    biz.get_by_label("早（A）", exact=True).check()
    biz.get_by_label("晚（C）", exact=True).check()
    for day in ("週一", "週二", "週三", "週四", "週五"):
        biz.get_by_label(f"{day}全天", exact=True).check()
    biz.get_by_label("週日休診", exact=True).check()

    roles = page.locator("#section-roles")
    roles.get_by_role("group", name="啟用職務", exact=True).get_by_role("checkbox", name="骨科", exact=True).check()
    roles.get_by_label("骨科 全選營業時段").check()
    ortho_bulk = roles.get_by_role("group", name="骨科", exact=True).get_by_role("group", name="套用所有已選時段")
    ortho_bulk.get_by_label("需求人數").fill("2")
    ortho_bulk.get_by_label("最低正職人數").fill("1")

    roles.get_by_role("group", name="啟用職務", exact=True).get_by_role("checkbox", name="兒童", exact=True).check()
    roles.get_by_label("兒童 週一 晚", exact=True).check()
    roles.get_by_label("兒童 週三 晚", exact=True).check()
    peds_bulk = roles.get_by_role("group", name="兒童", exact=True).get_by_role("group", name="套用所有已選時段")
    peds_bulk.get_by_label("需求人數").fill("1")
    peds_bulk.get_by_label("最低正職人數").fill("1")

    for sname, is_peds in (("兒甲", True), ("兒乙", True), ("骨丙", False)):
        page.get_by_label("新增員工姓名").fill(sname)
        page.get_by_role("button", name="新增員工", exact=True).click()
        emp = page.get_by_role("group", name=sname, exact=True)
        emp.get_by_label("骨科", exact=True).check()
        if is_peds:
            emp.get_by_label("兒童", exact=True).check()

    fixed = page.get_by_role("group", name="每週固定班")
    for idx, (slot_lbl, person_lbl) in enumerate((("週一 晚", "兒甲"), ("週三 晚", "兒乙"))):
        fixed.get_by_role("button", name="新增固定班").click()
        row = fixed.locator(".fixed-row").nth(idx)
        row.get_by_label("固定職務").select_option(label="兒童")
        row.get_by_label("固定時段").select_option(label=slot_lbl)
        row.get_by_label("固定人員").select_option(label=person_lbl)

    mode = page.locator("#section-mode")
    for day in ("週一", "週二", "週三", "週四", "週五"):
        mode.get_by_label(day, exact=True).check()
    mode.get_by_label("AC 週目標").fill("1")
    mode.get_by_label("其他晚班週目標").fill("1")
    mode.get_by_label("早班週目標").fill("1")

    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()

    saved = page.request.get(live_url + "/api/clinic-settings").json()["data"]
    cfg = saved["clinicSettings"]
    peds_role_id = next(r["roleId"] for r in cfg["roles"] if r["name"] == "兒童")
    assert cfg["presentation"]["roleTextColors"] == {peds_role_id: "#cc0000"}
    assert len(cfg["fixedAssignments"]) == 2
    assert all(f["allowSubstitution"] is True for f in cfg["fixedAssignments"])

    # Create a fast split run and verify ScheduleView renders pediatric shifts in red at exact fixed weekday/shift/staff.
    resp = page.request.post(
        live_url + "/api/runs",
        headers={"Idempotency-Key": "e2e-peds-red", "Origin": live_url},
        data={
            "month": "2031-03",
            "acceptMissingRequests": True,
            "confirmedMissingStaffIds": [s["staffId"] for s in cfg["staff"]],
            "budgetMs": 10000,
        },
    )
    assert resp.status == 202
    run_id = resp.json()["data"]["runId"]
    run_data = None
    for _ in range(100):
        run_data = page.request.get(f"{live_url}/api/runs/{run_id}").json()["data"]
        if run_data["jobState"] in ("COMPLETED", "FAILED", "INTERRUPTED"):
            break
        time.sleep(0.25)
    assert run_data is not None and run_data["hasFinalSolution"] is True

    staff_by_id = {s["staffId"]: s["name"] for s in cfg["staff"]}
    shift_by_id = {s["shiftId"]: s["name"] for s in cfg["shifts"]}
    peds_traced = [t for t in run_data["solution"]["final"]["tracedAssignments"] if t["roleId"] == peds_role_id]
    assert len(peds_traced) > 0
    for item in peds_traced:
        wd = (_date.fromisoformat(item["date"]).weekday() + 1) % 7
        expected_staff = "兒甲" if wd == 1 else "兒乙"
        assert wd in (1, 3)
        assert shift_by_id[item["shiftId"]] == "晚"
        assert staff_by_id[item["staffId"]] == expected_staff
        assert item["source"] == "FIXED"

    page.goto(f"{live_url}/schedules/{run_id}?month=2031-03")
    expect(page.locator(".schedule-legend")).to_contain_text("兒童")
    sample = peds_traced[0]
    cell = page.locator(f"td.schedule-cell[data-date='{sample['date']}'][data-staff-id='{sample['staffId']}']")
    peds_token = cell.locator("span.shift-token", has_text="C")
    expect(peds_token).to_be_visible()
    color = peds_token.evaluate("el => getComputedStyle(el).color")
    assert color == "rgb(204, 0, 0)"
