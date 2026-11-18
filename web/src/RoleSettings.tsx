import {useState} from "react";
import type {Business} from "./BusinessSettings";

type Weekly = Business["calendar"]["weeklyOpen"];
type Role = {roleId:string, name:string, weeklyOpen:Weekly};
type Bounds = {minimumFullTime:number, targetCount:number, maximumCount:number};
type Requirement = {roleId:string, minimumCount:number, maximumCount:number};
type Slot = Bounds & {weekday:number, shiftId:string, roleId?:string, roleRequirements?:Requirement[]};
type Coverage = {
  countingMode:"SHARED"|"INDEPENDENT", slots:Slot[],
  dailyDistinctMinimums:{weekday:number,roleId:string,minimumCount:number}[],
};
export type Roles = Business & {roles:Role[], coverage:Coverage};

const days = ["週日","週一","週二","週三","週四","週五","週六"];
const emptyCounts = {minimumFullTime:0, targetCount:0, maximumCount:0};
function opened(rows:Weekly, day:number, shift:string) {
  return rows.some(r => r.weekday === day && r.shiftIds.includes(shift));
}

function slotsFor(roles:Role[], open:Weekly, coverage:Coverage): Slot[] {
  return open.flatMap(({weekday,shiftIds}) => shiftIds.flatMap(shiftId => {
    const ids = roles.filter(r => opened(r.weeklyOpen, weekday, shiftId)).map(r => r.roleId);
    const existing = coverage.slots.filter(s => s.weekday === weekday && s.shiftId === shiftId);
    if (coverage.countingMode === "INDEPENDENT")
      return ids.map(roleId => existing.find(s => s.roleId === roleId) ??
        {...emptyCounts,weekday,shiftId,roleId});
    if (!ids.length) return [];
    const prev = existing.find(s => s.roleRequirements);
    return [{...emptyCounts,...prev,weekday,shiftId,roleRequirements:ids.map(roleId =>
      prev?.roleRequirements?.find(r => r.roleId === roleId) ?? {roleId,minimumCount:0,maximumCount:0})}];
  }));
}

function Count({label,value,onChange}:{label:string,value:number,onChange:(n:number)=>void}) {
  return <label>{label}<input type="number" min="0" step="1" value={Number.isNaN(value) ? "" : value}
    onChange={e=>onChange(e.target.valueAsNumber)}/></label>;
}

export function RoleSettings({config,change}:{config:Roles,change:(v:Roles)=>void}) {
  const [name,setName] = useState("");
  const {roles,calendar,coverage,shifts} = config;
  const open = calendar.weeklyOpen;
  function updateRoles(next:Role[]) {
    change({...config,roles:next,coverage:{...coverage,slots:slotsFor(next,open,coverage)}});
  }
  function setWeekly(id:string,rows:Weekly) {
    updateRoles(roles.map(r => r.roleId === id ? {...r, weeklyOpen:rows} : r));
  }
  function changeSlot(index:number,patch:Partial<Slot>) {
    change({...config,coverage:{...coverage,slots:coverage.slots.map((s,i)=>i===index ? {...s,...patch} : s)}});
  }
  const roleName = (id?:string) => roles.find(r=>r.roleId===id)?.name;
  const shiftName = (id:string) => shifts.find(s=>s.shiftId===id)?.name;
  return <section><h2>職務與需求</h2>
    <label>新增職務名稱 <input value={name} onChange={e=>setName(e.target.value)}/></label>
    <button type="button" disabled={!name.trim()} onClick={()=>{
      updateRoles([...roles,{roleId:crypto.randomUUID(),name:name.trim(),weeklyOpen:[]}]); setName("");
    }}>新增職務</button>
    {roles.map(r=><fieldset key={r.roleId}><legend>{r.name}</legend>
      <label><input type="checkbox" aria-label={r.name+" 全選營業時段"}
        checked={open.some(w=>w.shiftIds.length>0) && open.every(w=>w.shiftIds.every(s=>opened(r.weeklyOpen,w.weekday,s)))}
        onChange={e=>setWeekly(r.roleId,e.target.checked ? structuredClone(open) : [])}/>全選營業時段</label>
      {open.map(w=><div key={w.weekday}>{days[w.weekday]} {w.shiftIds.map(id=><label key={id}>
        <input type="checkbox" aria-label={[r.name,days[w.weekday],shiftName(id)].join(" ")}
          checked={opened(r.weeklyOpen,w.weekday,id)} onChange={e=>{
            const ids = new Set(r.weeklyOpen.find(row=>row.weekday===w.weekday)?.shiftIds);
            if(e.target.checked) ids.add(id); else ids.delete(id);
            setWeekly(r.roleId,[...r.weeklyOpen.filter(row=>row.weekday!==w.weekday),{weekday:w.weekday,shiftIds:[...ids]}]);
          }}/>{shiftName(id)}</label>)}</div>)}
    </fieldset>)}
    {roles.length>1 && <label>需求計數方式 <select value={coverage.countingMode} onChange={e=>{
      if(coverage.slots.some(s=>s.targetCount || s.minimumFullTime || s.maximumCount || s.roleRequirements?.some(r=>r.minimumCount||r.maximumCount)) &&
        !confirm("切換計數方式會重設各時段需求，繼續嗎？")) return;
      const next:Coverage = {...coverage,countingMode:e.target.value as Coverage["countingMode"],slots:[]};
      change({...config,coverage:{...next,slots:slotsFor(roles,open,next)}});
    }}><option value="INDEPENDENT">各職務獨立計數</option><option value="SHARED">同時段共用人數</option></select></label>}
    {coverage.slots.map((s,i)=><fieldset key={[s.weekday,s.shiftId,s.roleId].join("|")}>
      <legend>{[days[s.weekday],shiftName(s.shiftId),s.roleId? roleName(s.roleId):"共用需求"].join(" ")}</legend>
      <Count label="需求人數" value={s.targetCount} onChange={n=>changeSlot(i,{targetCount:n})}/>
      <Count label="最低正職" value={s.minimumFullTime} onChange={n=>changeSlot(i,{minimumFullTime:n})}/>
      <Count label="人數上限" value={s.maximumCount} onChange={n=>changeSlot(i,{maximumCount:n})}/>
      {s.roleRequirements?.map(r=><div key={r.roleId}>{(["minimumCount","maximumCount"] as const).map(field=>
        <Count key={field} label={roleName(r.roleId)+(field==="minimumCount"?" 最低人數":" 上限")} value={r[field]}
          onChange={n=>changeSlot(i,{roleRequirements:s.roleRequirements?.map(item=>item.roleId===r.roleId?{...item,[field]:n}:item)})}/>)}</div>)}
    </fieldset>)}
    </section>;
}
