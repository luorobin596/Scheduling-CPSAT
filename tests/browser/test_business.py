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
    expect(shift.get_by_label("結束時間（自動＋4 小時）")).to_have_value("17:00")
    expect(shift.get_by_label("結束時間（自動＋4 小時）")).to_be_disabled()
    assert shift.get_by_label("計薪時數").count() == 0
    page.get_by_role("region",name="班別及每週營業").get_by_label("週六 人工午班", exact=True).check()
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()
    expect(shift.get_by_label("結束時間（自動＋4 小時）")).to_have_value("17:00")
    expect(page.get_by_role("region",name="班別及每週營業").get_by_label("週六 人工午班", exact=True)).to_be_checked()
    shift.get_by_label("開始時間").fill("21:00")
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_contain_text("跨午夜")


def test_seven_day_open_cascade_cleanup_and_delete_guard(page, live_url):
    page.goto(live_url + "/settings?month=2027-07")
    page.get_by_label("新增班別名稱").fill("人工早班")
    page.get_by_role("button", name="新增班別", exact=True).click()
    shift = page.get_by_role("group", name="人工早班", exact=True)
    shift.get_by_label("開始時間").fill("08:00")
    expect(shift.get_by_label("結束時間（自動＋4 小時）")).to_have_value("12:00")
    region = page.get_by_role("region", name="班別及每週營業")
    for day in ("週一", "週二", "週三", "週四", "週五", "週六", "週日"):
        region.get_by_label(f"{day} 人工早班", exact=True).check()
    page.get_by_label("新增職務名稱").fill("人工科")
    page.get_by_role("button", name="新增職務", exact=True).click()
    page.get_by_label("人工科 全選營業時段").check()
    page.get_by_label("新增員工姓名").fill("人工員")
    page.get_by_role("button", name="新增員工", exact=True).click()
    emp = page.get_by_role("group", name="人工員", exact=True)
    emp.get_by_label("人工科", exact=True).check()
    emp.get_by_label("全選常態時段").check()
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()
    expect(region.get_by_label("週日 人工早班", exact=True)).to_be_checked()

    # Closing Sunday cascades to roles, coverage and staff availability so save still succeeds.
    region.get_by_label("週日休診", exact=True).check()
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")

    # Deleting a referenced shift is blocked with explicit references.
    shift.get_by_role("button", name="刪除班別").click()
    expect(region.get_by_role("alert")).to_contain_text("無法刪除班別")


def test_quick_enable_abc_generates_pattern_mapping_and_allows_tuning(page, live_url):
    page.goto(live_url + "/settings?month=2027-12")
    presets = page.get_by_role("group", name="快速啟用常用班別（A／B／C）")
    presets.get_by_label("早（A）").check()
    presets.get_by_label("午（B）").check()
    presets.get_by_label("晚（C）").check()

    morning = page.get_by_role("group", name="早", exact=True)
    expect(morning.get_by_label("開始時間")).to_have_value("08:00")
    expect(morning.get_by_label("結束時間（自動＋4 小時）")).to_have_value("12:00")
    morning.get_by_label("開始時間").fill("08:30")
    expect(morning.get_by_label("結束時間（自動＋4 小時）")).to_have_value("12:30")
    morning.get_by_label("班別名稱", exact=True).fill("早診")

    region = page.get_by_role("region", name="班別及每週營業")
    region.get_by_label("週一 早診", exact=True).check()
    region.get_by_label("週一 午", exact=True).check()
    region.get_by_label("週一 晚", exact=True).check()
    page.get_by_label("新增職務名稱").fill("人工骨科")
    page.get_by_role("button", name="新增職務", exact=True).click()
    page.get_by_label("人工骨科 全選營業時段").check()

    mapping_group = page.get_by_role("group", name="班型分類映射（依班別 ID）")
    expect(mapping_group).to_contain_text("早診+晚")
    expect(mapping_group).to_contain_text("午+晚")
    expect(mapping_group).to_contain_text("早診+午")

    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    page.reload()

    expect(presets.get_by_label("早（A）")).to_be_checked()
    expect(presets.get_by_label("午（B）")).to_be_checked()
    expect(presets.get_by_label("晚（C）")).to_be_checked()
    expect(page.get_by_role("group", name="早診", exact=True).get_by_label("結束時間（自動＋4 小時）")).to_have_value("12:30")

    data = page.request.get(live_url + "/api/configuration?month=2027-12").json()["data"]
    assert all(s["paidMinutes"] == 240 for s in data["configuration"]["shifts"])
    shifts = {s["name"]: s["shiftId"] for s in data["configuration"]["shifts"]}
    a, b, c = shifts["早診"], shifts["午"], shifts["晚"]
    pm = data["configuration"]["comfortPolicy"]["patternMapping"]
    assert {frozenset(p) for p in pm["late"]} == {frozenset((a, c)), frozenset((b, c)), frozenset((c,))}
    assert {frozenset(p) for p in pm["early"]} == {frozenset((a, b)), frozenset((a,)), frozenset((b,))}
    assert frozenset(pm["combination"]) == frozenset((a, c))
    assert {frozenset(p) for p in pm["other"]} == {frozenset((b, c)), frozenset((a, b))}

    # Fine-tuning pattern mapping persists after reload.
    mapping_group.locator("summary").click()
    mapping_group.get_by_label("早班 午", exact=True).uncheck()
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    data2 = page.request.get(live_url + "/api/configuration?month=2027-12").json()["data"]
    assert [b] not in data2["configuration"]["comfortPolicy"]["patternMapping"]["early"]


def test_readded_shift_order_and_all_day(page, live_url):
    page.goto(live_url + "/settings?month=2028-04")
    region = page.get_by_role("region", name="班別及每週營業")
    for label in ("早（A）", "午（B）", "晚（C）"):
        region.get_by_label(label, exact=True).check()
    region.get_by_role("group", name="早", exact=True).get_by_role("button", name="刪除班別").click()
    region.get_by_label("早（A）", exact=True).check()
    expect(region.get_by_role("columnheader")).to_have_text(["星期", "休診", "全天", "早", "午", "晚"])
    all_day = region.get_by_label("週一全天", exact=True)
    all_day.check()
    for name in ("早", "午", "晚"):
        expect(region.get_by_label("週一 " + name, exact=True)).to_be_checked()
    region.get_by_label("週一 午", exact=True).uncheck()
    expect(all_day).not_to_be_checked()
    region.get_by_label("週一休診", exact=True).check()
    expect(region.get_by_label("週一 早", exact=True)).not_to_be_checked()
    expect(region.get_by_label("週二 早", exact=True)).not_to_be_checked()
    all_day.check()
    expect(region.get_by_label("週一休診", exact=True)).not_to_be_checked()
    page.get_by_label("新增職務名稱").fill("人工科")
    page.get_by_role("button", name="新增職務", exact=True).click()
    page.get_by_label("人工科 全選營業時段").check()
    expect(page.locator(".coverage-matrix thead th")).to_have_text(["星期", "早", "午", "晚"])
