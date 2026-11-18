from playwright.sync_api import expect


def test_weekly_fixed_assignment(page, live_url, artificial):
    artificial["period"]["month"] = "2027-04"
    assert page.request.put(live_url+"/api/configuration",data={"baseConfigurationId":None,"configuration":artificial},
                            headers={"Idempotency-Key":"setup-fixed"}).ok
    page.goto(live_url+"/settings?month=2027-04")
    group = page.get_by_role("group", name="每週固定班")
    group.get_by_label("固定職務").select_option(label="人工職務0")
    group.get_by_label("固定時段").select_option(label="週一 人工早班")
    group.get_by_label("固定人員").select_option(label="人工甲")
    group.get_by_label("允許代班").check()
    group.get_by_role("button", name="加入週模板").click()
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()
    expect(group.get_by_text("人工職務0 · 週一 人工早班 · 人工甲 · 允許代班")).to_be_visible()
