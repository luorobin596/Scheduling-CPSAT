from playwright.sync_api import expect


def test_save_all_restores_bound_roles(page, live_url, artificial):
    response = page.request.put(live_url + "/api/configuration",
                                data={"baseConfigurationId": None, "configuration": artificial},
                                headers={"Idempotency-Key": "setup"})
    assert response.ok
    page.goto(live_url + "/settings")
    page.get_by_label("排班月份").fill("2026-11")
    advanced = page.get_by_text("進階設定", exact=True)
    pairing = page.get_by_label("週六同分配對職務")
    scope = page.get_by_label("回補範圍")
    expect(advanced).to_be_visible()
    assert advanced.evaluate("summary => summary.parentElement === summary.parentElement.parentElement.lastElementChild")
    expect(pairing).to_be_hidden()
    expect(scope).to_be_hidden()
    advanced.click()
    expect(scope).to_have_value("custom")
    scope.select_option("all")
    pairing.select_option(label="人工職務1")
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()
    expect(advanced).to_be_visible()
    expect(pairing).to_be_hidden()
    advanced.click()
    expect(pairing).to_have_value(artificial["roles"][1]["roleId"])
    expect(scope).to_have_value("all")
    data = page.request.get(live_url + "/api/configuration?month=2026-11").json()["data"]
    assert data["effectivePolicy"]["specialDayPolicy"]["roleId"] == artificial["roles"][1]["roleId"]
    assert data["effectivePolicy"]["extraPolicy"]["roleIds"] == [role["roleId"] for role in artificial["roles"]]
    assert data["configuration"]["roleBindings"]["extraRoleIds"] is None
    assert data["configuration"]["coverage"] == {**artificial["coverage"], "dailyDistinctMinimums": None}


def test_dirty_month_switch_confirm_and_409_conflict_preserves_draft(page, live_url, artificial):
    artificial["period"]["month"] = "2027-11"
    created = page.request.put(live_url + "/api/configuration",
                               data={"baseConfigurationId": None, "configuration": artificial},
                               headers={"Idempotency-Key": "setup-conflict-ui"})
    assert created.ok
    saved_data = created.json()["data"]

    page.goto(live_url + "/settings?month=2027-11")
    page.get_by_text("進階設定", exact=True).click()
    page.get_by_label("週六同分配對職務").select_option(label="人工職務1")
    page.once("dialog", lambda dialog: dialog.dismiss())
    page.get_by_label("排班月份").fill("2027-12")
    expect(page.get_by_label("排班月份")).to_have_value("2027-11")
    expect(page.get_by_label("週六同分配對職務")).to_have_value(artificial["roles"][1]["roleId"])

    # Another writer updates the same month before this page saves -> 409 conflict keeps user draft.
    concurrent = saved_data["configuration"]
    concurrent["staff"][0]["name"] = "外部更新"
    updated = page.request.put(live_url + "/api/configuration",
                               data={"baseConfigurationId": saved_data["configurationId"], "configuration": concurrent},
                               headers={"Idempotency-Key": "concurrent-update"})
    assert updated.ok

    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("alert", name="設定錯誤摘要")).to_contain_text("衝突")
    expect(page.get_by_label("週六同分配對職務")).to_have_value(artificial["roles"][1]["roleId"])
