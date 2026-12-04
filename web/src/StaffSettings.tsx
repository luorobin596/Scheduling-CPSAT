import {useState} from "react";
import {StaffRow} from "./StaffRow";
import {
  DAYS,
  isCellOpen,
  normalizeWeekly,
  staffReferences,
  type Configuration,
  type StaffMember,
} from "./configuration";

export type Team = Configuration;

export function StaffSettings({
  config,
  change,
}: {
  config: Configuration;
  change: (next: Configuration) => void;
}) {
  const [name, setName] = useState("");
  const [roleId, setRole] = useState("");
  const [slot, setSlot] = useState("");
  const [staffId, setStaff] = useState("");
  const [substitute, setSubstitute] = useState(false);
  const [notice, setNotice] = useState("");
  const [editingStaffId, setEditingStaffId] = useState<string | null>(null);

  const shiftName = (id: string) => config.shifts.find(s => s.shiftId === id)?.name ?? "";
  const roleName = (id: string) => config.roles.find(r => r.roleId === id)?.name ?? "";
  const slots =
    config.roles
      .find(r => r.roleId === roleId)
      ?.weeklyOpen.flatMap(r => r.shiftIds.map(id => ({key: r.weekday + "|" + id, weekday: r.weekday, shiftId: id}))) ??
    [];
  const selected = slots.find(s => s.key === slot);
  const people = config.staff.filter(
    s =>
      s.roleIds.includes(roleId) &&
      s.employmentType === "FT" &&
      selected &&
      isCellOpen(s.availableWeekly, selected.weekday, selected.shiftId),
  );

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
                  toggleEdit={() => setEditingStaffId(current => current === person.staffId ? null : person.staffId)}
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
        <label>
          固定職務{" "}
          <select
            value={roleId}
            onChange={e => {
              setRole(e.target.value);
              setSlot("");
              setStaff("");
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
            value={slot}
            onChange={e => {
              setSlot(e.target.value);
              setStaff("");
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
          <select value={staffId} onChange={e => setStaff(e.target.value)}>
            <option value="">選擇人員</option>
            {people.map(s => (
              <option key={s.staffId} value={s.staffId}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          <input type="checkbox" checked={substitute} onChange={e => setSubstitute(e.target.checked)} />
          允許代班
        </label>
        <button
          type="button"
          disabled={
            !selected ||
            !people.some(s => s.staffId === staffId) ||
            config.fixedAssignments.some(
              f => f.weekday === selected.weekday && f.shiftId === selected.shiftId && f.staffId === staffId,
            )
          }
          onClick={() => {
            if (!selected) return;
            setNotice("");
            change({
              ...config,
              fixedAssignments: [
                ...config.fixedAssignments,
                {
                  templateId: crypto.randomUUID(),
                  roleId,
                  weekday: selected.weekday,
                  shiftId: selected.shiftId,
                  staffId,
                  allowSubstitution: substitute,
                },
              ],
            });
          }}
        >
          加入週模板
        </button>
        <ul>
          {config.fixedAssignments.map(f => (
            <li key={f.templateId}>
              <span>
                {[
                  roleName(f.roleId),
                  DAYS[f.weekday] + " " + shiftName(f.shiftId),
                  config.staff.find(s => s.staffId === f.staffId)?.name,
                  f.allowSubstitution ? "允許代班" : "不代班",
                ].join(" · ")}
              </span>
              <button
                type="button"
                onClick={() => {
                  setNotice("");
                  change({
                    ...config,
                    fixedAssignments: config.fixedAssignments.filter(a => a.templateId !== f.templateId),
                  });
                }}
              >
                移除模板
              </button>
            </li>
          ))}
        </ul>
      </fieldset>
    </section>
  );
}
