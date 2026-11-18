import {useState} from "react";
import type {Team} from "./StaffSettings";

type Day = {date:string,kind:"FULL_OFF"|"PARTIAL_OFF",offShiftIds:string[]};
type Request = {staffId:string,submissionState:"SUBMITTED"|"NOT_SUBMITTED",days:Day[]};
export type Monthly = Team & {period:{month:string,closedDates:string[]},requests:Request[]};

export function MonthlyRequests({config,change}:{config:Monthly,change:(c:Monthly)=>void}) {
  const [person,setPerson] = useState("");
  const [date,setDate] = useState("");
  const [closure,setClosure] = useState("");
  const staff = config.staff.find(s=>s.staffId===person);
  const request = config.requests.find(r=>r.staffId===person);
  const day = request?.days.find(d=>d.date===date);
  const weekday = date ? new Date(date+"T12:00:00Z").getUTCDay() : -1;
  const open = config.period.closedDates.includes(date) ? [] :
    config.calendar.weeklyOpen.find(w=>w.weekday===weekday)?.shiftIds ?? [];
  const valid = date.slice(0,7)===config.period.month && open.length>0;
  const required = day?.kind==="PARTIAL_OFF" ? open.filter(id=>!day.offShiftIds.includes(id)) : [];
  const names = (ids:string[])=>ids.map(id=>config.shifts.find(s=>s.shiftId===id)?.name).join("、");
  const conflict = required.filter(id=>!staff?.availableWeekly.some(w=>w.weekday===weekday && w.shiftIds.includes(id)));
  function record(days:Day[],submitted:boolean) {
    change({...config,requests:[...config.requests.filter(r=>r.staffId!==person),
      {staffId:person,submissionState:submitted?"SUBMITTED":"NOT_SUBMITTED",days}]});
  }
  function setDay(value?:Day) {
    const remaining = request?.days.filter(d=>d.date!==date) ?? [];
    record(value ? [...remaining,value] : remaining,true);
  }
  return <section><h2>每月排休</h2>
    <fieldset><legend>特殊全院休診</legend>
      <label>特殊休診日期 <input type="date" value={closure} onChange={e=>setClosure(e.target.value)}/></label>
      <button type="button" disabled={closure.slice(0,7)!==config.period.month || config.period.closedDates.includes(closure)}
        onClick={()=>change({...config,period:{...config.period,closedDates:[...config.period.closedDates,closure].sort()}})}>加入休診日</button>
      {config.period.closedDates.map(d=><p key={d}>{d} <button type="button" onClick={()=>change({...config,period:{
        ...config.period,closedDates:config.period.closedDates.filter(v=>v!==d)}})}>移除休診日</button></p>)}
    </fieldset>
    <fieldset><legend>個人月排休</legend>
      <label>選擇員工 <select value={person} onChange={e=>setPerson(e.target.value)}><option value="">選擇人員</option>
        {config.staff.map(s=><option key={s.staffId} value={s.staffId}>{s.name}</option>)}</select></label>
      {staff && <>
        <label><input type="checkbox" checked={request?.submissionState==="SUBMITTED"} disabled={!!request?.days.length}
          onChange={e=>record([],e.target.checked)}/>已提交本月意願</label>
        <label>排休日期 <input type="date" value={date} onChange={e=>setDate(e.target.value)}/></label>
        {valid && <div>
          <label><input type="radio" name="leave" checked={day?.kind==="FULL_OFF"}
            onChange={()=>setDay({date,kind:"FULL_OFF",offShiftIds:[]})}/>全天排休</label>
          <label><input type="radio" name="leave" checked={day?.kind==="PARTIAL_OFF"} disabled={open.length<2}
            onChange={()=>setDay({date,kind:"PARTIAL_OFF",offShiftIds:[]})}/>部分排休</label>
          {day?.kind==="PARTIAL_OFF" && open.map(id=><label key={id}><input type="checkbox" checked={day.offShiftIds.includes(id)}
            onChange={e=>setDay({...day,offShiftIds:e.target.checked?[...day.offShiftIds,id]:day.offShiftIds.filter(v=>v!==id)})}/>
            休 {names([id])}</label>)}
          <p>{day?.kind==="FULL_OFF"?"全天休假":required.length?"指定上班："+names(required):"由系統安排"}</p>
          {!!conflict.length && <p role="alert">超出常態時段：{names(conflict)}</p>}
          <button type="button" disabled={!day} onClick={()=>setDay()}>清除此日</button>
        </div>}
        {date && !valid && <p>此日期不在本月營業範圍</p>}
      </>}
    </fieldset>
  </section>;
}
