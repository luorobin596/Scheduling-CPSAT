from playwright.sync_api import expect


def test_staffing_guide_navigation_and_direct_reload(page, live_url):
    page.set_viewport_size({"width": 1200, "height": 800})
    response = page.goto(live_url)
    assert response.ok

    navigation = page.get_by_role("navigation", name="主要導覽")
    guide_link = navigation.get_by_role("link", name="建議人數")
    guide_link.click()

    expect(page).to_have_url(f"{live_url}/staffing-guide")
    expect(guide_link).to_have_attribute("aria-current", "page")
    expect(page.get_by_role("heading", level=1, name="建議人數")).to_be_visible()

    # Pure read-only page: must contain zero form inputs
    main = page.locator("main")
    assert main.locator("input, select, textarea").count() == 0

    # Key formulas, weekly target rule, guarantee zones, and pediatric reminder must appear
    expect(main).to_contain_text("17N − 1")
    expect(main).to_contain_text("1 次 AC")
    expect(main).to_contain_text("對外保證達標區")
    expect(main).to_contain_text("已知數學／效能限制區")
    expect(main).to_contain_text("3S ≤ 5N")
    expect(main).to_contain_text("未納入兒童班")

    table = page.get_by_role("table")
    expect(table).to_be_visible()
    expect(table.locator("tbody tr")).to_have_count(8)

    # Direct URL navigation & browser reload must return 200 and render the guide
    direct = page.goto(f"{live_url}/staffing-guide")
    assert direct is not None and direct.ok
    expect(page.get_by_role("heading", level=1, name="建議人數")).to_be_visible()
    expect(guide_link).to_have_attribute("aria-current", "page")

    # Switching back to 排班設定 works cleanly
    navigation.get_by_role("link", name="排班設定").click()
    expect(page).to_have_url(f"{live_url}/settings")
    expect(page.get_by_role("heading", level=1, name="排班設定")).to_be_visible()
