# Design

## Context

前置變更 submit-month-settings 提供有效 configurationId，persist-run-versions 提供工作、輸入快照、檢查點及結果交易。此次銜接 T10 的缺漏確認與 T18 的執行服務。先前瀏覽器已會定位排休衝突，建立／查詢工作與重啟復原尚待接通。

## Goals / Non-Goals

管理者可依既有設定選擇確認或返回補填，受理後可查詢求解階段、證明範圍與發布狀態。月份班表的表格、歷史頁、報告及寄送由後續交付負責。

## Decisions

- 依 D-API-08 的接口提案，POST /api/runs 只引用已保存 configurationId。缺未填確認時回 409、月份及完整名單，不建立工作；確認後以相同設定 ID、實際未填 ID 集及新意圖重送。服務重比名單，原意圖網路重試沿用 key。HOURS_TARGET 回 422。
- 受理後回 202、runId、jobState、statusUrl。獨立 spawn 行程只收序列化輸入、回報進度，由應用層依建立時間條件認領及保存；每次發布以獨立驗證為前置。GET /api/runs/{runId} 回報階段、耗時、證明前綴、停止原因與可用快照，畫面於終態停止查詢。
- 啟動後恢復 QUEUED，前次 RUNNING 標 INTERRUPTED，保留正常檢查點供診斷；主程序存活但工作行程失敗時記錄 FAILED。工作狀態與求解 outcome 分別呈現，逾時未取得解與證明無解分開。

## Risks / Trade-offs

單機一個工作行程方便測試重啟與認領。以固定人工月份、短案例及可注入的中斷點檢驗同一 key 重試、兩個待處理工作、離開再查及檢查點發布界線；使用真實月求解入口另驗證一份合法結果，不以模擬進度當作求解證據。
