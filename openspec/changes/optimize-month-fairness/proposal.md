# 實際月指派的十九順位

## Why

現行精確編碼已通過有限候選測試。完整月模型還需要從逐節職務指派產生個人週目標、計分與證明範圍。

## What Changes

- 以正式月份的合法正常指派求十九分量，依當月與完整週兩種口徑獨立驗證。
- 在同一計時預算內保留最佳已驗證解與證明前綴，十九層均證畢才比較週六配對。

## Capabilities

### New Capabilities

無。

### Modified Capabilities

- `comfort-scheduling` — CPF-REQ-018 補上中途停止時對已證層與未證層的可驗收區別。

本次新增的情境是工程驗收提案。原需求的核准或確認狀態涵蓋既有內容，新增情境隨本 change 審閱。

## Impact

前置 change 為 solve-legal-normal-month，並沿用 T02–03 的窮舉與數值界限證據。T16 將結果交給 apply-month-backfill；涉及 solver.py、scoring.py 及 exact_ratio.py。
