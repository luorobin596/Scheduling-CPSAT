from playwright.sync_api import expect


def test_save_all_restores_bound_roles(page, live_url, artificial):
    response = page.request.put(live_url + "/api/configuration",
                                data={"baseConfigurationId": None, "configuration": artificial},
                                headers={"Idempotency-Key": "setup"})
    assert response.ok
    page.goto(live_url)
    page.get_by_role("link", name="營業設定").click()
    page.get_by_label("排班月份").fill("2026-11")
    page.get_by_label("週六同分配對職務").select_option(label="人工職務1")
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()
    expect(page.get_by_label("週六同分配對職務")).to_have_value(artificial["roles"][1]["roleId"])
    data = page.request.get(live_url + "/api/configuration?month=2026-11").json()["data"]
    assert data["effectivePolicy"]["specialDayPolicy"]["roleId"] == artificial["roles"][1]["roleId"]
    assert data["configuration"]["coverage"] == artificial["coverage"]
