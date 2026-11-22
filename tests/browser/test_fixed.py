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


def test_fixed_excludes_pt_blocks_business_close_and_supports_removal(page, live_url, artificial):
    from copy import deepcopy
    from tests.conftest import uid

    artificial["period"]["month"] = "2027-10"
    pt = deepcopy(artificial["staff"][0])
    pt.update(staffId=uid(5), name="人工兼職人", employmentType="PT")
    artificial["staff"].append(pt)
    assert page.request.put(live_url + "/api/configuration",
                            data={"baseConfigurationId": None, "configuration": artificial},
                            headers={"Idempotency-Key": "setup-fixed-2"}).ok
    page.goto(live_url + "/settings?month=2027-10")
    group = page.get_by_role("group", name="每週固定班")
    group.get_by_label("固定職務").select_option(label="人工職務0")
    group.get_by_label("固定時段").select_option(label="週一 人工早班")
    options = group.get_by_label("固定人員").locator("option").all_inner_texts()
    assert "人工甲" in options and "人工兼職人" not in options

    group.get_by_label("固定人員").select_option(label="人工甲")
    group.get_by_role("button", name="加入週模板").click()
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()
    expect(group.get_by_text("人工職務0 · 週一 人工早班 · 人工甲 · 不代班")).to_be_visible()

    # Closing Monday is blocked while a Monday fixed template exists.
    business = page.get_by_role("region", name="班別及每週營業")
    monday_closed = business.get_by_label("週一休診", exact=True)
    monday_closed.click()
    expect(monday_closed).not_to_be_checked()
    expect(business.get_by_role("alert")).to_contain_text("每週固定班")

    group.get_by_role("button", name="移除模板").click()
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()
    assert group.locator("li").count() == 0
