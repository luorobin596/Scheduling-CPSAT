import type {Configuration, RoleBindings} from "./configuration";

export function AdvancedSettings({config, change}: {config: Configuration; change: (next: Configuration) => void}) {
  const {roleBindings, roles} = config;
  const selectedRoles = roleBindings.extraRoleIds;
  const useAllRoles = selectedRoles == null;

  function updateBindings(update: Partial<RoleBindings>) {
    change({...config, roleBindings: {...roleBindings, ...update}});
  }

  return (
    <details id="section-bindings" className="advanced-settings">
      <summary>進階設定</summary>
      <fieldset>
        <legend>允許回補的職務</legend>
        <label>
          回補範圍{" "}
          <select
            value={useAllRoles ? "all" : "custom"}
            onChange={event => updateBindings({
              extraRoleIds: event.target.value === "all" ? null : roles.map(role => role.roleId),
            })}
          >
            <option value="all">所有職務（預設）</option>
            <option value="custom">指定職務</option>
          </select>
        </label>
        {!useAllRoles && roles.map(role => (
          <label key={role.roleId}>
            <input
              type="checkbox"
              checked={selectedRoles.includes(role.roleId)}
              onChange={event => {
                const ids = new Set(selectedRoles);
                if (event.target.checked) ids.add(role.roleId);
                else ids.delete(role.roleId);
                updateBindings({extraRoleIds: [...ids]});
              }}
            />
            {role.name}
          </label>
        ))}
      </fieldset>
      <label>
        週六同分配對職務{" "}
        <select
          value={roleBindings.specialPairRoleId ?? ""}
          onChange={event => updateBindings({specialPairRoleId: event.target.value || null})}
        >
          <option value="">未指定</option>
          {roles.map(role => <option key={role.roleId} value={role.roleId}>{role.name}</option>)}
        </select>
      </label>
    </details>
  );
}
