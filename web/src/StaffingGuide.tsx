type GuaranteeZone = "CERTIFIED" | "OBSERVED";

interface StaffingGuideRow {
  id: string;
  demandPerShift: number;
  weeklyHours: number;
  theoreticalStaff: string;
  staffCountLabel: string;
  supplyRatio: string;
  zone: GuaranteeZone;
  summary: string;
}

const STAFFING_ROWS: readonly StaffingGuideRow[] = [
  {
    id: "n2-3",
    demandPerShift: 2,
    weeklyHours: 132,
    theoreticalStaff: "3.3",
    staffCountLabel: "3 位（約 91%）／ 4 位（約 121%）",
    supplyRatio: "約 91% / 121%",
    zone: "OBSERVED",
    summary:
      "3 位 100% 合法合規且收斂達 17/19 層（週缺約 3 班由兼職補），但因每班最低正職 1 人且每人每日最多 2 節，只要單日 C 班排滿 2 人必強制至少 1 人上 AC；3 人各 3 晚共 9 晚至少需 4 天排滿 C 班，數學上必產生 ≥4 次 AC（超過 3 人合計目標 3 次）。4 位則屬人力過剩且週六易超過開班上限。",
  },
  {
    id: "n3-4",
    demandPerShift: 3,
    weeklyHours: 200,
    theoreticalStaff: "5.0",
    staffCountLabel: "4 位",
    supplyRatio: "約 80%",
    zone: "CERTIFIED",
    summary:
      "人力下限，需兼職補班；為最穩定之對外保證配置之一，常態休假與隨機休假模糊壓測皆 100% 達 17/19 層且週目標（1 AC／3 晚／2 早）三項零偏差。3 位（約 60%）缺班明顯，建議補編正職。",
  },
  {
    id: "n3-5",
    demandPerShift: 3,
    weeklyHours: 200,
    theoreticalStaff: "5.0",
    staffCountLabel: "5 位（含 5 位＋兒童 4 固定班）",
    supplyRatio: "約 100%",
    zone: "CERTIFIED",
    summary:
      "人力上限，涵蓋現行骨科＋兒童 4 固定班配置；常態分散休假可達 17/19 層與週目標 0/0/0（實際 2026-12 密集半日休診所資料亦達 0/0/0、16/19 層）。因平日 C 班總格 5×3 = 15 剛好零餘裕，建議同日平日至少保留 3 位可出勤，避免撞期導致該週晚班跌破 15 格。",
  },
  {
    id: "n4-6",
    demandPerShift: 4,
    weeklyHours: 268,
    theoreticalStaff: "6.7",
    staffCountLabel: "6 位",
    supplyRatio: "約 90%",
    zone: "CERTIFIED",
    summary:
      "需少量兼職補班；常態休假可穩定通過 100% 合規、週目標三項零偏差且 19 層收斂達 17 層以上認證（極端隨機撞期休假偶發 1–2 次 AC 偏差），為每節 4 人規模之推薦配置。",
  },
  {
    id: "n4-7",
    demandPerShift: 4,
    weeklyHours: 268,
    theoreticalStaff: "6.7",
    staffCountLabel: "7 位",
    supplyRatio: "約 104%",
    zone: "OBSERVED",
    summary:
      "100% 合法合規，但平日晚班每週共 5×4 = 20 格、低於 7×3 = 21 晚，全勤週在數學上必然缺晚班（3S > 5N），且個人月工時會略低於滿額。",
  },
  {
    id: "n5-7",
    demandPerShift: 5,
    weeklyHours: 336,
    theoreticalStaff: "8.4",
    staffCountLabel: "7 位",
    supplyRatio: "約 83%",
    zone: "CERTIFIED",
    summary:
      "兼職補班需求較多，但正職排班裕度充足；為最穩定之大場保證配置，常態休假與隨機休假模糊壓測皆 100% 達 17/19 層且週目標三項零偏差。",
  },
  {
    id: "n5-8",
    demandPerShift: 5,
    weeklyHours: 336,
    theoreticalStaff: "8.4",
    staffCountLabel: "8 位",
    supplyRatio: "約 95%",
    zone: "OBSERVED",
    summary:
      "100% 合法合規、總工時接近平衡；但休假少的週次單日被迫 AC 達 8 − 5 = 3 人，且大場雙向 AC 偏差與收斂層數（停於 L09）受現行單執行緒求解器瓶頸影響。",
  },
  {
    id: "n6-9-10",
    demandPerShift: 6,
    weeklyHours: 404,
    theoreticalStaff: "10.1",
    staffCountLabel: "9～10 位",
    supplyRatio: "89%～100%",
    zone: "OBSERVED",
    summary:
      "100% 合法合規，但平日每日需 18 人次（每人最多 2 節，至少 9 人上班），10 位時平日晚班 30 = 30 零餘裕、被迫 AC 高且求解器停於 L09–L13；實務建議採 9 位搭配兼職，或 10 位以上保留調度彈性。",
  },
];

function zoneLabel(zone: GuaranteeZone): string {
  return zone === "CERTIFIED" ? "對外保證達標區" : "已知數學／效能限制區";
}

export function StaffingGuide() {
  return (
    <article className="staffing-guide">
      <header className="staffing-guide-header">
        <h1>建議人數</h1>
        <p className="staffing-guide-lead">
          本頁整理舒適公平型排班（每節固定 4 小時、平日早／午／晚＋週六早／午）的建議正職人數對照表，
          並依後端自動化實測結果明確區分「對外保證達標區」與「已知數學／效能限制區」，協助診所在開班設定前評估人力配置與兼職補班需求。
        </p>
      </header>

      <section className="guide-card" aria-labelledby="guide-formula-heading">
        <h2 id="guide-formula-heading">一、每週工時估算與舒適週目標基準</h2>
        <div className="guide-grid">
          <div className="guide-metric-box">
            <h3>人力供給／需求估算方式</h3>
            <ul>
              <li>
                <strong>每週開班數</strong>：平日 3 節 × 5 天，加上週六早（A）、午（B）2 節；每節固定 4 小時。
              </li>
              <li>
                <strong>每週需求人次</strong>：<code>17N − 1</code>（假設週六午班比其他班少 1 人，與現行 3／3／2 結構一致）。
              </li>
              <li>
                <strong>每週需求工時</strong>：<code>4 × (17N − 1)</code> 小時；全月約為每週值乘以 4.3（無國定假日時比例不變）。
              </li>
              <li>
                <strong>建議正職人數區間</strong>：以每位全職每週供給 40 小時估算，建議落在需求工時的 <strong>80%～100%</strong>（低於 80% 缺班明顯；高於 100% 容易超額或觸發週六上限）。
              </li>
            </ul>
          </div>

          <div className="guide-metric-box">
            <h3>舒適型每週目標與請假週換算</h3>
            <ul>
              <li>
                <strong>預設平日週目標</strong>：每人每週 <strong>1 次 AC（計入總晚班）、共 3 晚、2 早</strong>（共 5 個適用平日）。
              </li>
              <li>
                <strong>請假週自動換算</strong>：當員工該週有個人排休或系統預排休時，系統依該員當週剩餘合法可排機會自動調降個人目標（例如可排 4／3／2／1 日時，晚班目標依序為 3／3／2／1、早班為 1／0／0／0），達成換算後目標即視為達標。
              </li>
              <li>
                <strong>AC 週目標</strong>　新版先減少全體偏差，總偏差相同時優先減少超額，最後分散偏差。若目標為 1 次，其他條件相同時，0 次優先於 2 次。
              </li>
            </ul>
          </div>
        </div>
      </section>

      <section className="guide-card" aria-labelledby="guide-table-heading">
        <h2 id="guide-table-heading">二、各規模建議人數與系統保證分區對照表</h2>
        <p>以下認證與耗時資料來自舊版 19 層模型。新版採 17 層，尚待重新驗證各人力情境。</p>
        <div className="guide-zone-legend" aria-label="保證分區說明">
          <span className="guide-badge guide-badge-CERTIFIED">對外保證達標區</span>
          <span>
            自動化認證測試強制檢核：雙階段 100% 合規（0 違規）、19 層分數一致、週目標三項零偏差（晚／AC 雙向／早 = 0/0/0）且收斂達 17/19 層以上。
          </span>
          <span className="guide-badge guide-badge-OBSERVED">已知數學／效能限制區</span>
          <span>
            雙階段仍保證 100% 合法合規（0 違規、回補不破週目標上限），但因人數數學下限或大場求解瓶頸，不保證每週皆為 0 偏差或收斂達 17 層。
          </span>
        </div>

        <div className="staffing-table-wrap" tabIndex={0} role="region" aria-label="各規模建議人數對照表">
          <table className="staffing-guide-table">
            <caption>每節需求 N = 2 至 6 之工時估算、建議正職人數與自動化認證分區</caption>
            <thead>
              <tr>
                <th scope="col">每節人數 N</th>
                <th scope="col">每週需求工時</th>
                <th scope="col">理論人數（÷40）</th>
                <th scope="col">正職人數配置</th>
                <th scope="col">正職供給比</th>
                <th scope="col">系統保證分區</th>
                <th scope="col">週目標、收斂與實務說明</th>
              </tr>
            </thead>
            <tbody>
              {STAFFING_ROWS.map(row => (
                <tr key={row.id} className={row.zone === "CERTIFIED" ? "guide-row-certified" : "guide-row-observed"}>
                  <td><strong>{row.demandPerShift}</strong></td>
                  <td>{row.weeklyHours} 小時</td>
                  <td>{row.theoreticalStaff}</td>
                  <td><strong>{row.staffCountLabel}</strong></td>
                  <td>{row.supplyRatio}</td>
                  <td>
                    <span className={`guide-badge guide-badge-${row.zone}`}>{zoneLabel(row.zone)}</span>
                  </td>
                  <td className="guide-summary-cell">{row.summary}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="guide-card" aria-labelledby="guide-limits-heading">
        <h2 id="guide-limits-heading">三、數學下限、求解器現況與補充提醒</h2>
        <div className="guide-notes">
          <div className="guide-note-item">
            <h3>1. 三個與排班演算法無關的數學下限</h3>
            <ul>
              <li>
                <strong>晚班 3 次／週上限（<code>3S ≤ 5N</code>）</strong>：平日 C 班每週共有 <code>5N</code> 格，若全體 <code>S</code> 位正職於正常週皆要排滿 3 晚，必須滿足 <code>3S ≤ 5N</code>。例如 <code>N = 4、7 位正職</code> 時 <code>3 × 7 = 21 &gt; 20</code>，數學上必然缺晚班；而 <code>N = 3、5 位正職</code>（<code>15 = 15</code>）為零餘裕，同日若有 3 人以上休假或同休晚班亦會使該週晚班總額跌破 15 格。
              </li>
              <li>
                <strong>單日被迫 AC 下限（<code>S − N</code>）</strong>：每人每日最多 2 節，在優先避免非自願單節的前提下，當日出勤 <code>S</code> 人皆上 2 節時，午班 B 最多容納 <code>N</code> 人，其餘 <code>max(0, S − N)</code> 人當日必定落入 AC（如 <code>N = 5/8</code> 與 <code>N = 6/10</code>）。
              </li>
              <li>
                <strong><code>N = 2、3 位正職</code> 的 <code>C = 2 → AC ≥ 1</code> 下限</strong>：在每班最低正職 1 人且每人每日上 2 節時，無論當日 2 人或 3 人出勤，只要 C 班排滿 2 人（<code>C = 2</code>）就必然強制至少 1 人上 AC；3 人各 3 晚共 9 晚至少需要 4 天排滿 C 班，因此正常上班週數學上必然出現 ≥4 次 AC（高於 3 人合計目標 3 次）。
              </li>
            </ul>
          </div>

          <div className="guide-note-item">
            <h3>2. 人數非線性增加與舊版 19 層收斂邊界</h3>
            <ul>
              <li>
                <strong>每多 1 人需求約增 1.7 位正職</strong>：因每週需求人次為 <code>17N − 1</code>，而一位正職每週最多供給 10 個班，擴大門診規模時所需人力並非 1:1 線性增加。
              </li>
              <li>
                <strong>舊版求解收斂邊界（L18–L19）</strong>：對外保證達標區在自動化測試中已穩定證明前 17 層最優（涵蓋單節公平、工時達成率公平、晚班、雙向 AC、早班與 BC／AB 每週極差）；第 18 層（其餘班型多週平方離散總和）與第 19 層（全體月單節總和）為舊版單執行緒求解器已知瓶頸，不影響合規性與週目標達標。
              </li>
              <li>
                <strong>未納入兒童班等額外獨立職務</strong>：上表僅以單一主要職務（如骨科）估算；若診所另有兒童班等獨立開班職務，所需正職與兼職人力須另外加上對應班數（現行 <code>N = 3／5 位＋兒童 4 固定班</code> 已獨立納入對外保證認證區）。
              </li>
            </ul>
          </div>
        </div>
      </section>
    </article>
  );
}
