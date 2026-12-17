from playwright.sync_api import expect

from tests.browser.conftest import login_fresh_account, seed_split_config, unlock_clinic_settings


def test_business_hours_and_seven_day_template(page, live_url, live_db_path, artificial):
    login_fresh_account(page, live_url, live_db_path)
    artificial["period"]["month"] = "2026-12"
    seed_split_config(page, live_url, artificial)
    page.goto(live_url + "/settings?month=2026-12")
    unlock_clinic_settings(page)
    expect(page.get_by_role("heading", name="每週營業時段", exact=True)).to_be_visible()
    expect(page.get_by_role("group", name="晚（C）", exact=True).get_by_label("開始時間")).to_have_value("08:00")
    page.get_by_label("午（B）", exact=True).check()
    shift = page.get_by_role("group", name="午（B）", exact=True)
    shift.get_by_label("開始時間").fill("13:00")
    expect(shift.get_by_label("結束時間（自動＋4 小時）")).to_have_value("17:00")
    expect(shift.get_by_label("結束時間（自動＋4 小時）")).to_be_disabled()
    assert shift.get_by_label("計薪時數").count() == 0
    page.get_by_role("region", name="班別及每週營業").get_by_label("週六 午", exact=True).check()
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()
    expect(shift.get_by_label("結束時間（自動＋4 小時）")).to_have_value("17:00")
    expect(page.get_by_role("region", name="班別及每週營業").get_by_label("週六 午", exact=True)).to_be_checked()
    unlock_clinic_settings(page)
    shift.get_by_label("開始時間").fill("21:00")
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("status")).to_contain_text("跨午夜")


def test_seven_day_open_cascade_cleanup_and_delete_guard(page, live_url, live_db_path):
    login_fresh_account(page, live_url, live_db_path)
    page.goto(live_url + "/settings?month=2027-07")
    page.get_by_label("早（A）", exact=True).check()
    shift = page.get_by_role("group", name="早（A）", exact=True)
    expect(shift.get_by_label("結束時間（自動＋4 小時）")).to_have_value("12:00")
    region = page.get_by_role("region", name="班別及每週營業")
    for day in ("週一", "週二", "週三", "週四", "週五", "週六", "週日"):
        region.get_by_label(f"{day} 早", exact=True).check()
    page.get_by_role("group", name="啟用職務").get_by_role("checkbox", name="骨科", exact=True).check()
    page.get_by_label("骨科 全選營業時段").check()
    page.get_by_label("新增員工姓名").fill("人工員")
    page.get_by_role("button", name="新增員工", exact=True).click()
    emp = page.get_by_role("group", name="人工員", exact=True)
    emp.get_by_label("骨科", exact=True).check()
    employee_row = page.get_by_role("row").filter(has=page.get_by_role("rowheader", name="人工員", exact=True))
    expect(employee_row.get_by_role("cell", name="全部營業時段")).to_be_visible()
    expect(employee_row.get_by_role("cell", name="骨", exact=True)).to_be_visible()
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()
    expect(region.get_by_label("週日 早", exact=True)).to_be_checked()

    # Closing Sunday cascades to roles, coverage and staff availability so save still succeeds.
    unlock_clinic_settings(page)
    region.get_by_label("週日休診", exact=True).check()
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()

    # Deleting a referenced shift is blocked with explicit references.
    unlock_clinic_settings(page)
    shift.get_by_role("button", name="刪除班別").click()
    expect(region.get_by_role("alert")).to_contain_text("無法刪除班別")


def test_quick_enable_abc_generates_pattern_mapping_and_allows_tuning(page, live_url, live_db_path):
    login_fresh_account(page, live_url, live_db_path)
    page.goto(live_url + "/settings?month=2027-12")
    settings = page.get_by_role("group", name="診所設定參數", exact=True)
    expect(settings.get_by_role("heading", name="班別", exact=True)).to_be_visible()
    expect(settings.locator(":scope > legend")).to_have_count(0)
    expect(settings.get_by_label("新增班別名稱", exact=True)).to_have_count(0)
    expect(settings.get_by_role("button", name="新增班別", exact=True)).to_have_count(0)
    presets = settings.get_by_role("group", name="啟用班別", exact=True)
    for label in ("早（A）", "午（B）", "晚（C）"):
        presets.get_by_role("checkbox", name=label, exact=True).check()
        expect(settings.get_by_role("group", name=label, exact=True)).to_be_visible()
    expect(settings.get_by_label("班別名稱", exact=True)).to_have_count(0)

    morning = page.get_by_role("group", name="早（A）", exact=True)
    expect(morning.get_by_label("開始時間")).to_have_value("08:00")
    expect(morning.get_by_label("結束時間（自動＋4 小時）")).to_have_value("12:00")
    morning.get_by_label("開始時間").fill("08:30")
    expect(morning.get_by_label("結束時間（自動＋4 小時）")).to_have_value("12:30")

    region = page.get_by_role("region", name="班別及每週營業")
    region.get_by_label("週一 早", exact=True).check()
    region.get_by_label("週一 午", exact=True).check()
    region.get_by_label("週一 晚", exact=True).check()
    page.get_by_role("group", name="啟用職務").get_by_role("checkbox", name="骨科", exact=True).check()
    page.get_by_label("骨科 全選營業時段").check()

    mapping_group = page.get_by_role("group", name="班型分類映射（依班別 ID）")
    expect(mapping_group).to_contain_text("早+晚")
    expect(mapping_group).to_contain_text("午+晚")
    expect(mapping_group).to_contain_text("早+午")

    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()

    expect(presets.get_by_label("早（A）")).to_be_checked()
    expect(presets.get_by_label("午（B）")).to_be_checked()
    expect(presets.get_by_label("晚（C）")).to_be_checked()
    expect(morning.get_by_label("結束時間（自動＋4 小時）")).to_have_value("12:30")

    data = page.request.get(live_url + "/api/clinic-settings").json()["data"]
    assert all(s["paidMinutes"] == 240 for s in data["clinicSettings"]["shifts"])
    shifts = {s["name"]: s["shiftId"] for s in data["clinicSettings"]["shifts"]}
    a, b, c = shifts["早"], shifts["午"], shifts["晚"]
    pm = data["clinicSettings"]["comfortPolicy"]["patternMapping"]
    assert {frozenset(p) for p in pm["late"]} == {frozenset((a, c)), frozenset((b, c)), frozenset((c,))}
    assert {frozenset(p) for p in pm["early"]} == {frozenset((a, b)), frozenset((a,)), frozenset((b,))}
    assert frozenset(pm["combination"]) == frozenset((a, c))
    assert {frozenset(p) for p in pm["other"]} == {frozenset((b, c)), frozenset((a, b))}

    # Fine-tuning pattern mapping persists after reload.
    unlock_clinic_settings(page)
    mapping_group.locator("summary").click()
    mapping_group.get_by_label("早班 午", exact=True).uncheck()
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    data2 = page.request.get(live_url + "/api/clinic-settings").json()["data"]
    assert [b] not in data2["clinicSettings"]["comfortPolicy"]["patternMapping"]["early"]


def test_readded_shift_order_and_all_day(page, live_url, live_db_path):
    login_fresh_account(page, live_url, live_db_path)
    page.goto(live_url + "/settings?month=2028-04")
    region = page.get_by_role("region", name="班別及每週營業")
    for label in ("早（A）", "午（B）", "晚（C）"):
        region.get_by_label(label, exact=True).check()
    region.get_by_role("group", name="早（A）", exact=True).get_by_role("button", name="刪除班別").click()
    region.get_by_label("早（A）", exact=True).check()
    expect(region.get_by_role("columnheader")).to_have_text(["星期", "休診", "全天", "早", "午", "晚"])
    all_day = region.get_by_label("週一全天", exact=True)
    all_day.check()
    for name in ("早", "午", "晚"):
        expect(region.get_by_label("週一 " + name, exact=True)).to_be_checked()
    region.get_by_label("週一 午", exact=True).uncheck()
    expect(all_day).not_to_be_checked()
    region.get_by_label("週一休診", exact=True).check()
    expect(region.get_by_label("週一 早", exact=True)).not_to_be_checked()
    expect(region.get_by_label("週二 早", exact=True)).not_to_be_checked()
    all_day.check()
    expect(region.get_by_label("週一休診", exact=True)).not_to_be_checked()
    page.get_by_role("group", name="啟用職務").get_by_role("checkbox", name="骨科", exact=True).check()
    page.get_by_label("骨科 全選營業時段").check()
    role = page.get_by_role("group", name="骨科", exact=True)
    role.get_by_text("設定個別班次", exact=True).click()
    expect(role.get_by_label("星期與班別").get_by_role("option")).to_have_text(
        ["週一 早 骨科", "週一 午 骨科", "週一 晚 骨科"]
    )
