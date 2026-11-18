from playwright.sync_api import expect


def test_new_month_shared_roles_save(page, live_url):
    page.goto(live_url + "/settings?month=2027-01")
    page.get_by_label("新增班別名稱").fill("人工早班")
    page.get_by_role("button", name="新增班別", exact=True).click()
    page.get_by_label("開始時間").fill("08:00")
    page.get_by_label("結束時間").fill("12:00")
    page.get_by_label("週一 人工早班", exact=True).check()
    for role in ("人工甲科","人工乙科"):
        page.get_by_label("新增職務名稱").fill(role)
        page.get_by_role("button", name="新增職務", exact=True).click()
        page.get_by_label(role+" 全選營業時段").check()
    page.get_by_label("需求計數方式").select_option("SHARED")
    group = page.get_by_role("group", name="週一 人工早班 共用需求", exact=True)
    group.get_by_label("人數上限", exact=True).fill("3")
    group.get_by_label("需求人數", exact=True).fill("3")
    group.get_by_label("人工乙科 最低人數").fill("1")
    group.get_by_label("人工乙科 上限").fill("1")
    group.get_by_label("人工甲科 上限").fill("3")
    page.get_by_label("週六同分配對職務").select_option(label="人工甲科")
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()
    expect(group.get_by_label("需求人數",exact=True)).to_have_value("3")
    expect(group.get_by_label("人工乙科 最低人數")).to_have_value("1")


def test_independent_need_per_role(page, live_url, artificial):
    artificial["period"]["month"] = "2027-02"
    roles = artificial["roles"]
    artificial["coverage"] = {"countingMode":"INDEPENDENT", "dailyDistinctMinimums":[],
        "slots":[{"weekday":1, "shiftId":artificial["shifts"][0]["shiftId"], "roleId":role["roleId"],
                  "targetCount":i, "minimumFullTime":1,"maximumCount":i} for i,role in enumerate(roles,1)]}
    assert page.request.put(live_url+"/api/configuration",data={"baseConfigurationId":None,"configuration":artificial},
                            headers={"Idempotency-Key":"setup-independent"}).ok
    page.goto(live_url+"/settings?month=2027-02")
    second = page.get_by_role("group", name="週一 人工早班 人工職務1", exact=True)
    second.get_by_label("人數上限").fill("3")
    second.get_by_label("需求人數").fill("3")
    page.get_by_role("button",name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()
    expect(second.get_by_label("需求人數")).to_have_value("3")
    expect(page.get_by_role("group",name="週一 人工早班 人工職務0",exact=True).get_by_label("需求人數")).to_have_value("1")
