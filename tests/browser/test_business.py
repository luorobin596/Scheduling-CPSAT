from playwright.sync_api import expect


def test_business_hours_and_seven_day_template(page, live_url, artificial):
    artificial["period"]["month"] = "2026-12"
    page.request.put(live_url + "/api/configuration", data={"baseConfigurationId": None, "configuration": artificial},
                     headers={"Idempotency-Key": "setup-business"})
    page.goto(live_url + "/settings?month=2026-12")
    page.get_by_label("新增班別名稱").fill("人工午班")
    page.get_by_role("button", name="新增班別", exact=True).click()
    shift = page.get_by_role("group", name="人工午班", exact=True)
    shift.get_by_label("開始時間").fill("13:00")
    shift.get_by_label("結束時間").fill("17:00")
    expect(shift.get_by_label("計薪時數")).to_have_value("4")
    shift.get_by_label("計薪時數").fill("3")
    page.get_by_role("region",name="班別及每週營業").get_by_label("週六 人工午班", exact=True).check()
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()
    expect(shift.get_by_label("計薪時數")).to_have_value("3")
    expect(page.get_by_role("region",name="班別及每週營業").get_by_label("週六 人工午班", exact=True)).to_be_checked()
    shift.get_by_label("開始時間").fill("21:00")
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_contain_text("跨午夜")
