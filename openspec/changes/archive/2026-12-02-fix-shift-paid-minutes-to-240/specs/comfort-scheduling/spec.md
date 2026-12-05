# comfort-scheduling Specification（Delta：首版每班固定 240 分鐘輸入範圍註記）

## MODIFIED Requirements

### Requirement: CPF-REQ-001 依原始排休計算制度容量

運算核心 SHALL 依有效休假單位從個人正常容量扣除本人排休。首版制度日基準八小時，全天休扣八小時、原始意願只指定一節且其餘全休扣四小時、指定兩節扣零。實排工時另依各班計薪值累加（首版輸入契約固定每節為四小時／240 分鐘，運算核心仍保留依 `paid_minutes` 累加之能力以利未來擴充）。營業日若該正職常態完全不可排，對其容量的貢獻為零。
