# 驗收診所本機完整月流程

## Why

局部測試無法證明診所實際月份可由設定一路追溯到讀回的班表與附件。

## What Changes

T24。先以人工資料演練完整流程及中斷復原，再以核准實際資料執行診所驗收並保存逐項證據。

前置交付為 deliver-selected-report 及其全部前置，另需診所核准的實際月份資料。

## Capabilities

### New Capabilities

本次沿用現有能力。

### Modified Capabilities

- `clinic-acceptance-profile` 的「當月輸入與展示選值」補入「用同一個診所月份追溯設定到寄送附件」驗收情境。
- `comfort-scheduling` 的 `CPF-REQ-024`、`CPF-REQ-025`、`CPF-REQ-026` 補入適用星期系統預排休回補不得超過模式週目標上限之硬護欄，以及同工時優先縮減週目標缺口之排序規則（對話核准方案 A）。

## Impact

沿用本機瀏覽器入口、SQLite、後端、PDF 及受控郵件替身，跨層核對已串接的交付。
