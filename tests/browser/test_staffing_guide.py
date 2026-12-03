from copy import deepcopy
from playwright.sync_api import expect

from tests.conftest import uid


def test_staffing_guide_navigation_reload_and_live_estimate(page, live_url, artificial):
    # 1. Navigate from settings header link to /staffing-guide and verify table + direct reload.
    page.goto(live_url + "/settings?month=2026-12")
    page.get_by_role("navigation", name="主要導覽").get_by_role("link", name="人數建議").click()
    expect(page).to_have_url(live_url + "/staffing-guide")
    expect(page.get_by_role("heading", name="建議正職人數對照表")).to_be_visible()
    expect(page.get_by_role("cell", name="4～5 位")).to_be_visible()
    expect(page.get_by_role("cell", name="9～10 位")).to_be_visible()

    # Direct reload on /staffing-guide works via FastAPI SPA route.
    page.reload()
    expect(page.get_by_role("heading", name="標準診所對照表（N = 2～6）")).to_be_visible()

    # 2. Save an overstaffed configuration (1 shift maxCount=3, 4 FT staff -> exceeds hard cap 3)
    #    and verify live estimate shows explicit OVER_LIMIT alert.
    cfg = deepcopy(artificial)
    cfg["period"]["month"] = "2029-05"
    weekly = cfg["calendar"]["weeklyOpen"]
    r1 = cfg["roles"][0]["roleId"]
    cfg["staff"] = [
        {
            "staffId": uid(700 + i),
            "employeeNumber": None,
            "employmentType": "FT",
            "name": f"測試正職{i + 1}",
            "roleIds": [r1],
            "availableWeekly": deepcopy(weekly),
        }
        for i in range(4)
    ]
    res = page.request.put(
        live_url + "/api/configuration",
        data={"baseConfigurationId": None, "configuration": cfg},
        headers={"Idempotency-Key": "setup-staffing-guide-overlimit"},
    )
    assert res.ok, res.text()

    page.goto(live_url + "/staffing-guide?month=2029-05")
    estimate_section = page.get_by_role("region", name="依目前診所設定試算")
    expect(estimate_section).to_contain_text("目前設定正職人數：4 位")
    expect(estimate_section).to_contain_text("名額硬上限：3 位")
    expect(estimate_section.get_by_role("alert")).to_contain_text("已超過最緊營業日")
