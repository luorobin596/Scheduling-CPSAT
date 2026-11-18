from playwright.sync_api import expect


def test_settings_entry(page, live_url):
    response = page.goto(live_url)
    assert response.ok
    expect(page.get_by_role("heading", name="診所排班")).to_be_visible()
    page.get_by_role("link", name="營業設定").click()
    expect(page.get_by_role("heading", name="營業設定")).to_be_visible()
