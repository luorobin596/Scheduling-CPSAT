# comfort-scheduling Spec Delta

## ADDED Requirements

### Requirement: CPF-REQ-034 跨規模人力認證分區、週目標零偏差斷言與 CI 自動化驗證

後端人力認證測試套件 SHALL 以純記憶體運算驗證舒適公平型排班（固定四小時班別、週目標 `1 AC（含於 3 晚）／3 晚／2 早`，請假週依 `CPF-REQ-014` 換算）在跨規模人力供給與多元休假下之合規性與公平性，並劃分為「對外保證認證區」（強制雙階段 `verify_final_snapshot == ()`、分數重算一致、`proven_prefix >= 17`、週目標三項零偏差含雙向 AC 偏差、回補不退化）與「已知數學／效能限制區」（強制 100% 雙階段合規並於報表明註數學下限或收斂瓶頸）。套件 SHALL 以 `staffing_smoke`、`staffing_certified`、`staffing_fuzz` 三層標記支援 GitHub Actions 與上線後獨立執行，且預設不寫入版本控管目錄。

#### Scenario: CPF-AC-034-A 對外保證認證區全數達標且收斂至少 17 層

- **WHEN** 執行 `pytest -m staffing_certified` 涵蓋對外保證認證區所有規模（`N=3/4`、`N=3/5`、`N=3/5+兒童`、`N=4/6`、`N=5/7`）及不違反單日最低出勤前提之多元休假情境
- **THEN** 全部標準認證案例皆通過 `verify_final_snapshot == ()`、19 層分數重算一致、`proven_prefix >= 17`（密集半日休實際診所 2026-12 達 `proven_prefix >= 16`）、`late_deficit_sum == 0`、`ac_deviation_sum == 0`（無少排亦無超排 AC）、`early_deficit_sum == 0` 與 `final_shortfall <= normal_shortfall`；指定輸出環境變數時自動產出 Markdown 與 JSON 認證報表。

#### Scenario: CPF-AC-034-B 已知數學與效能限制區 100% 合規且誠實揭露邊界

- **WHEN** 執行已知數學／效能限制區案例（含 `N=2/3`、`N=4/7`、`N=5/8`、`N=6/9`、`N=6/10` 與極緊人力 `N=3/3`）
- **THEN** 所有可行解皆通過 `verify_final_snapshot == ()`、分數重算一致且回補不退化；報表清楚標註每個案例之 `proven_prefix`、實際偏差值與所屬限制原因（`N=2/3` `C=2 → AC ≥ 1` 下限、`N=4/7` `3S > 5N` 晚班下限，或大場 L09／L13／L18 收斂瓶頸），且不影響對外保證認證區之嚴格斷言。

#### Scenario: CPF-AC-034-C PR 快速閘門與排程認證工作流程獨立運作不觸碰正式資料

- **WHEN** 於 GitHub Actions 觸發 `ci.yml`（PR／push `main`）或 `staffing-certification.yml`（排程／`workflow_dispatch`），或於網站上線後獨立執行認證命令
- **THEN** `ci.yml` 在數分鐘內完成核心後端測試、`staffing_smoke`（含不可行邊界與代表性保證規模）與前端建置；`staffing-certification.yml` 獨立於正式資料庫執行 `staffing_certified` 與 `staffing_fuzz` 並將認證報表上傳為 Workflow Artifacts。

## MODIFIED Requirements

### Requirement: CPF-REQ-031-L1 多診所不可行邊界安全拒絕與診斷驗證

後端驗證套件 SHALL 以 `staffing_smoke` 標記驗證 7 類典型不可行診所設定均於短時間內安全拒絕、絕不交付合法班表，且回報預期之具體錯誤類型或結構化診斷碼（含日期與細節）；預設執行不寫入版本控管目錄，僅於指定報表輸出環境變數時產出 JSON 證據。

#### Scenario: CPF-AC-031-L1 全部 7 類不可行邊界 100% 精準診斷

- **WHEN** 執行 `tests/test_layer1_infeasible_boundaries.py` 涵蓋週六過人、撞期短缺、不同人數不足、無代理人、指定班衝突、超週末固定休診與資格缺失等 7 類案例
- **THEN** 全部案例皆於耗時門檻內安全拒絕，診斷碼命中率達 100%；指定 `STAFFING_REPORT_DIR` 時輸出 `layer1-report.json`，未指定時不污染工作樹。

### Requirement: CPF-REQ-031-L3 固定週目標之隨機休假模糊壓測驗證

後端驗證套件 SHALL 在固定週目標（`1 AC（含於 3 晚）／3 晚／2 早`）下，以 `staffing_fuzz` 標記對 5 種代表性認證原型——純骨科 `N=3/4`、純骨科 `N=3/5`、完整 `docs/clinic-profile.md` 診所參數（`N=3/5+小兒 4 固定班`、全職務回補、自動推算每日不同人數，含無休診與 `2026-12-25` 特殊休診）、純骨科 `N=4/6` 與純骨科 `N=5/7`——執行批量確定性隨機休假模糊壓測（混用全天休、半日休、不均天數與未提交），驗證所有可行解 100% 通過雙階段獨立驗證（`verify_final_snapshot == ()`）與分數重算一致，所有偶發無解皆安全拒絕附非空診斷，並量化統計各原型之 `proven_prefix >= 17` 與三項週目標零偏差（含雙向 AC 偏差）達標率。

#### Scenario: CPF-AC-031-L3 批量隨機休假壓測零違規且輸出統計證據

- **WHEN** 執行 `pytest -m staffing_fuzz`（位於 `tests/test_staffing_certification.py`）
- **THEN** 全部可行樣本皆通過 `verify_final_snapshot == ()` 與 `independent_score` 一致，全部偶發無解樣本皆安全拒絕且具非空 `diagnostics`，並於指定報表目錄輸出含雙向 AC 偏差與 `proven_prefix >= 17` 統計之 JSON／Markdown 證據。

### Requirement: CPF-REQ-032 後端多情境運算穩定性、公平性與安全拒絕驗證

後端運算核心（`solve_full_month`：正常班 19 層最佳化與雙層動態回補）SHALL 在跨人力供需、休假異質性、多職務固定班代班、營業結構與特殊休診、合理週目標政策（滿足 `acTarget + otherLateTarget + earlyTarget <= len(applicableWeekdays)`）及複合壓力等不同診所輸入參數下，交付皆通過零 CP-SAT 依賴雙階段獨立驗證（`verify_final_snapshot == ()`）之合法班表，並於不可行或未支援邊界（含非四小時班別與超週末固定休診）安全拒絕且附診斷資訊。所有情境整併於統一認證套件 `tests/test_staffing_certification.py` 與 `tests/test_layer1_infeasible_boundaries.py` 維護。

#### Scenario: CPF-AC-032-A 跨規模人力供需與回補效益

- **WHEN** 以診所結構分別輸入每節需求 N=2～6 及其對應建議正職人數（3～10 人），執行完整兩階段排班
- **THEN** 所有可行情境皆通過 `verify_final_snapshot == ()` 與 19 分量分數重算一致；回補不增加任何違規且最終總缺班人次不大於正常班缺班人次；對外保證認證區另須達 `proven_prefix >= 17` 與週目標三項零偏差，限制區完整記錄實測 `proven_prefix`、偏差與原因。

#### Scenario: CPF-AC-032-B 非對稱排休、半日休與未提交混用

- **WHEN** 輸入高度不均全天休（不同制度容量）、大量半日休、集中撞期排休，或混用 `SUBMITTED` 與 `NOT_SUBMITTED` 員工
- **THEN** 可行情境皆通過雙階段獨立驗證；每位員工之正常容量依原始排休精確計算，第 3～4 層達成率分數與獨立重算完全一致；未提交者正常參與系統預排休與回補。

#### Scenario: CPF-AC-032-C 多職務、固定班代班與共享計數

- **WHEN** 輸入雙職務固定班互代、代理人同日全休（分別設定允許代班與不允許代班）、`SHARED` 共享計數模式及 3 職務資格不均設定
- **THEN** 允許代班但無合格代理人時安全回報無解；不允許代班時觸發職務停開（`role_closures` 非空）且其餘時段正常合法排班；共享計數與多職務皆遵守每日跨職務班數上限與獨立驗證。

#### Scenario: CPF-AC-032-D 特殊休診、跨月長度、非均等班長與無週六營業

- **WHEN** 輸入單日與連續三日特殊全院休診、28 天與 30 天月份、早午晚不同計薪分鐘（依 `FUT-009` 首版契約檢核），以及週六日皆固定休診之設定
- **THEN** 特殊休診日無實際排班且不計入月工時、虛擬展開正確計入週班型；非四小時計薪輸入於契約層明確拒絕；週六日休診時自由排休額度為零且不產生系統預排休與回補。

#### Scenario: CPF-AC-032-E 合理週目標政策、含週六適用星期與兩班制診所

- **WHEN** 輸入滿足 `acTarget + otherLateTarget + earlyTarget <= len(applicableWeekdays)` 之偏晚組合目標（2/2/1）與放寬目標（1/1/1）、適用星期含週六（1～6），以及僅早晚兩班制診所
- **THEN** 運算核心依當次參數計算調整後週目標與 19 層分數，全部通過雙階段獨立驗證且可觀測不同目標對缺口之影響。

#### Scenario: CPF-AC-032-F 複合壓力與故意不可行邊界

- **WHEN** 輸入複合大場（N=6、10 人、雙職務、不均排休、特殊休診）、超緊人力（N=3、3 人），以及故意不可行設定（人數超週六上限、指定班撞常態不可用、固定休診超過週末天數）
- **THEN** 複合壓力與超緊人力若有解必通過雙階段獨立驗證；故意不可行設定均不得交付合法班表，且回報明確之錯誤或 `diagnostics`。

## REMOVED Requirements

### Requirement: CPF-REQ-031-L2 固定週目標之 Pairwise 成對參數組合驗證
**Reason**: 原 `test_layer2_pairwise_matrix.py` 與 `test_backend_scenario_matrix.py` 高度重複，包含已由 `FUT-009` 淘汰之非均等班長路徑，且僅記錄而不強制斷言週目標零偏差與雙階段驗證；其多職務、排休、特殊休診與跨月覆蓋已整併至 `CPF-REQ-034` 與 `CPF-REQ-032`。
**Migration**: 以 `pytest -m staffing_certified`（`tests/test_staffing_certification.py`）取代原 `tests/test_layer2_pairwise_matrix.py`。

### Requirement: CPF-REQ-031-L4 多診所部署前 Go/No-Go 量化門檻判定
**Reason**: 原 `test_layer4_go_no_go_gate.py` 依賴跨檔案讀寫 `openspec/changes/archive/` JSON 檔案且門檻停留在單向缺口與 `proven_prefix >= 16` 觀察值；現改由統一認證套件與 GitHub Actions 工作流程直接執行硬門檻並輸出 Artifacts。
**Migration**: 以 `CPF-REQ-034` 之分層認證套件與 `.github/workflows/staffing-certification.yml` 報表輸出取代原 `tests/test_layer4_go_no_go_gate.py`。
