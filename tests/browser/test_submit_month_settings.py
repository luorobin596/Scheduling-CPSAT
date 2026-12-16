"""Playwright E2E acceptance tests for 3.1 submit-month-settings (T10-11, UI-REQ-003/008/014/016/019)."""

from __future__ import annotations

from copy import deepcopy
import re

from playwright.sync_api import expect

from tests.conftest import uid


def _three_shift_month_config(artificial: dict, *, month: str) -> dict:
    """Two-FT-staff, 3-shift (A/B/C) config where staff1 is unavailable on Monday C."""
    cfg = deepcopy(artificial)
    s_a, s_b, s_c = uid(1), uid(81), uid(82)
    r0, r1 = uid(2), uid(3)
    p1, p2 = uid(4), uid(84)

    cfg["period"] = {"month": month, "closedDates": []}
    cfg["shifts"] = [
        {"shiftId": s_a, "name": "早診", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
        {"shiftId": s_b, "name": "午診", "startTime": "13:30", "endTime": "17:30", "paidMinutes": 240},
        {"shiftId": s_c, "name": "晚診", "startTime": "17:30", "endTime": "21:30", "paidMinutes": 240},
    ]
    open_mon_tue = [
        {"weekday": 1, "shiftIds": [s_a, s_b, s_c]},
        {"weekday": 2, "shiftIds": [s_a, s_b, s_c]},
    ]
    cfg["calendar"] = {
        "timezone": "Asia/Taipei",
        "closedWeekdays": [0],
        "weeklyOpen": deepcopy(open_mon_tue),
    }
    cfg["roles"] = [
        {"roleId": r0, "name": "人工職務0", "weeklyOpen": deepcopy(open_mon_tue)},
        {"roleId": r1, "name": "人工職務1", "weeklyOpen": deepcopy(open_mon_tue)},
    ]
    cfg["coverage"] = {
        "countingMode": "SHARED",
        "slots": [
            {
                "weekday": wd,
                "shiftId": sid,
                "targetCount": 2,
                "minimumFullTime": 1,
                "maximumCount": 2,
                "roleRequirements": [
                    {"roleId": r0, "minimumCount": 0, "maximumCount": 2},
                    {"roleId": r1, "minimumCount": 1, "maximumCount": 1},
                ],
            }
            for wd in (1, 2)
            for sid in (s_a, s_b, s_c)
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["staff"] = [
        {
            "staffId": p1,
            "employeeNumber": None,
            "name": "人工甲",
            "employmentType": "FT",
            "roleIds": [r0, r1],
            "availableWeekly": [
                {"weekday": 1, "shiftIds": [s_a, s_b]},  # Unavailable on Monday C -> triggers conflict if off A+B
                {"weekday": 2, "shiftIds": [s_a, s_b, s_c]},
            ],
        },
        {
            "staffId": p2,
            "employeeNumber": None,
            "name": "人工乙",
            "employmentType": "FT",
            "roleIds": [r0, r1],
            "availableWeekly": deepcopy(open_mon_tue),
        },
    ]
    cfg["fixedAssignments"] = []
    cfg["requests"] = []
    cfg["roleBindings"] = {"extraRoleIds": [r0], "specialPairRoleId": r0}
    cfg["comfortPolicy"] = {
        "applicableWeekdays": [1, 2],
        "acTarget": 1,
        "otherLateTarget": 1,
        "earlyTarget": 1,
        "patternMapping": {
            "late": [[s_a, s_c], [s_b, s_c], [s_c]],
            "early": [[s_a, s_b], [s_a], [s_b]],
            "combination": [s_a, s_c],
            "other": [[s_b, s_c], [s_a, s_b]],
        },
    }
    return cfg


# ---------------------------------------------------------------------------
# Task 1.1: Monthly closures, partial/full leave, clear, unsubmitted & conflict fix
# ---------------------------------------------------------------------------


def test_monthly_requests_closure_partial_conflict_fix_and_unsubmitted(page, live_url, artificial):
    cfg = _three_shift_month_config(artificial, month="2028-01")
    setup = page.request.put(
        live_url + "/api/configuration",
        data={"baseConfigurationId": None, "configuration": cfg},
        headers={"Idempotency-Key": "setup-t10-full"},
    )
    assert setup.ok

    page.goto(live_url + "/settings?month=2028-01")

    group = page.get_by_role("group", name="個人月排休")
    closure_group = page.get_by_role("group", name="特殊全院休診")

    # 1. Special-closure overlap deadlock check: add leave on 2028-01-11 FIRST, then mark 2028-01-11 closed
    group.get_by_label("選擇員工").select_option(label="人工甲")
    group.get_by_label("全天休", exact=True).check()
    group.get_by_role("button", name="2028-01-11", exact=True).click()
    closure_group.get_by_label("特殊休診日期").fill("2028-01-11")
    closure_group.get_by_role("button", name="加入休診日").click()
    expect(closure_group.get_by_text("2028-01-11（額外給假）")).to_be_visible()
    expect(closure_group.get_by_role("button", name="移除休診日 2028-01-11")).to_be_visible()
    expect(closure_group.get_by_role("alert")).to_contain_text("人工甲（2028-01-11）")

    # Save is blocked while leave overlaps closed date; user can clear 2028-01-11 directly in the UI
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("alert", name="設定錯誤摘要")).to_contain_text("特殊休診日")
    group.get_by_role("button", name="2028-01-11 全天休 · 休診").click()
    group.get_by_role("button", name="清除此日").click()
    expect(closure_group.get_by_role("alert")).to_have_count(0)

    # 2. Opening a partial day leaves it unchanged. Marking every shift as off still blocks saving.
    group.get_by_label("半天休", exact=True).check()
    group.get_by_role("button", name="2028-01-03", exact=True).click()
    expect(group.get_by_text("勾選要休的班別。未選班別時由系統安排。")).to_be_visible()
    expect(group.get_by_text("指定上班：早診、午診、晚診")).to_have_count(0)

    group.get_by_label("休 早診").check()
    group.get_by_label("休 午診").check()
    group.get_by_label("休 晚診").check()
    expect(group.get_by_text("已勾選當日全部班別")).to_be_visible()
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("alert", name="設定錯誤摘要")).to_contain_text("真子集")

    # Uncheck 晚診 -> off A + B derives required C, which conflicts with Monday availability (staff + date + shift)
    group.get_by_label("休 晚診").uncheck()
    expect(group.get_by_text("指定上班：晚診")).to_be_visible()
    expect(group.get_by_role("alert")).to_contain_text("人工甲")
    expect(group.get_by_role("alert")).to_contain_text("2028-01-03")
    expect(group.get_by_role("alert")).to_contain_text("晚診")

    # Attempting to save with availability conflict triggers backend 422 locating person, date, shift
    page.get_by_role("button", name="儲存全部設定").click()
    summary = page.get_by_role("alert", name="設定錯誤摘要")
    expect(summary).to_contain_text("人工甲")
    expect(summary).to_contain_text("2028-01-03")
    expect(summary).to_contain_text("晚診")

    # Fix conflict: change Monday 2028-01-03 to FULL_OFF, add valid partial off on Tuesday 2028-01-04 (off A -> required B, C)
    group.get_by_label("全天休", exact=True).check()
    group.get_by_role("button", name=re.compile(r"^2028-01-03 休")).click()
    expect(group.get_by_role("button", name="2028-01-03 全天休")).to_have_attribute("aria-pressed", "true")
    group.get_by_label("半天休", exact=True).check()
    group.get_by_role("button", name="2028-01-04", exact=True).click()
    group.get_by_label("休 早診").check()
    expect(group.get_by_text("指定上班：午診、晚診")).to_be_visible()

    # Add and then clear a day on Tuesday 2028-01-18
    group.get_by_label("全天休", exact=True).check()
    group.get_by_role("button", name="2028-01-18", exact=True).click()
    group.get_by_role("button", name="2028-01-18 全天休").click()
    expect(group.get_by_role("button", name="2028-01-18", exact=True)).to_have_attribute("aria-pressed", "false")

    # Leave 人工乙 completely untouched -> must remain NOT_SUBMITTED!
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")

    # Reload and verify BOTH rendered DOM state and persisted API contract
    page.reload()
    expect(page.get_by_role("group", name="特殊全院休診").get_by_text("2028-01-11（額外給假）")).to_be_visible()
    reloaded_group = page.get_by_role("group", name="個人月排休")
    expect(reloaded_group).to_contain_text("人工甲（已提交，2 天）")
    expect(reloaded_group).to_contain_text("人工乙（未提交）")
    reloaded_group.get_by_label("選擇員工").select_option(label="人工甲")
    reloaded_group.get_by_label("全天休", exact=True).check()
    expect(reloaded_group.get_by_role("button", name="2028-01-03 全天休")).to_be_visible()
    expect(reloaded_group.get_by_role("button", name="2028-01-04 休 早診")).to_be_visible()

    data = page.request.get(live_url + "/api/configuration?month=2028-01").json()["data"]
    assert data["configuration"]["period"]["closedDates"] == ["2028-01-11"]
    reqs = {r["staffId"]: r for r in data["configuration"]["requests"]}
    assert reqs[uid(4)]["submissionState"] == "SUBMITTED"
    assert sorted(d["date"] for d in reqs[uid(4)]["days"]) == ["2028-01-03", "2028-01-04"]
    by_day = {d["date"]: d for d in reqs[uid(4)]["days"]}
    assert by_day["2028-01-03"] == {"date": "2028-01-03", "kind": "FULL_OFF", "offShiftIds": []}
    assert by_day["2028-01-04"] == {"date": "2028-01-04", "kind": "PARTIAL_OFF", "offShiftIds": [uid(1)]}
    assert uid(84) not in reqs or reqs[uid(84)]["submissionState"] == "NOT_SUBMITTED"


# ---------------------------------------------------------------------------
# Task 1.2: Weekly targets, pattern mapping, locked policy defaults & mode guard
# ---------------------------------------------------------------------------


def test_weekly_targets_mapping_roundtrip_and_fixed_policy_and_mode_locks(page, live_url, artificial):
    cfg = _three_shift_month_config(artificial, month="2028-02")
    setup = page.request.put(
        live_url + "/api/configuration",
        data={"baseConfigurationId": None, "configuration": cfg},
        headers={"Idempotency-Key": "setup-t11-full"},
    )
    assert setup.ok
    base_id = setup.json()["data"]["configurationId"]

    page.goto(live_url + "/settings?month=2028-02")

    # Mode lock & NaN-safe total late calculation
    expect(page.get_by_role("option", name="時數達標型（尚未開放）")).to_be_disabled()
    page.get_by_label("AC 週目標").fill("")
    expect(page.get_by_text("NaN")).to_have_count(0)
    page.get_by_label("AC 週目標").fill("1")
    page.get_by_label("其他晚班週目標").fill("2")
    page.get_by_label("早班週目標").fill("2")
    expect(page.get_by_text("含 AC 的總晚班目標：3")).to_be_visible()

    # Toggle applicable weekday (add 週三) and tune pattern mapping
    mode_group = page.get_by_role("group", name="週目標適用星期")
    mode_group.get_by_label("週三", exact=True).check()
    mapping_group = page.get_by_role("group", name="班型分類映射（依班別 ID）")
    mapping_group.locator("summary").click()
    mapping_group.get_by_label("早班 午診", exact=True).uncheck()

    # Regression: unchecking single [B] from early MUST NOT drop 午班代表（B） or uncheck 午（B） preset
    expect(mapping_group.get_by_label("午班代表（B）")).to_have_value(uid(81))
    expect(page.get_by_role("group", name="啟用班別", exact=True).get_by_label("午（B）")).to_be_checked()

    # Read-only fixed defaults visible without editable controls
    defaults_region = page.get_by_role("region", name="暫固定運算預設")
    expect(defaults_region).to_contain_text("每日跨職務最多班數：2 節")
    expect(defaults_region.locator("input, select")).to_have_count(0)

    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")

    # Reload and verify persisted targets, mapping, slot inference, and effectivePolicy
    page.reload()
    expect(page.get_by_label("AC 週目標")).to_have_value("1")
    expect(page.get_by_label("其他晚班週目標")).to_have_value("2")
    expect(page.get_by_label("早班週目標")).to_have_value("2")
    expect(page.get_by_text("含 AC 的總晚班目標：3")).to_be_visible()
    expect(page.get_by_role("group", name="班型分類映射（依班別 ID）").get_by_label("午班代表（B）")).to_have_value(uid(81))

    saved_data = page.request.get(live_url + "/api/configuration?month=2028-02").json()["data"]
    assert saved_data["configurationId"] != base_id
    cp = saved_data["configuration"]["comfortPolicy"]
    assert (cp["acTarget"], cp["otherLateTarget"], cp["earlyTarget"]) == (1, 2, 2)
    assert cp["applicableWeekdays"] == [1, 2, 3]
    assert [uid(81)] not in cp["patternMapping"]["early"]
    assert saved_data["effectivePolicy"]["weeklyTargets"] == cp
    assert saved_data["effectivePolicy"]["dailyRules"]["maxShifts"] == 2

    # Direct API attempts to override effectivePolicy or submit HOURS_TARGET are rejected with 422
    tamper_policy = page.request.put(
        live_url + "/api/configuration",
        data={
            "baseConfigurationId": saved_data["configurationId"],
            "configuration": saved_data["configuration"],
            "effectivePolicy": {**saved_data["effectivePolicy"], "dailyRules": {"maxShifts": 3}},
        },
        headers={"Idempotency-Key": "tamper-policy"},
    )
    assert tamper_policy.status == 422

    hours_target = page.request.put(
        live_url + "/api/configuration",
        data={
            "baseConfigurationId": saved_data["configurationId"],
            "configuration": {**saved_data["configuration"], "mode": "HOURS_TARGET"},
        },
        headers={"Idempotency-Key": "tamper-mode"},
    )
    assert hours_target.status == 422
    assert hours_target.json()["error"]["code"] == "MODE_NOT_AVAILABLE"


# ---------------------------------------------------------------------------
# Task 2.1: Full cross-section single-submit workflow from empty month draft
# ---------------------------------------------------------------------------


def test_full_single_submit_across_all_sections_restores_id_numbers_and_policy(page, live_url):
    page.goto(live_url + "/settings?month=2028-03")

    # 1. Business: quick-enable A/B/C and open Mon/Tue
    business = page.get_by_role("region", name="班別及每週營業")
    for label in ("早（A）", "午（B）", "晚（C）"):
        business.get_by_label(label, exact=True).check()
    business.get_by_label("週一全天", exact=True).check()
    business.get_by_label("週二全天", exact=True).check()
    business.get_by_label("週日休診", exact=True).check()

    # 2. Role & coverage (apply counts to the open shifts and customize Monday morning).
    page.get_by_role("group", name="啟用職務").get_by_role("checkbox", name="骨科", exact=True).check()
    page.get_by_label("骨科 全選營業時段").check()
    role = page.get_by_role("group", name="骨科", exact=True)
    bulk = role.get_by_role("group", name="套用所有已選時段", exact=True)
    bulk.get_by_label("需求人數").fill("1")
    bulk.get_by_label("最低正職人數").fill("1")
    role.get_by_text("設定個別班次", exact=True).click()
    mon_early_cell = page.get_by_role("group", name="週一 早 骨科")
    mon_early_cell.get_by_label("人數上限").fill("2")

    # 3. Staff: three full-time staff, all using the default business hours.
    for name in ("正職甲", "正職乙", "正職丙"):
        page.get_by_label("新增員工姓名").fill(name)
        page.get_by_role("button", name="新增員工", exact=True).click()
        emp = page.get_by_role("group", name=name, exact=True)
        emp.get_by_label("骨科", exact=True).check()

    # 4. Weekly fixed template for 正職甲 (inline + row, allowSubstitution defaults to checked)
    fixed = page.get_by_role("group", name="每週固定班")
    fixed.get_by_role("button", name="新增固定班").click()
    fixed_row = fixed.locator(".fixed-row").nth(0)
    fixed_row.get_by_label("固定職務").select_option(label="骨科")
    fixed_row.get_by_label("固定時段").select_option(label="週一 早")
    fixed_row.get_by_label("固定人員").select_option(label="正職甲")
    expect(fixed_row.get_by_label("允許代班")).to_be_checked()

    # 5. Monthly requests: 正職甲 explicitly submitted with no leave; 正職乙 left unsubmitted
    req_group = page.get_by_role("group", name="個人月排休")
    req_group.get_by_label("選擇員工").select_option(label="正職甲")
    req_group.get_by_label("已提交本月意願").check()

    # 6. Mode / weekly targets
    page.get_by_label("AC 週目標").fill("1")
    page.get_by_label("其他晚班週目標").fill("2")
    page.get_by_label("早班週目標").fill("1")

    # Single submit for all sections
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")

    # Reload and verify configurationId, employee numbers, submission states, and effectivePolicy
    page.reload()
    staff_table = page.get_by_role("table", name="員工清單", exact=True)
    for name in ("正職甲", "正職乙", "正職丙"):
        row = staff_table.get_by_role("row").filter(has=page.get_by_role("rowheader", name=name, exact=True))
        expect(row.get_by_role("cell").first).to_have_text(re.compile(r"^\d+$"))

    data = page.request.get(live_url + "/api/configuration?month=2028-03").json()["data"]
    assert data["configurationId"] is not None
    assert data["effectivePolicy"]["policyVersion"] == "comfort-v1"
    assert data["effectivePolicy"]["weeklyTargets"]["acTarget"] == 1
    assert data["effectivePolicy"]["weeklyTargets"]["otherLateTarget"] == 2
    staff_by_name = {s["name"]: s for s in data["configuration"]["staff"]}
    assert all(isinstance(s["employeeNumber"], int) and s["employeeNumber"] > 0 for s in staff_by_name.values())
    assert all(s["availableWeekly"] == data["configuration"]["calendar"]["weeklyOpen"] for s in staff_by_name.values())
    assert len(data["configuration"]["fixedAssignments"]) == 1
    reqs = {r["staffId"]: r for r in data["configuration"]["requests"]}
    assert reqs[staff_by_name["正職甲"]["staffId"]] == {
        "staffId": staff_by_name["正職甲"]["staffId"],
        "submissionState": "SUBMITTED",
        "days": [],
    }
    assert staff_by_name["正職乙"]["staffId"] not in reqs


# ---------------------------------------------------------------------------
# Task 2.2: UI-REQ-008 two-draft conflict, non-duplicated status & post-commit same-key replay
# ---------------------------------------------------------------------------


def test_two_drafts_conflict_keeps_beta_input_and_same_key_retry_replays(context, live_url, artificial):
    """UI-REQ-008 delta scenario: concurrent Draft A & Draft B + 503 retry + post-commit idempotency replay."""
    cfg = _three_shift_month_config(artificial, month="2028-05")
    page_a = context.new_page()
    page_b = context.new_page()
    try:
        setup = page_a.request.put(
            live_url + "/api/configuration",
            data={"baseConfigurationId": None, "configuration": cfg},
            headers={"Idempotency-Key": "setup-ui-req-008"},
        )
        assert setup.ok

        # Open two concurrent browser drafts on the exact same saved version
        page_a.goto(live_url + "/settings?month=2028-05")
        page_b.goto(live_url + "/settings?month=2028-05")
        expect(page_a.get_by_label("AC 週目標")).to_have_value("1")
        expect(page_b.get_by_label("AC 週目標")).to_have_value("1")

        # Draft A edits weekly targets and saves -> wins!
        page_a.get_by_label("AC 週目標").fill("2")
        page_a.get_by_label("其他晚班週目標").fill("2")
        page_a.get_by_role("button", name="儲存全部設定").click()
        expect(page_a.get_by_role("status")).to_have_text("已儲存全部設定")

        # Draft B (still on old baseConfigurationId) enters partial leave and submits -> 409 conflict
        req_b = page_b.get_by_role("group", name="個人月排休")
        req_b.get_by_label("選擇員工").select_option(label="人工乙")
        req_b.get_by_label("半天休", exact=True).check()
        req_b.get_by_role("button", name="2028-05-01", exact=True).click()
        req_b.get_by_role("checkbox", name="休 早診", exact=True).check()
        expect(req_b.get_by_text("指定上班：午診、晚診")).to_be_visible()

        page_b.get_by_role("button", name="儲存全部設定").click()
        alert_b = page_b.get_by_role("alert", name="設定錯誤摘要")
        expect(alert_b).to_contain_text("衝突")
        # Status text is not duplicated when error details are empty
        expect(page_b.get_by_role("status")).to_have_text("設定版本、識別碼或儲存請求與現有紀錄衝突")
        # Draft B retains its newly entered partial leave AND offers a reload button
        expect(req_b.get_by_role("checkbox", name="休 早診", exact=True)).to_be_checked()
        expect(req_b.get_by_text("指定上班：午診、晚診")).to_be_visible()
        reload_btn = page_b.get_by_role("button", name="重新載入最新版")
        expect(reload_btn).to_be_visible()

        # Persisted server state has Draft A's weekly targets and ZERO contamination from Draft B
        server_state = page_a.request.get(live_url + "/api/configuration?month=2028-05").json()["data"]
        assert server_state["configuration"]["comfortPolicy"]["acTarget"] == 2
        assert server_state["configuration"]["comfortPolicy"]["otherLateTarget"] == 2
        assert server_state["configuration"]["requests"] == []

        # Clicking "重新載入最新版" in Draft B loads Draft A's winning version cleanly
        reload_btn.click()
        expect(page_b.get_by_label("AC 週目標")).to_have_value("2")
        expect(page_b.get_by_label("其他晚班週目標")).to_have_value("2")

        # Post-commit network drop + retry: first PUT reaches server & commits, browser loses response,
        # retry sends the EXACT same Idempotency-Key and replays the EXACT same configurationId!
        seen_keys: list[str] = []
        committed_id: list[str] = []
        drop_once = {"remaining": 1}

        def intercept_put(route):
            if route.request.method == "PUT":
                key = route.request.headers.get("idempotency-key", "")
                seen_keys.append(key)
                if drop_once["remaining"] > 0:
                    drop_once["remaining"] -= 1
                    upstream = route.fetch()
                    assert upstream.ok
                    committed_id.append(upstream.json()["data"]["configurationId"])
                    route.abort("failed")
                    return
            route.continue_()

        page_b.route("**/api/configuration", intercept_put)
        page_b.get_by_label("早班週目標").fill("3")
        page_b.get_by_role("button", name="儲存全部設定").click()
        expect(page_b.get_by_role("alert", name="設定錯誤摘要")).to_contain_text("儲存失敗，請重試")

        # Retry without editing -> MUST reuse the exact same Idempotency-Key and replay committed_id[0]
        page_b.get_by_role("button", name="儲存全部設定").click()
        expect(page_b.get_by_role("status")).to_have_text("已儲存全部設定")
        assert len(seen_keys) == 2 and seen_keys[0] and seen_keys[0] == seen_keys[1]
        after_replay = page_a.request.get(live_url + "/api/configuration?month=2028-05").json()["data"]
        assert after_replay["configurationId"] == committed_id[0]

        # Next edit is a new intent -> MUST use a fresh Idempotency-Key and create a new configurationId
        page_b.get_by_label("早班週目標").fill("2")
        page_b.get_by_role("button", name="儲存全部設定").click()
        expect(page_b.get_by_role("status")).to_have_text("已儲存全部設定")
        assert len(seen_keys) == 3 and seen_keys[2] != seen_keys[1]
        after_new = page_a.request.get(live_url + "/api/configuration?month=2028-05").json()["data"]
        assert after_new["configurationId"] != committed_id[0]
    finally:
        page_a.close()
        page_b.close()
