import {useState} from "react";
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
          change({
            ...config,
            staff: [
              ...config.staff,
              {
                staffId: crypto.randomUUID(),
                name: name.trim(),
                employeeNumber: null,
                employmentType: "FT",
                roleIds: [],
                availableWeekly: [],
              },
            ],
          });
          setName("");
        }}
      >
        新增員工
      </button>
      {config.staff.map(s => (
        <fieldset key={s.staffId}>
          <legend>{s.name}</legend>
          <p>{s.employeeNumber ? "編號 " + s.employeeNumber : "儲存後配發編號"}</p>
          <label>
            姓名 <input value={s.name} onChange={e => updateStaff(s.staffId, {name: e.target.value})} />
          </label>
          <label>
            正兼職別{" "}
            <select
              value={s.employmentType}
              onChange={e => updateStaff(s.staffId, {employmentType: e.target.value as StaffMember["employmentType"]})}
            >
              <option value="FT">正職</option>
              <option value="PT">兼職</option>
            </select>
          </label>
          <button type="button" onClick={() => removeStaff(s)}>
            刪除員工
          </button>
          <fieldset>
            <legend>可執行職務</legend>
            {config.roles.map(r => (
              <label key={r.roleId}>
                <input
                  type="checkbox"
                  checked={s.roleIds.includes(r.roleId)}
                  onChange={e =>
                    updateStaff(s.staffId, {
                      roleIds: e.target.checked ? [...s.roleIds, r.roleId] : s.roleIds.filter(id => id !== r.roleId),
                    })
                  }
                />
                {r.name}
              </label>
            ))}
          </fieldset>
          <fieldset>
            <legend>常態可排時段</legend>
            <label>
              <input
                type="checkbox"
                checked={
                  config.calendar.weeklyOpen.some(w => w.shiftIds.length > 0) &&
                  config.calendar.weeklyOpen.every(w =>
                    w.shiftIds.every(id => isCellOpen(s.availableWeekly, w.weekday, id)),
                  )
                }
                onChange={e =>
                  updateStaff(s.staffId, {
                    availableWeekly: e.target.checked ? structuredClone(config.calendar.weeklyOpen) : [],
                  })
                }
              />
              全選常態時段
            </label>
            {config.calendar.weeklyOpen.map(w => (
              <div key={w.weekday}>
                {w.shiftIds.map(id => (
                  <label key={id}>
                    <input
                      type="checkbox"
                      checked={isCellOpen(s.availableWeekly, w.weekday, id)}
                      onChange={e => {
                        const ids = new Set(s.availableWeekly.find(a => a.weekday === w.weekday)?.shiftIds);
                        if (e.target.checked) ids.add(id);
                        else ids.delete(id);
                        updateStaff(s.staffId, {
                          availableWeekly: [
                            ...s.availableWeekly.filter(a => a.weekday !== w.weekday),
                            {weekday: w.weekday, shiftIds: [...ids]},
                          ],
                        });
                      }}
                    />
                    {DAYS[w.weekday]} {shiftName(id)}
                  </label>
                ))}
              </div>
            ))}
          </fieldset>
        </fieldset>
      ))}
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
