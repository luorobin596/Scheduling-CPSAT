# 月份輸入與個人容量

## Why

選定月份已能展開日曆，容量與預排休也各有案例。正式月求解需要讓同一次計算使用相同的個人意願、週邊界與實際預排休依據。

## What Changes

- 建立可在記憶體驗收的月份輸入，包含常態展開、月內標記、原始意願、指定班及欄位衝突。
- 對每位正職計算制度容量、額度、已排休與整日不足，提供合法預排休候選及其來源。

## Capabilities

### New Capabilities

無。

### Modified Capabilities

- `comfort-scheduling` — CPF-REQ-016 增列月末在週中的月份與特殊休診並存的驗收，確認補週資料與月內容量相符。

## Impact

無前置 change。承接 T04、T10–13 現有契約、月休與容量證據。交付給 solve-legal-normal-month 使用；涉及 calendar.py、rest.py 與有效政策。
