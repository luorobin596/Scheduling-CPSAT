# 診所排班系統

排班管理者設定營業時段、職務需求、員工資格與每月排休，由系統產生可檢核的正職月班表。第一版在本機驗收舒適公平型排班，最終目標是供多間診所使用的網站。目前已可編輯與保存設定，求解元件正在整合；班表、歷史版本與報告是後續交付項目。

## 從哪裡開始

| 想了解或修改的內容 | 入口 |
|---|---|
| 系統現在怎麼運作、程式放哪裡、哪些流程還在規劃 | [整體架構圖與目錄樹](ARCHITECTURE.md) |
| 前後端、求解、驗證、儲存與部署的技術要求 | [技術設計](DESIGN.md) |
| 各階段要交付什麼、下一階段依賴什麼 | [開發階段](PLANS.md) |
| 第一版切片相依與需求編號、每項任務的完成證據 | [切片計畫](tasks/plan.md)、[任務與驗收](tasks/todo.md) |
| 排班規則、硬條件與公平性順位 | [舒適公平型](docs/specs/comfort-solver.md)、[時數達標型的待定範圍](docs/specs/hours-target-solver.md) |
| 操作流程、API 行為、資料欄位與保存規則 | [前端規格](docs/specs/frontend.md)、[後端技術規格](docs/specs/technical-spec.md)、[資料契約](docs/specs/data-contract.md) |
| 診所實際填值、後續版本需求 | [診所輸入參數](docs/specs/clinic-profile.md)、[未來開發方向](docs/future-development.md) |
| 規格歸屬、提案狀態、舊系統資料如何引用 | [規格撰寫與更新規則](docs/spec-writing.md) |

## 規格與索引維護

- 現行需求與驗收案例位於 [docs/specs/](docs/specs/)。[OpenSpec](openspec/config.yaml) 已初始化；新變更放在 [changes/](openspec/changes/)，正式能力規格放在 [specs/](openspec/specs/)。個別能力完成移交時，更新上表指向其主責文件，沿用需求編號與核准狀態。
- 診所填值、通用算法及介面行為各有主責文件。跨文件以連結銜接；時數達標型的待定規則需另行確認。歸屬、語義或核准狀態有疑義時，先確認再寫入。
- 模組責任、資料流、執行邊界或主要目錄異動時，同步更新架構圖和目錄樹。目錄內的入口多到需要導覽時，可增設子 `AGENTS.md`，摘要該目錄並連到主要檔案，再從本索引連入。此慣例適用於 `openspec/` 以外的目錄。
