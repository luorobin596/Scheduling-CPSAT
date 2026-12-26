# 診所排班系統

排班管理者設定營業時段、職務需求、員工資格與每月排休，由系統產生可檢核的正職月班表。第一版已在本機完成舒適公平型排班、獨立驗證、歷史版本、網頁報告（含瀏覽器列印／另存 PDF）、Google OAuth 登入與分離儲存、帳號永久硬刪除及基礎安全維運防護，最終目標是供多間診所使用的網站。

## 從哪裡開始

| 想了解或修改的內容 | 入口 |
|---|---|
| 系統現在怎麼運作、程式放哪裡、哪些流程還在規劃 | [整體架構圖與目錄樹](ARCHITECTURE.md) |
| 前後端、求解、驗證、儲存與部署的技術要求 | [技術設計](DESIGN.md)、[OpenSpec 移交設計與附件](openspec/changes/archive/2026-11-26-migrate-scheduling-specifications/design.md) |
| 各階段要交付什麼、下一階段依賴什麼 | [開發階段](PLAN.md) |
| 第一版切片相依與需求編號、每項任務的完成證據 | [交付項目與相依](PLAN.md)、[移交前的實作證據](openspec/changes/archive/2026-11-26-migrate-scheduling-specifications/implementation-evidence.md)、[各 change 的任務](openspec/changes/) |
| 排班規則、硬條件與公平性順位 | [舒適公平型](openspec/specs/comfort-scheduling/spec.md)、[時數達標型的待定範圍](openspec/specs/release-scope/spec.md) |
| 操作流程、API 行為、資料欄位與保存規則 | [設定與輸入](openspec/specs/configuration-ui/spec.md)、[班表與報告](openspec/specs/schedule-view/spec.md)、[後端技術規格](openspec/specs/scheduling-service/spec.md)、[資料契約](openspec/specs/schedule-data/spec.md) |
| 帳號認證、安全防護與維運監控 | [使用者認證與帳號刪除](openspec/specs/user-auth/spec.md)、[服務維運與安全](openspec/specs/service-operations/spec.md) |
| 診所實際填值、雲端部署成本與後續版本需求 | [診所輸入參數](docs/clinic-profile.md)、[診所驗收情境](openspec/specs/clinic-acceptance-profile/spec.md)、[雲端部署選型與月成本試算](docs/cloud-deployment-cost.md)、[發布與回滾手冊](docs/release-runbook.md)、[未來開發方向](openspec/specs/release-scope/spec.md) |
| 規格歸屬、提案狀態、舊系統資料如何引用 | [規格撰寫與更新規則](docs/spec-writing.md) |

## 規格與索引維護

- 正式需求及驗收情境位於 [OpenSpec 能力規格](openspec/specs/)；變更經 [changes/](openspec/changes/) 提案、審查及移交。保留原需求編號與核准狀態。決策沿革見[移交覆核](openspec/changes/archive/2026-11-26-migrate-scheduling-specifications/review.md)。
- 診所填值、通用算法及介面行為各有主責文件。跨文件以連結銜接；時數達標型的待定規則需另行確認。歸屬、語義或核准狀態有疑義時，先確認再寫入。
- 模組責任、資料流、執行邊界或主要目錄異動時，同步更新架構圖和目錄樹。目錄內的入口多到需要導覽時，可增設子 `AGENTS.md`，摘要該目錄並連到主要檔案，再從本索引連入。此慣例適用於 `openspec/` 以外的目錄。
