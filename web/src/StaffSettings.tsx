import {useEffect, useRef, useState} from "react";
import {StaffRow} from "./StaffRow";
import {
  DAYS,
  WEEKDAY_ORDER,
  chronologicalShifts,
  isCellOpen,
  isFixedRowComplete,
  normalizeWeekly,
  staffReferences,
  type Configuration,
  type FixedDraftRow,
  type StaffMember,
} from "./configuration";

export type Team = Configuration;

export function StaffSettings({
  config,
  fixedRows,
  change,
  onFixedRowsChange,
}: {
  config: Configuration;
  fixedRows: FixedDraftRow[];
  change: (next: Configuration) => void;
  onFixedRowsChange: (nextRows: FixedDraftRow[]) => void;
}) {
  const [name, setName] = useState("");
  const [notice, setNotice] = useState("");
  const [editingStaffId, setEditingStaffId] = useState<string | null>(null);
  const pendingFocusRowId = useRef<string | null>(null);
  const roleSelectRefs = useRef<Map<string, HTMLSelectElement>>(new Map());

  useEffect(() => {
    const targetId = pendingFocusRowId.current;
    if (!targetId) return;
    const select = roleSelectRefs.current.get(targetId);
    if (select) {
      select.focus();
      pendingFocusRowId.current = null;
    }
  }, [fixedRows]);

  const orderedShifts = chronologicalShifts(config.shifts);
  const shiftOrder = new Map(orderedShifts.map((s, idx) => [s.shiftId, idx]));
  const weekdayOrder = new Map<number, number>(WEEKDAY_ORDER.map((d, idx) => [d, idx]));
  const shiftName = (id: string) => config.shifts.find(s => s.shiftId === id)?.name ?? "";
  const roleName = (id: string) => config.roles.find(r => r.roleId === id)?.name ?? "";

  function slotsForRole(roleId: string) {
    const role = config.roles.find(r => r.roleId === roleId);
    if (!role) return [];
    return role.weeklyOpen
      .flatMap(r => r.shiftIds.map(id => ({key: r.weekday + "|" + id, weekday: r.weekday, shiftId: id})))
      .sort((a, b) => {
        const wd = (weekdayOrder.get(a.weekday) ?? a.weekday) - (weekdayOrder.get(b.weekday) ?? b.weekday);
        if (wd !== 0) return wd;
        return (shiftOrder.get(a.shiftId) ?? 99) - (shiftOrder.get(b.shiftId) ?? 99);
      });
  }

  function updateStaff(id: string, patch: Partial<StaffMember>) {
    const current = config.staff.find(s => s.staffId === id);
    if (!current) return;
    const nextPerson: StaffMember = {...current, ...patch};
    if (patch.availableWeekly) {
      nextPerson.availableWeekly = normalizeWeekly(patch.availableWeekly);
    }
    const brokenFixed = config.fixedAssignments.filter(f => {
      if (f.staffId !== id) return false;
      if (nextPerson.employmentType !== "FT") return true;
      if (!nextPerson.roleIds.includes(f.roleId)) return true;
      if (!isCellOpen(nextPerson.availableWeekly, f.weekday, f.shiftId)) return true;
      return false;
    });
    if (brokenFixed.length) {
      const labels = brokenFixed.map(f => `${roleName(f.roleId)} ${DAYS[f.weekday]} ${shiftName(f.shiftId)}`);
      setNotice(`無法變更「${current.name}」的設定，請先移除以下每週固定班：${labels.join("、")}`);
      return;
    }
    setNotice("");
    change({...config, staff: config.staff.map(s => (s.staffId === id ? nextPerson : s))});
  }

  function removeStaff(person: StaffMember) {
    const refs = staffReferences(config, person.staffId);
    if (refs.length) {
      setNotice(`無法刪除員工「${person.name}」，請先解除以下引用：${refs.join("、")}`);
      return;
    }
    setNotice("");
    if (editingStaffId === person.staffId) setEditingStaffId(null);
    change({
      ...config,
      staff: config.staff.filter(s => s.staffId !== person.staffId),
      requests: config.requests.filter(r => r.staffId !== person.staffId),
    });
  }

  function addFixedRow() {
    setNotice("");
    const templateId = crypto.randomUUID();
    pendingFocusRowId.current = templateId;
    onFixedRowsChange([
      ...fixedRows,
      {
        templateId,
        roleId: "",
        weekday: null,
        shiftId: "",
        staffId: "",
        allowSubstitution: true,
      },
    ]);
  }

  function updateFixedRow(templateId: string, updater: (row: FixedDraftRow) => FixedDraftRow) {
    setNotice("");
    onFixedRowsChange(fixedRows.map(row => (row.templateId === templateId ? updater(row) : row)));
  }

  function removeFixedRow(templateId: string) {
    setNotice("");
    onFixedRowsChange(fixedRows.filter(row => row.templateId !== templateId));
  }

  const completeKeyCounts = new Map<string, number>();
  for (const row of fixedRows) {
    if (isFixedRowComplete(row)) {
      const key = `${row.weekday}|${row.shiftId}|${row.staffId}`;
      completeKeyCounts.set(key, (completeKeyCounts.get(key) ?? 0) + 1);
    }
  }

  return (
    <section id="section-staff" aria-label="員工與固定班">
      <h2>員工與固定班</h2>
      {notice && <p role="alert">{notice}</p>}
      <label>
        新增員工姓名 <input value={name} onChange={e => setName(e.target.value)} />
      </label>
      <button
        type="button"
        disabled={!name.trim()}
        onClick={() => {
          setNotice("");
          const newId = crypto.randomUUID();
          change({
            ...config,
            staff: [
              ...config.staff,
              {
                staffId: newId,
                name: name.trim(),
                employeeNumber: null,
                employmentType: "FT",
                roleIds: [],
                availableWeekly: normalizeWeekly(config.calendar.weeklyOpen),
              },
            ],
          });
          setEditingStaffId(newId);
          setName("");
        }}
      >
        新增員工
      </button>
      {config.staff.length > 0 && (
        <div className="staff-table-wrap">
          <table className="staff-list" aria-label="員工清單">
            <thead>
              <tr>
                <th scope="col">編號</th>
                <th scope="col">姓名</th>
                <th scope="col">正職別</th>
                <th scope="col">職務</th>
                <th scope="col">常態可排時段</th>
                <th scope="col">操作</th>
              </tr>
            </thead>
            <tbody>
              {config.staff.map(person => (
                <StaffRow
                  key={person.staffId}
                  config={config}
                  person={person}
                  editing={editingStaffId === person.staffId}
                  toggleEdit={() => setEditingStaffId(current => (current === person.staffId ? null : person.staffId))}
                  remove={() => removeStaff(person)}
                  change={patch => updateStaff(person.staffId, patch)}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      <fieldset id="section-fixed">
        <legend>每週固定班</legend>
        {fixedRows.length === 0 ? (
          <p className="fixed-empty-hint">
            尚未設定每週固定班。點選下方「+ 新增固定班」逐列填寫，填完後儲存設定即生效。
          </p>
        ) : (
          <ul className="fixed-rows">
            {fixedRows.map((row, idx) => {
              const effectiveRoleId = config.roles.some(r => r.roleId === row.roleId) ? row.roleId : "";
              const slots = slotsForRole(effectiveRoleId);
              const slotValue = row.weekday !== null && row.shiftId ? `${row.weekday}|${row.shiftId}` : "";
              const selectedSlot = slots.find(s => s.key === slotValue);
              const people = config.staff.filter(
                s =>
                  s.roleIds.includes(effectiveRoleId) &&
                  s.employmentType === "FT" &&
                  selectedSlot &&
                  isCellOpen(s.availableWeekly, selectedSlot.weekday, selectedSlot.shiftId),
              );
              const effectiveStaffId = people.some(s => s.staffId === row.staffId) ? row.staffId : "";
              const isDuplicate =
                isFixedRowComplete(row) &&
                (completeKeyCounts.get(`${row.weekday}|${row.shiftId}|${row.staffId}`) ?? 0) > 1;
              return (
                <li key={row.templateId} className="fixed-row">
                  <div className="fixed-row-fields">
                    <label>
                      固定職務{" "}
                      <select
                        ref={el => {
                          if (el) roleSelectRefs.current.set(row.templateId, el);
                          else roleSelectRefs.current.delete(row.templateId);
                        }}
                        value={effectiveRoleId}
                        onChange={e => {
                          const nextRoleId = e.target.value;
                          updateFixedRow(row.templateId, current => ({
                            ...current,
                            roleId: nextRoleId,
                            weekday: null,
                            shiftId: "",
                            staffId: "",
                          }));
                        }}
                      >
                        <option value="">選擇職務</option>
                        {config.roles.map(r => (
                          <option key={r.roleId} value={r.roleId}>
                            {r.name}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      固定時段{" "}
                      <select
                        value={selectedSlot ? selectedSlot.key : ""}
                        disabled={!effectiveRoleId}
                        onChange={e => {
                          const picked = slots.find(s => s.key === e.target.value);
                          updateFixedRow(row.templateId, current => {
                            if (!picked) {
                              return {...current, weekday: null, shiftId: "", staffId: ""};
                            }
                            const keepsStaff = config.staff.some(
                              s =>
                                s.staffId === current.staffId &&
                                s.employmentType === "FT" &&
                                s.roleIds.includes(effectiveRoleId) &&
                                isCellOpen(s.availableWeekly, picked.weekday, picked.shiftId),
                            );
                            return {
                              ...current,
                              weekday: picked.weekday,
                              shiftId: picked.shiftId,
                              staffId: keepsStaff ? current.staffId : "",
                            };
                          });
                        }}
                      >
                        <option value="">選擇時段</option>
                        {slots.map(s => (
                          <option key={s.key} value={s.key}>
                            {DAYS[s.weekday]} {shiftName(s.shiftId)}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      固定人員{" "}
                      <select
                        value={effectiveStaffId}
                        disabled={!selectedSlot}
                        onChange={e => {
                          const nextStaffId = e.target.value;
                          updateFixedRow(row.templateId, current => ({...current, staffId: nextStaffId}));
                        }}
                      >
                        <option value="">選擇人員</option>
                        {people.map(s => (
                          <option key={s.staffId} value={s.staffId}>
                            {s.name}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      <input
                        type="checkbox"
                        checked={row.allowSubstitution}
                        onChange={e => {
                          const checked = e.target.checked;
                          updateFixedRow(row.templateId, current => ({...current, allowSubstitution: checked}));
                        }}
                      />
                      允許代班
                    </label>
                    <button
                      type="button"
                      className="staff-icon-button staff-remove"
                      title={`移除第 ${idx + 1} 列固定班`}
                      aria-label="移除固定班"
                      onClick={() => removeFixedRow(row.templateId)}
                    >
                      <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5m4-5v5" />
                      </svg>
                    </button>
                  </div>
                  {isDuplicate && (
                    <small role="alert" className="fixed-row-error">
                      同一員工不得重複固定於相同時段
                    </small>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        <div className="fixed-actions">
          <button type="button" className="fixed-add-button" onClick={addFixedRow}>
            + 新增固定班
          </button>
        </div>
      </fieldset>
    </section>
  );
}
