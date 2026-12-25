# Spec Delta

## ADDED Requirements

### Requirement: FUT-010 伺服器端 PDF 渲染與郵件 PDF 附件（未來選配）

首版與初期雲端網站 SHALL 採前端瀏覽器列印／另存凍結 HTML 報告為 PDF，並以純表格式 HTML 郵件寄送（郵件功能預設開閉依排班服務規格），避免正式容器攜帶無頭 Chromium 與中文字型；若後續商業需求明確要求「由伺服器自動產生並於郵件夾帶 PDF 附件」，再另案以獨立 PDF Worker 或第三方渲染服務導入。

#### Scenario: FUT-010-AC 正式環境零 Chromium 依賴

- **WHEN** 檢視正式執行環境依賴與網站報告流程
- **THEN** 正式依賴不包含 Playwright／Chromium；管理者仍可透過瀏覽器列印／另存 PDF 取得同版中文橫式 PDF。
