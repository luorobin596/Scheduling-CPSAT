from playwright.sync_api import expect


def test_settings_entry(page, live_url):
    response = page.goto(live_url)
    assert response.ok
    expect(page.get_by_role("heading", name="診所排班")).to_be_visible()
    page.get_by_role("link", name="營業設定").click()
    expect(page.get_by_role("heading", name="排班設定")).to_be_visible()
    page.get_by_label("排班月份").fill("2027-01")
    expect(page.get_by_role("heading", name="營業設定")).to_be_visible()
    expect(page.get_by_role("navigation", name="設定段落")).to_be_visible()
    defaults = page.get_by_role("region", name="暫固定運算預設")
    expect(defaults).to_be_visible()
    assert defaults.locator("input, select, textarea").count() == 0
