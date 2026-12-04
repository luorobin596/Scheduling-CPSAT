## ADDED Requirements

### Requirement: 回補範圍的設定與版本

設定的 `roleBindings.extraRoleIds` 省略或為 `null` 時，系統 SHALL 在保存版本時計算該版所有職務 ID 作為有效回補範圍。明示清單指定允許的職務 ID，空清單表示未指定任何可回補職務。既有工作和班表繼續使用原版的有效政策。

#### Scenario: 依啟用職務保存預設範圍

- **WHEN** 管理者在回補範圍採預設模式時新增一個職務並保存
- **THEN** 新增職務列入新版本的有效回補範圍，前一版可查回其原始範圍。
