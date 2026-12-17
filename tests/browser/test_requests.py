from copy import deepcopy

from playwright.sync_api import expect

from tests.browser.conftest import login_fresh_account, seed_split_config
from tests.conftest import uid


def test_leave_calendar_saves_each_staff_member(page, live_url, live_db_path, artificial):
    login_fresh_account(page, live_url, live_db_path)
    month = "2027-05"
    artificial["period"]["month"] = month
    shifts = artificial["shifts"]
    shifts.extend([
        {**shifts[0], "name": "人工午", "shiftId": uid(81), "startTime": "13:00", "endTime": "17:00"},
        {**shifts[0], "name": "人工晚", "shiftId": uid(82), "startTime": "17:00", "endTime": "21:00"},
    ])
    weekly = [{"weekday": 1, "shiftIds": [shift["shiftId"] for shift in shifts]}]
    artificial["calendar"]["weeklyOpen"] = weekly
    for role in artificial["roles"]:
        role["weeklyOpen"] = deepcopy(weekly)
    slot = artificial["coverage"]["slots"][0]
    artificial["coverage"]["slots"] = [{**slot, "shiftId": shift["shiftId"]} for shift in shifts]
    first = artificial["staff"][0]
    first["availableWeekly"] = weekly
    artificial["staff"].append({**first, "staffId": uid(84), "name": "人工乙"})
    seed_split_config(page, live_url, artificial)

    page.goto(f"{live_url}/settings?month={month}")
    group = page.get_by_role("group", name="個人月排休")
    calendar = group.get_by_role("table", name="2027 年 5 月")
    employee = group.get_by_label("選擇員工")
    employee.select_option(label="人工甲")
    expect(calendar).to_have_count(0)
    group.get_by_label("全天休", exact=True).check()
    expect(calendar.get_by_role("button", name="2027-05-02 休診")).to_be_disabled()
    calendar.get_by_role("button", name="2027-05-03", exact=True).click()
    calendar.get_by_role("button", name="2027-05-10", exact=True).click()
    group.get_by_role("button", name="儲存排休").click()
    expect(group.get_by_role("status")).to_have_text("已覆寫儲存當月排休設定")

    group.get_by_label("半天休", exact=True).check()
    calendar.get_by_role("button", name="2027-05-17", exact=True).click()
    group.get_by_role("checkbox", name="休 人工晚", exact=True).check()
    expect(group.get_by_text("指定上班：人工早班、人工午")).to_be_visible()
    group.get_by_role("button", name="儲存排休").click()
    expect(group.get_by_role("status")).to_have_text("已覆寫儲存當月排休設定")

    employee.select_option(label="人工乙")
    expect(calendar).to_have_count(0)
    group.get_by_label("全天休", exact=True).check()
    calendar.get_by_role("button", name="2027-05-24", exact=True).click()
    group.get_by_role("button", name="儲存排休").click()
    expect(group.get_by_role("status")).to_have_text("已覆寫儲存當月排休設定")

    page.reload()
    employee.select_option(label="人工甲")
    group.get_by_label("半天休", exact=True).check()
    expect(calendar.get_by_role("button", name="2027-05-03 全天休")).to_be_visible()
    expect(calendar.get_by_role("button", name="2027-05-10 全天休")).to_be_visible()
    calendar.get_by_role("button", name="2027-05-17 休 人工晚").click()
    expect(group.get_by_role("checkbox", name="休 人工晚", exact=True)).to_be_checked()
    expect(group.get_by_text("指定上班：人工早班、人工午")).to_be_visible()
    expect(calendar.get_by_role("button", name="2027-05-24", exact=True)).to_be_visible()

    employee.select_option(label="人工乙")
    group.get_by_label("全天休", exact=True).check()
    expect(calendar.get_by_role("button", name="2027-05-24 全天休")).to_be_visible()
    expect(calendar.get_by_role("button", name="2027-05-03", exact=True)).to_be_visible()
