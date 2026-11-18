import {useState} from "react";
import type {Roles} from "./RoleSettings";

type Staff = {staffId:string, employeeNumber:number|null, name:string, employmentType:"FT"|"PT",
  roleIds:string[], availableWeekly:Roles["calendar"]["weeklyOpen"]};
type Fixed = {templateId:string, weekday:number, shiftId:string, staffId:string, roleId:string, allowSubstitution:boolean};
export type Team = Roles & {staff:Staff[], fixedAssignments:Fixed[]};
const days = ["週日","週一","週二","週三","週四","週五","週六"];

export function StaffSettings({config,change}:{config:Team,change:(v:Team)=>void}) {
  const [name,setName] = useState("");
  const [roleId,setRole] = useState("");
  const [slot,setSlot] = useState("");
  const [staffId,setStaff] = useState("");
  const [substitute,setSubstitute] = useState(false);
  const shiftName = (id:string) => config.shifts.find(s=>s.shiftId===id)?.name;
  const slots = config.roles.find(r=>r.roleId===roleId)?.weeklyOpen.flatMap(r=>
    r.shiftIds.map(id=>({key:r.weekday+"|"+id,weekday:r.weekday,shiftId:id}))) ?? [];
  const selected = slots.find(s=>s.key===slot);
  const people = config.staff.filter(s=>s.roleIds.includes(roleId) && s.employmentType==="FT" &&
    selected && s.availableWeekly.some(w=>w.weekday===selected.weekday && w.shiftIds.includes(selected.shiftId)));
  function update(id:string, patch:Partial<Staff>) {
    change({...config,staff:config.staff.map(s=>s.staffId===id ? {...s,...patch} : s)});
  }
  return <section><h2>員工與固定班</h2>
    <label>新增員工姓名 <input value={name} onChange={e=>setName(e.target.value)}/></label>
    <button type="button" disabled={!name.trim()} onClick={()=>{
      change({...config,staff:[...config.staff,{staffId:crypto.randomUUID(),name:name.trim(),employeeNumber:null,
        employmentType:"FT",roleIds:[],availableWeekly:[]}]}); setName("");
    }}>新增員工</button>
    {config.staff.map(s=><fieldset key={s.staffId}><legend>{s.name}</legend>
      <p>{s.employeeNumber ? "編號 "+s.employeeNumber : "儲存後配發編號"}</p>
      <label>姓名 <input value={s.name} onChange={e=>update(s.staffId,{name:e.target.value})}/></label>
      <label>正兼職別 <select value={s.employmentType} onChange={e=>update(s.staffId,{employmentType:e.target.value as Staff["employmentType"]})}>
        <option value="FT">正職</option><option value="PT">兼職</option></select></label>
      <fieldset><legend>可執行職務</legend>{config.roles.map(r=><label key={r.roleId}>
        <input type="checkbox" checked={s.roleIds.includes(r.roleId)} onChange={e=>update(s.staffId,{roleIds:e.target.checked?
          [...s.roleIds,r.roleId]:s.roleIds.filter(id=>id!==r.roleId)})}/>{r.name}</label>)}</fieldset>
      <fieldset><legend>常態可排時段</legend>
        <label><input type="checkbox" checked={config.calendar.weeklyOpen.some(w=>w.shiftIds.length>0) &&
          config.calendar.weeklyOpen.every(w=>w.shiftIds.every(id=>s.availableWeekly.some(a=>a.weekday===w.weekday && a.shiftIds.includes(id))))}
          onChange={e=>update(s.staffId,{availableWeekly:e.target.checked?structuredClone(config.calendar.weeklyOpen):[]})}/>全選常態時段</label>
        {config.calendar.weeklyOpen.map(w=><div key={w.weekday}>{w.shiftIds.map(id=><label key={id}>
          <input type="checkbox" checked={s.availableWeekly.some(a=>a.weekday===w.weekday&&a.shiftIds.includes(id))} onChange={e=>{
            const ids=new Set(s.availableWeekly.find(a=>a.weekday===w.weekday)?.shiftIds);
            if(e.target.checked)ids.add(id);else ids.delete(id);
            update(s.staffId,{availableWeekly:[...s.availableWeekly.filter(a=>a.weekday!==w.weekday),{weekday:w.weekday,shiftIds:[...ids]}]});
          }}/>{days[w.weekday]} {shiftName(id)}</label>)}</div>)}
      </fieldset>
    </fieldset>)}
    <fieldset><legend>每週固定班</legend>
      <label>固定職務 <select value={roleId} onChange={e=>{setRole(e.target.value);setSlot("");setStaff("");}}>
        <option value="">選擇職務</option>{config.roles.map(r=><option key={r.roleId} value={r.roleId}>{r.name}</option>)}</select></label>
      <label>固定時段 <select value={slot} onChange={e=>{setSlot(e.target.value);setStaff("");}}>
        <option value="">選擇時段</option>{slots.map(s=><option key={s.key} value={s.key}>{days[s.weekday]} {shiftName(s.shiftId)}</option>)}</select></label>
      <label>固定人員 <select value={staffId} onChange={e=>setStaff(e.target.value)}>
        <option value="">選擇人員</option>{people.map(s=><option key={s.staffId} value={s.staffId}>{s.name}</option>)}</select></label>
      <label><input type="checkbox" checked={substitute} onChange={e=>setSubstitute(e.target.checked)}/>允許代班</label>
      <button type="button" disabled={!selected||!people.some(s=>s.staffId===staffId)||
        config.fixedAssignments.some(f=>f.weekday===selected.weekday&&f.shiftId===selected.shiftId&&f.staffId===staffId)}
        onClick={()=>{if(selected)change({...config,fixedAssignments:[...config.fixedAssignments,{templateId:crypto.randomUUID(),
          roleId,weekday:selected.weekday,shiftId:selected.shiftId,staffId,allowSubstitution:substitute}]});}}>加入週模板</button>
      <ul>{config.fixedAssignments.map(f=><li key={f.templateId}><span>{[
        config.roles.find(r=>r.roleId===f.roleId)?.name,days[f.weekday]+" "+shiftName(f.shiftId),
        config.staff.find(s=>s.staffId===f.staffId)?.name,f.allowSubstitution?"允許代班":"不代班"].join(" · ")}</span>
        <button type="button" onClick={()=>change({...config,fixedAssignments:config.fixedAssignments.filter(a=>a.templateId!==f.templateId)})}>移除模板</button></li>)}</ul>
    </fieldset>
  </section>;
}
