from playwright.sync_api import expect

from tests.conftest import uid


def test_partial_leave_clear_and_confirmation(page, live_url, artificial):
    artificial["period"]["month"] = "2027-05"
    shifts = artificial["shifts"]
    for i, start in enumerate(("13:00","18:00"), 1):
        shifts.append({**shifts[0], "name":"人工"+("午","晚")[i-1],"shiftId":uid(80+i),"startTime":start,"endTime":("16:00","21:00")[i-1]})
    artificial["calendar"]["weeklyOpen"] = [{"weekday":1,"shiftIds":[s["shiftId"] for s in shifts]}]
    assert page.request.put(live_url+"/api/configuration",data={"baseConfigurationId":None,"configuration":artificial},
                            headers={"Idempotency-Key":"setup-leave"}).ok
    page.goto(live_url+"/settings?month=2027-05")
    group=page.get_by_role("group",name="個人月排休")
    group.get_by_label("選擇員工").select_option(label="人工甲")
    group.get_by_label("排休日期").fill("2027-05-03")
    group.get_by_label("部分排休",exact=True).check()
    group.get_by_label("休 人工早班").check()
    group.get_by_label("休 人工午").check()
    expect(group.get_by_text("指定上班：人工晚")).to_be_visible()
    expect(group.get_by_text("超出常態時段：人工晚")).to_be_visible()
    group.get_by_role("button",name="清除此日").click()
    expect(group.get_by_text("由系統安排")).to_be_visible()
