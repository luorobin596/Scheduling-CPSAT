export const SUPPORT_EMAIL =
  (import.meta as ImportMeta & {env?: Record<string, string | undefined>}).env?.VITE_SUPPORT_EMAIL?.trim() ||
  "support@clinic-scheduling.example";

type LegalProps = {
  supportEmail?: string;
};

export function PrivacyPage({supportEmail = SUPPORT_EMAIL}: LegalProps) {
  return (
    <article className="legal-page">
      <h1>隱私權政策</h1>
      <section>
        <h2>1. 收集的資料項目</h2>
        <ul>
          <li>
            <strong>Google 帳號基本識別資訊</strong>：使用 Google 帳號登入時，本系統僅取得並保存 Google 帳號唯一識別碼（<code>sub</code>）、電子郵件信箱、顯示名稱與頭像網址（若有）。
          </li>
          <li>
            <strong>排班業務資料</strong>：您主動輸入並儲存的診所設定參數（營業時段、職務需求、員工姓名或代號與可排資格）、每月休診與排休設定，以及系統產生的歷次月班表與網頁報告快照。
          </li>
        </ul>
      </section>
      <section>
        <h2>2. Cookie、瀏覽器儲存與第三方基礎設施</h2>
        <ul>
          <li>
            <strong>登入工作階段 Cookie</strong>：登入後系統會設定 <code>HttpOnly; SameSite=Lax</code> 之 <code>scheduling_session</code> Cookie（預設有效期間 14 天），僅用於維持登入狀態與身分驗證，不用於追蹤或廣告。
          </li>
          <li>
            <strong>跨分頁狀態同步</strong>：本系統使用瀏覽器 <code>localStorage</code> 同步鍵（不含個資或排班內容），以在您登出或刪除帳號時同步更新其他已開啟之分頁。
          </li>
          <li>
            <strong>第三方託管與錯誤監控</strong>：正式服務可能託管於第三方雲端與資料庫平台；若部署環境啟用 Sentry 錯誤監控，回報前會自動移除 Cookie、認證標頭、查詢字串、請求本文與帳號信箱等識別資料，並關閉區域變數收集。
          </li>
        </ul>
      </section>
      <section>
        <h2>3. 資料用途與第三方揭露</h2>
        <p>
          上述資料僅用於提供您的診所專屬排班設定保存、排班計算、歷次班表檢視與列印功能。本系統不會將您的資料販售、出租或用於廣告用途。
        </p>
      </section>
      <section>
        <h2>4. 未登入訪客模式</h2>
        <p>
          未登入訪客的排班草稿與計算結果僅暫存於該次分頁之瀏覽器 <code>sessionStorage</code> 與伺服器記憶體中，不會寫入資料庫；關閉分頁後即行清除。
        </p>
      </section>
      <section>
        <h2>5. 帳號與資料永久刪除</h2>
        <p>
          登入後可隨時從頁首右上方展開帳號選單，選擇「刪除帳號」並確認。系統將立即於單一交易內永久硬刪除您的帳號紀錄、診所設定、所有月份排休及過去全部排班紀錄與班表。此操作僅刪除本系統資料，不會刪除或影響您的 Google 帳號。
        </p>
      </section>
      <section>
        <h2>6. 聯絡方式</h2>
        <p>
          若對隱私權保護或資料刪除有任何疑問，請聯繫：<a href={`mailto:${supportEmail}`}>{supportEmail}</a>
        </p>
      </section>
    </article>
  );
}

export function TermsPage({supportEmail = SUPPORT_EMAIL}: LegalProps) {
  return (
    <article className="legal-page">
      <h1>服務條款</h1>
      <section>
        <h2>1. 服務性質與使用者責任</h2>
        <p>
          本系統為診所排班輔助工具，依據您設定之營業時段、人力需求、員工資格與排休條件計算候選班表與報告。最終班表仍須由診所管理者依當地勞動法令、合約規範與實際營運需求人工核對確認後實施。
        </p>
      </section>
      <section>
        <h2>2. 帳號安全與合理使用</h2>
        <p>
          使用者應妥善保管自身 Google 帳號，不得利用本系統進行惡意大量請求、未經授權存取或任何危害服務穩定與資安之行為。
        </p>
      </section>
      <section>
        <h2>3. 資料保存與刪除</h2>
        <p>
          已登入帳號之排班資料將於您主動刪除帳號前持續保存。您可隨時於右上角帳號選單永久刪除所有系統資料；一旦確認刪除即無法復原。
        </p>
      </section>
      <section>
        <h2>4. 免責聲明與服務異動</h2>
        <p>
          本系統依現況提供，不保證任何排班輸入皆必定存在可行解，亦不對因輸入設定錯誤、不可抗力或服務維護所導致之間接損失負責。我們保留視需要調整功能與更新本條款之權利。
        </p>
      </section>
      <section>
        <h2>5. 問題回報與聯絡</h2>
        <p>
          如有操作問題或異常回報，請來信：<a href={`mailto:${supportEmail}`}>{supportEmail}</a>
        </p>
      </section>
    </article>
  );
}
