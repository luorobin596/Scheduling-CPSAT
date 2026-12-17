from playwright.sync_api import expect

from tests.browser.conftest import login_fresh_account, seed_split_config, unlock_clinic_settings


def test_new_month_shared_roles_save(page, live_url, live_db_path):
    login_fresh_account(page, live_url, live_db_path)
    page.goto(live_url + "/settings?month=2027-01")
    page.get_by_label("早（A）", exact=True).check()
    page.get_by_label("週一 早", exact=True).check()
    presets = page.get_by_role("group", name="啟用職務", exact=True)
    expect(presets.get_by_role("checkbox")).to_have_count(2)
    for name in ("骨科", "兒童"):
        presets.get_by_role("checkbox", name=name, exact=True).check()
        page.get_by_label(f"{name} 全選營業時段").check()
    page.get_by_label("需求計數方式").select_option("SHARED")
    shared = page.get_by_role("group", name="同時段共用需求", exact=True)
    shared.get_by_role("group", name="套用所有已選時段").get_by_label("需求人數").fill("3")
    for name, maximum in (("骨科", "3"), ("兒童", "1")):
        bulk = page.get_by_role("group", name=name, exact=True).get_by_role("group", name="套用所有已選時段")
        bulk.get_by_label("人數上限").fill(maximum)
        if name == "兒童":
            bulk.get_by_label("最低人數").fill("1")
    page.get_by_text("進階設定", exact=True).click()
    scope = page.get_by_label("回補範圍")
    expect(scope).to_have_value("all")
    page.get_by_label("週六同分配對職務").select_option(label="骨科")
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()
    shared.get_by_role("group", name="每班人力需求").get_by_text("設定個別班次", exact=True).click()
    expect(shared.get_by_role("group", name="週一 早 共用需求").get_by_label("需求人數")).to_have_value("3")
    children = page.get_by_role("group", name="兒童", exact=True)
    children.get_by_text("設定個別班次", exact=True).click()
    expect(children.get_by_role("group", name="週一 早 兒童").get_by_label("最低人數")).to_have_value("1")

    unlock_clinic_settings(page)
    page.get_by_text("進階設定", exact=True).click()
    scope.select_option("custom")
    allowed_roles = page.get_by_role("group", name="允許回補的職務")
    allowed_roles.get_by_role("checkbox", name="兒童", exact=True).uncheck()
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()
    page.get_by_text("進階設定", exact=True).click()
    expect(scope).to_have_value("custom")
    expect(allowed_roles.get_by_role("checkbox", name="骨科", exact=True)).to_be_checked()
    expect(allowed_roles.get_by_role("checkbox", name="兒童", exact=True)).not_to_be_checked()


def test_independent_need_per_role(page, live_url, live_db_path, artificial):
    login_fresh_account(page, live_url, live_db_path)
    artificial["period"]["month"] = "2027-02"
    roles = artificial["roles"]
    roles[0]["name"] = "小兒"
    artificial["coverage"] = {
        "countingMode": "INDEPENDENT",
        "dailyDistinctMinimums": [],
        "slots": [
            {
                "weekday": 1,
                "shiftId": artificial["shifts"][0]["shiftId"],
                "roleId": role["roleId"],
                "targetCount": i,
                "minimumFullTime": 1,
                "maximumCount": i,
            }
            for i, role in enumerate(roles, 1)
        ],
    }
    seed_split_config(page, live_url, artificial)
    page.goto(live_url + "/settings?month=2027-02")
    unlock_clinic_settings(page)
    presets = page.get_by_role("group", name="啟用職務", exact=True)
    children_preset = presets.get_by_role("checkbox", name="兒童", exact=True)
    expect(children_preset).to_be_checked()
    children_preset.click()
    expect(children_preset).to_be_checked()
    expect(page.get_by_role("region", name="職務與需求").get_by_role("alert")).to_contain_text("無法刪除職務「小兒」")
    legacy = page.get_by_role("group", name="人工職務1", exact=True)
    legacy.get_by_text("設定個別班次", exact=True).click()
    second = legacy.get_by_role("group", name="週一 人工早班 人工職務1", exact=True)
    second.get_by_label("人數上限").fill("3")
    second.get_by_label("需求人數").fill("3")
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()
    legacy.get_by_text("設定個別班次", exact=True).click()
    expect(second.get_by_label("需求人數")).to_have_value("3")
    children = page.get_by_role("group", name="小兒", exact=True)
    expect(children.get_by_role("group", name="套用所有已選時段").get_by_label("需求人數")).to_have_value("1")


def test_single_role_bulk_coverage_and_per_shift_overrides(page, live_url, live_db_path):
    login_fresh_account(page, live_url, live_db_path)
    page.goto(live_url + "/settings?month=2027-08")
    page.get_by_label("早（A）", exact=True).check()
    for day in ("週一", "週二", "週三"):
        page.get_by_label(f"{day} 早", exact=True).check()
    page.get_by_role("group", name="啟用職務").get_by_role("checkbox", name="骨科", exact=True).check()
    for day in ("週一", "週二"):
        page.get_by_label(f"骨科 {day} 早", exact=True).check()
    role = page.get_by_role("group", name="骨科", exact=True)
    staffing = role.get_by_role("group", name="每班人力需求")
    bulk = staffing.get_by_role("group", name="套用所有已選時段")
    details = staffing.get_by_text("設定個別班次", exact=True)
    bulk.get_by_label("需求人數").fill("3")
    bulk.get_by_label("最低正職人數").fill("1")
    expect(page.get_by_label("需求計數方式")).to_have_count(0)
    expect(page.get_by_role("heading", name="人力需求表格", exact=False)).to_have_count(0)
    expect(staffing.get_by_label("星期與班別")).not_to_be_visible()
    details.click()
    picker = staffing.get_by_label("星期與班別")
    expect(picker.get_by_role("option")).to_have_text(["週一 早 骨科", "週二 早 骨科"])
    picker.select_option(label="週二 早 骨科")
    tuesday = role.get_by_role("group", name="週二 早 骨科", exact=True)
    expect(tuesday.get_by_label("需求人數")).to_have_value("3")
    expect(tuesday.get_by_label("最低正職人數")).to_have_value("1")
    picker.select_option(label="週一 早 骨科")

    group = role.get_by_role("group", name="週一 早 骨科", exact=True)
    group.get_by_label("最低正職人數").fill("3")
    group.get_by_label("需求人數").fill("1")
    group.get_by_label("人數上限").fill("2")
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("alert", name="設定錯誤摘要")).to_contain_text("最低正職")

    group.get_by_label("最低正職人數").fill("1")
    group.get_by_label("需求人數").fill("2")
    group.get_by_label("人數上限").fill("2")
    expect(page.get_by_role("group", name="每日最低不同人數", exact=True)).to_have_count(0)
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()
    expect(bulk.get_by_label("需求人數")).to_have_attribute("placeholder", "各班不同")
    details.click()
    expect(group.get_by_label("需求人數")).to_have_value("2")
    data = page.request.get(live_url + "/api/clinic-settings").json()["data"]
    assert data["clinicSettings"]["coverage"]["dailyDistinctMinimums"] is None
    slots = data["clinicSettings"]["coverage"]["slots"]
    assert {slot["weekday"]: (slot["targetCount"], slot["minimumFullTime"], slot["maximumCount"]) for slot in slots} == {
        1: (2, 1, 2),
        2: (3, 1, 3),
    }


def test_pediatric_preset_defaults_to_red_text_and_supports_role_color_editing(page, live_url, live_db_path, artificial):
    # 1. Enabling 兒童 preset on a fresh account automatically writes #cc0000 to presentation.roleTextColors.
    login_fresh_account(page, live_url, live_db_path)
    page.goto(live_url + "/settings?month=2031-01")
    page.get_by_label("早（A）", exact=True).check()
    page.get_by_label("週一 早", exact=True).check()
    presets = page.get_by_role("group", name="啟用職務", exact=True)
    presets.get_by_role("checkbox", name="骨科", exact=True).check()
    presets.get_by_role("checkbox", name="兒童", exact=True).check()

    ortho = page.get_by_role("group", name="骨科", exact=True)
    peds = page.get_by_role("group", name="兒童", exact=True)
    expect(ortho.get_by_label("班別字色")).to_have_value("")
    expect(peds.get_by_label("班別字色")).to_have_value("#cc0000")

    page.get_by_label("骨科 全選營業時段").check()
    page.get_by_label("兒童 全選營業時段").check()
    ortho.get_by_role("group", name="套用所有已選時段").get_by_label("需求人數").fill("2")
    ortho.get_by_role("group", name="套用所有已選時段").get_by_label("最低正職人數").fill("1")
    peds.get_by_role("group", name="套用所有已選時段").get_by_label("需求人數").fill("1")
    peds.get_by_role("group", name="套用所有已選時段").get_by_label("最低正職人數").fill("1")
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()

    saved = page.request.get(live_url + "/api/clinic-settings").json()["data"]["clinicSettings"]
    role_ids = {r["name"]: r["roleId"] for r in saved["roles"]}
    assert saved["presentation"]["roleTextColors"] == {role_ids["兒童"]: "#cc0000"}

    # 2. Legacy saved 小兒 without color can be updated to red via 班別字色 selector and persisted.
    login_fresh_account(page, live_url, live_db_path)
    artificial["period"]["month"] = "2031-02"
    artificial["roles"][0]["name"] = "小兒"
    artificial["presentation"]["roleTextColors"] = {}
    seed_split_config(page, live_url, artificial)
    page.goto(live_url + "/settings?month=2031-02")
    unlock_clinic_settings(page)
    legacy_peds = page.get_by_role("group", name="小兒", exact=True)
    expect(legacy_peds.get_by_label("班別字色")).to_have_value("")
    legacy_peds.get_by_label("班別字色").select_option("#cc0000")
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()
    expect(legacy_peds.get_by_label("班別字色")).to_have_value("#cc0000")
    saved_legacy = page.request.get(live_url + "/api/clinic-settings").json()["data"]["clinicSettings"]
    assert saved_legacy["presentation"]["roleTextColors"] == {artificial["roles"][0]["roleId"]: "#cc0000"}
