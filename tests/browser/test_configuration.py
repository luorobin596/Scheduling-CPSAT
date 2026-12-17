from playwright.sync_api import expect

from tests.browser.conftest import login_fresh_account, seed_split_config, unlock_clinic_settings


def test_save_all_restores_bound_roles(page, live_url, live_db_path, artificial):
    login_fresh_account(page, live_url, live_db_path)
    seed_split_config(page, live_url, artificial)
    page.goto(live_url + "/settings?month=2026-11")
    advanced = page.get_by_text("進階設定", exact=True)
    pairing = page.get_by_label("週六同分配對職務")
    scope = page.get_by_label("回補範圍")
    expect(advanced).to_be_visible()
    assert advanced.evaluate("summary => summary.parentElement === summary.parentElement.parentElement.lastElementChild")
    expect(pairing).to_be_hidden()
    expect(scope).to_be_hidden()
    unlock_clinic_settings(page)
    advanced.click()
    expect(scope).to_have_value("custom")
    scope.select_option("all")
    pairing.select_option(label="人工職務1")
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.reload()
    expect(advanced).to_be_visible()
    expect(pairing).to_be_hidden()
    advanced.click()
    expect(pairing).to_have_value(artificial["roles"][1]["roleId"])
    expect(scope).to_have_value("all")
    data = page.request.get(live_url + "/api/clinic-settings").json()["data"]
    assert data["effectivePolicy"]["specialDayPolicy"]["roleId"] == artificial["roles"][1]["roleId"]
    assert data["effectivePolicy"]["extraPolicy"]["roleIds"] == [role["roleId"] for role in artificial["roles"]]
    assert data["clinicSettings"]["roleBindings"]["extraRoleIds"] is None
    assert data["clinicSettings"]["coverage"] == {**artificial["coverage"], "dailyDistinctMinimums": None}


def test_dirty_month_switch_confirm_and_direct_overwrite_semantics(page, live_url, live_db_path, artificial):
    login_fresh_account(page, live_url, live_db_path)
    artificial["period"]["month"] = "2027-11"
    seed_split_config(page, live_url, artificial)

    page.goto(live_url + "/settings?month=2027-11")
    # Modify monthly leave without saving -> switching month asks for confirmation
    page.get_by_label("特殊休診日期").fill("2027-11-02")
    page.get_by_role("button", name="加入休診日").click()
    page.once("dialog", lambda dialog: dialog.dismiss())
    page.get_by_label("排班月份").fill("2027-12")
    expect(page.get_by_label("排班月份")).to_have_value("2027-11")
    expect(page.locator("#section-requests")).to_contain_text("2027-11-02（額外給假）")

    # Direct overwrite semantics: editing clinic settings and clicking 完成編輯 overwrites cleanly
    unlock_clinic_settings(page)
    page.get_by_text("進階設定", exact=True).click()
    page.get_by_label("週六同分配對職務").select_option(label="人工職務1")
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    data = page.request.get(live_url + "/api/clinic-settings").json()["data"]
    assert data["clinicSettings"]["roleBindings"]["specialPairRoleId"] == artificial["roles"][1]["roleId"]
