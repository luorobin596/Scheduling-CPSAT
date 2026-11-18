type Policy = {applicableWeekdays:number[],acTarget:number,otherLateTarget:number,earlyTarget:number};
const days = ["週日","週一","週二","週三","週四","週五","週六"];
export function ModeSettings({policy,change}:{policy:Policy,change:(v:Policy)=>void}) {
  return <fieldset><legend>排班模式與週目標</legend>
    <label>排班模式 <select defaultValue="COMFORT"><option value="COMFORT">舒適公平型</option>
      <option value="HOURS_TARGET" disabled>時數達標型（尚未開放）</option></select></label>
    <fieldset><legend>週目標適用星期</legend>{days.map((d,i)=><label key={d}>
      <input type="checkbox" checked={policy.applicableWeekdays.includes(i)} onChange={e=>
        change({...policy,applicableWeekdays:e.target.checked?[...policy.applicableWeekdays,i]:
          policy.applicableWeekdays.filter(day=>day!==i)})}/>{d}</label>)}</fieldset>
    {(["acTarget","otherLateTarget","earlyTarget"] as const).map((field,i)=><label key={field}>
      {["AC 週目標","其他晚班週目標","早班週目標"][i]} <input type="number" min="0" step="1"
        value={Number.isNaN(policy[field])?"":policy[field]} onChange={e=>change({...policy,[field]:e.target.valueAsNumber})}/></label>)}
    <p>含 AC 的總晚班目標：{policy.acTarget+policy.otherLateTarget}</p>
  </fieldset>;
}
export type {Policy};
