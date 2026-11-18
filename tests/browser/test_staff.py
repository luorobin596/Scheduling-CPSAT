from playwright.sync_api import expect


def test_staff_identity_qualifications_and_availability(page, live_url, artificial):
    artificial["period"]["month"] = "2027-03"
    assert page.request.put(live_url+"/api/configuration",data={"baseConfigurationId":None,"configuration":artificial},
                            headers={"Idempotency-Key":"setup-staff"}).ok
    page.goto(live_url+"/settings?month=2027-03")
    page.get_by_label("新增員工姓名").fill("人工兼職")
    page.get_by_role("button", name="新增員工", exact=True).click()
    employee = page.get_by_role("group", name="人工兼職", exact=True)
    employee.get_by_label("正兼職別").select_option("PT")
    employee.get_by_label("人工職務0",exact=True).check()
    employee.get_by_label("人工職務1",exact=True).check()
    employee.get_by_label("全選常態時段").check()
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()
    expect(employee.get_by_label("正兼職別")).to_have_value("PT")
    expect(employee.get_by_label("週一 人工早班")).to_be_checked()
    expect(employee.get_by_text("編號 2")).to_be_visible()
