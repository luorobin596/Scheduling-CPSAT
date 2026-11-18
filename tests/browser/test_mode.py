from playwright.sync_api import expect


def test_weekly_targets_and_unavailable_mode(page,live_url):
    page.goto(live_url + "/settings?month=2027-06")
    expect(page.get_by_role("option",name="時數達標型（尚未開放）")).to_be_disabled()
    page.get_by_label("AC 週目標").fill("1")
    page.get_by_label("其他晚班週目標").fill("2")
    expect(page.get_by_text("含 AC 的總晚班目標：3")).to_be_visible()
