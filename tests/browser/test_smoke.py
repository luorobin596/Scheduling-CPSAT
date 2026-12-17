from playwright.sync_api import expect


def test_settings_entry(page, live_url):
    page.set_viewport_size({"width": 940, "height": 624})
    response = page.goto(live_url)
    assert response.ok
    expect(page.get_by_role("heading", name="排班設定")).to_be_visible()
    navigation = page.get_by_role("navigation", name="主要導覽")
    expect(navigation.get_by_role("link")).to_have_text(["排班設定", "月班表與版本", "建議人數"])
    settings = navigation.get_by_role("link", name="排班設定")
    schedules = navigation.get_by_role("link", name="月班表與版本")
    expect(settings).to_have_attribute("aria-current", "page")

    schedules.click()
    expect(page.get_by_role("heading", name="歷次月班表")).to_be_visible()
    expect(schedules).to_have_attribute("aria-current", "page")
    settings.click()
    expect(page).to_have_url(f"{live_url}/settings")
    page_heading = page.get_by_role("heading", name="排班設定", exact=True)
    expect(page_heading).to_be_visible()
    title_left = page_heading.bounding_box()["x"]

    page.get_by_label("排班月份").fill("2028-06")
    business_heading = page.get_by_role("heading", name="營業設定")
    expect(business_heading).to_be_visible()
    section_navigation = page.get_by_role("navigation", name="設定段落")
    expect(section_navigation).to_be_visible()
    defaults = page.get_by_role("region", name="暫固定運算預設")
    expect(defaults).to_be_visible()
    assert defaults.locator("input, select, textarea").count() == 0

    sidebar = section_navigation.bounding_box()
    first_link = section_navigation.get_by_role("link", name="營業設定").bounding_box()
    second_link = section_navigation.get_by_role("link", name="職務與需求").bounding_box()
    settings_frame = page.get_by_role("group", name="診所設定參數", exact=True).bounding_box()
    assert page_heading.bounding_box()["x"] == sidebar["x"] == title_left
    assert sidebar["y"] == settings_frame["y"] == first_link["y"]
    assert sidebar["x"] + sidebar["width"] < business_heading.bounding_box()["x"]
    assert first_link["x"] == second_link["x"] and first_link["y"] < second_link["y"]

    page.mouse.wheel(0, 700)
    expect(business_heading).not_to_be_in_viewport()
    pinned_sidebar = section_navigation.bounding_box()
    assert pinned_sidebar["x"] == sidebar["x"]
    assert 0 <= pinned_sidebar["y"] < sidebar["y"]

    section_navigation.get_by_role("link", name="排班模式").click()
    expect(page).to_have_url(f"{live_url}/settings?month=2028-06#section-mode")
    expect(page.locator("#section-mode")).to_be_in_viewport()
    assert section_navigation.bounding_box() == pinned_sidebar

    page.set_viewport_size({"width": 390, "height": 700})
    page.goto(f"{live_url}/settings?month=2028-06")
    expect(section_navigation).to_be_visible()
    first_link = section_navigation.get_by_role("link", name="營業設定").bounding_box()
    second_link = section_navigation.get_by_role("link", name="職務與需求").bounding_box()
    assert first_link["y"] == second_link["y"] and first_link["x"] < second_link["x"]

    section_navigation.get_by_role("link", name="排班模式").click()
    expect(page.locator("#section-mode")).to_be_in_viewport()
    assert section_navigation.bounding_box()["y"] == 0
