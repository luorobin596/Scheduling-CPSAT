import {DAYS, isCellOpen, type Configuration, type StaffMember} from "./configuration";

type Props = {
  config: Configuration;
  person: StaffMember;
  editing: boolean;
  toggleEdit: () => void;
  remove: () => void;
  change: (patch: Partial<StaffMember>) => void;
};

function shortRoleName(name: string) {
  if (name === "骨科") return "骨";
  if (name === "小兒" || name === "兒童") return "兒";
  return name;
}

export function StaffRow({config, person, editing, toggleEdit, remove, change}: Props) {
  const {weeklyOpen} = config.calendar;
  const openCount = weeklyOpen.reduce((count, row) => count + row.shiftIds.length, 0);
  const availableCount = person.availableWeekly.reduce((count, row) => count + row.shiftIds.length, 0);
  const allAvailable = openCount > 0 && availableCount === openCount;
  const roleNames = config.roles.filter(role => person.roleIds.includes(role.roleId)).map(role => role.name);
  const editorId = `staff-editor-${person.staffId}`;

  function changeAvailability(weekday: number, shiftId: string, checked: boolean) {
    const shiftIds = new Set(person.availableWeekly.find(row => row.weekday === weekday)?.shiftIds);
    if (checked) shiftIds.add(shiftId);
    else shiftIds.delete(shiftId);
    change({
      availableWeekly: [
        ...person.availableWeekly.filter(row => row.weekday !== weekday),
        {weekday, shiftIds: [...shiftIds]},
      ],
    });
  }

  return (
    <>
      <tr>
        <td>{person.employeeNumber ?? "待配發"}</td>
        <th scope="row">{person.name}</th>
        <td>{person.employmentType === "FT" ? "全職" : "兼職（既有）"}</td>
        <td title={roleNames.join("、")}>{roleNames.map(shortRoleName).join("、") || "—"}</td>
        <td>{allAvailable ? "全部營業時段" : `${availableCount} 個時段`}</td>
        <td>
          <div className="staff-actions">
            <button
              type="button"
              className="staff-icon-button"
              title="編輯員工"
              aria-label={`編輯員工 ${person.name}`}
              aria-expanded={editing}
              aria-controls={editing ? editorId : undefined}
              onClick={toggleEdit}
            >
              <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                <path d="m14 6 4 4M4 20l4.5-1 11-11a2.8 2.8 0 0 0-4-4l-11 11L4 20Z" />
              </svg>
            </button>
            <button
              type="button"
              className="staff-icon-button staff-remove"
              title="刪除員工"
              aria-label={`刪除員工 ${person.name}`}
              onClick={remove}
            >
              <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                <path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5m4-5v5" />
              </svg>
            </button>
          </div>
        </td>
      </tr>
      {editing && (
        <tr className="staff-edit-row">
          <td colSpan={6}>
            <fieldset id={editorId} className="staff-editor" aria-label={person.name}>
              <label>
                姓名 <input autoFocus value={person.name} onChange={event => change({name: event.target.value})} />
              </label>
              <label>
                正職別{" "}
                <select
                  value={person.employmentType}
                  onChange={event => {
                    if (event.target.value === "FT") change({employmentType: "FT"});
                  }}
                >
                  <option value="FT">全職</option>
                  <option value="THREE_QUARTERS" disabled>3/4 職（未開放）</option>
                  <option value="HALF" disabled>1/2 職（未開放）</option>
                  {person.employmentType === "PT" && <option value="PT" disabled>兼職（既有）</option>}
                </select>
              </label>
              <fieldset>
                <legend>可執行職務</legend>
                {config.roles.map(role => (
                  <label key={role.roleId}>
                    <input
                      type="checkbox"
                      checked={person.roleIds.includes(role.roleId)}
                      onChange={event => change({
                        roleIds: event.target.checked
                          ? [...person.roleIds, role.roleId]
                          : person.roleIds.filter(id => id !== role.roleId),
                      })}
                    />
                    {role.name}
                  </label>
                ))}
              </fieldset>
              {openCount > 0 && (
                <details className="staff-availability">
                  <summary>調整常態可排時段</summary>
                  <fieldset>
                    <legend>常態可排時段</legend>
                    <label>
                      <input
                        type="checkbox"
                        checked={allAvailable}
                        onChange={event => change({availableWeekly: event.target.checked ? weeklyOpen : []})}
                      />
                      全選常態時段
                    </label>
                    {weeklyOpen.map(row => (
                      <div key={row.weekday}>
                        {row.shiftIds.map(id => (
                          <label key={id}>
                            <input
                              type="checkbox"
                              checked={isCellOpen(person.availableWeekly, row.weekday, id)}
                              onChange={event => changeAvailability(row.weekday, id, event.target.checked)}
                            />
                            {DAYS[row.weekday]} {config.shifts.find(shift => shift.shiftId === id)?.name}
                          </label>
                        ))}
                      </div>
                    ))}
                  </fieldset>
                </details>
              )}
            </fieldset>
          </td>
        </tr>
      )}
    </>
  );
}
