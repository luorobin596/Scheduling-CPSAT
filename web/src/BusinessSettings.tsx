import {useState} from "react";

type Shift = {shiftId: string, name: string, startTime: string, endTime: string, paidMinutes: number};
type Row = {weekday: number, shiftIds: string[]};
export type Business = {
  shifts: Shift[],
  calendar: {timezone: string, closedWeekdays: number[], weeklyOpen: Row[]},
};

export function hoursToMinutes(value: string): number | null {
  if (!/^\d+(\.\d+)?$/.test(value)) return null;
  const [whole, fraction = ""] = value.split(".");
  const scale = 10n ** BigInt(fraction.length);
  const numerator = BigInt(whole + fraction) * 60n;
  if (numerator % scale !== 0n || numerator / scale > BigInt(Number.MAX_SAFE_INTEGER)) return null;
  return Number(numerator / scale);
}

function clockMinutes(time: string) {
  if (!time) return NaN;
  const [h, m] = time.split(":").map(Number);
  return h * 60 + m;
}

export function businessError(business: Business) {
  for (const shift of business.shifts) {
    if (!shift.startTime || !shift.endTime) return shift.name + "：請填寫起訖時間";
    if (shift.startTime >= shift.endTime) return shift.name + "：結束須晚於開始，第一版不支援跨午夜";
    if (shift.paidMinutes < 0) return shift.name + "：計薪時數須精確換算為整分鐘";
  }
  return "";
}

const days = ["週日","週一","週二","週三","週四","週五","週六"];

export function BusinessSettings({business, change}: {business: Business, change: (next: Business) => void}) {
  const [name, setName] = useState("");
  const [paidText, setPaidText] = useState<Record<string,string>>({});
  const {calendar, shifts} = business;

  function update(shift: Shift, fields: Partial<Shift>) {
    change({...business, shifts: shifts.map(s => s.shiftId === shift.shiftId ? {...s, ...fields} : s)});
  }
  function time(shift: Shift, fields: Partial<Shift>) {
    const next = {...shift, ...fields};
    const duration = clockMinutes(next.endTime) - clockMinutes(next.startTime);
    if (duration > 0 && paidText[shift.shiftId] === undefined &&
        (shift.paidMinutes === clockMinutes(shift.endTime) - clockMinutes(shift.startTime) || !shift.endTime || !shift.startTime))
      fields.paidMinutes = duration;
    update(shift, fields);
  }
  function toggle(day: number, id: string, checked: boolean) {
    const rows = calendar.weeklyOpen.filter(r => r.weekday !== day);
    const ids = new Set(calendar.weeklyOpen.find(r => r.weekday === day)?.shiftIds);
    if (checked) ids.add(id); else ids.delete(id);
    if (ids.size) rows.push({weekday:day, shiftIds:[...ids]});
    change({...business, calendar:{...calendar, weeklyOpen:rows.sort((a,b) => a.weekday-b.weekday)}});
  }
  return <section aria-label="班別及每週營業">
    <h2>班別與計薪</h2>
    <label>新增班別名稱 <input value={name} onChange={e => setName(e.target.value)}/></label>
    <button type="button" disabled={!name.trim()} onClick={() => {
      change({...business, shifts:[...shifts, {shiftId:crypto.randomUUID(), name:name.trim(),
        startTime:"", endTime:"", paidMinutes:0}]}); setName("");
    }}>新增班別</button>
    {shifts.map(s => <fieldset key={s.shiftId}><legend>{s.name}</legend>
      <label>開始時間 <input type="time" value={s.startTime} onChange={e => time(s,{startTime:e.target.value})}/></label>
      <label>結束時間 <input type="time" value={s.endTime} onChange={e => time(s,{endTime:e.target.value})}/></label>
      <label>計薪時數 <input inputMode="decimal" value={paidText[s.shiftId] ?? String(s.paidMinutes/60)}
        onChange={e => {setPaidText({...paidText,[s.shiftId]:e.target.value});
          update(s,{paidMinutes:hoursToMinutes(e.target.value) ?? -1});}}/></label>
    </fieldset>)}
    <h2>每週營業模板</h2>
    <table><thead><tr><th>星期</th><th>固定休診</th>{shifts.map(s => <th key={s.shiftId}>{s.name}</th>)}</tr></thead>
      <tbody>{[1,2,3,4,5,6,0].map(day => <tr key={day}><th scope="row">{days[day]}</th><td>
        <input type="checkbox" aria-label={days[day]+"固定休診"} checked={calendar.closedWeekdays.includes(day)}
          onChange={e => {const closed = new Set(calendar.closedWeekdays);
            if (e.target.checked) closed.add(day); else closed.delete(day);
            change({...business, calendar:{...calendar, closedWeekdays:[...closed],
              weeklyOpen:calendar.weeklyOpen.filter(r => !closed.has(r.weekday))}});}}/></td>
        {shifts.map(s => <td key={s.shiftId}><input type="checkbox" aria-label={days[day]+" "+s.name}
          disabled={calendar.closedWeekdays.includes(day)}
          checked={calendar.weeklyOpen.some(r => r.weekday === day && r.shiftIds.includes(s.shiftId))}
          onChange={e => toggle(day,s.shiftId,e.target.checked)}/></td>)}</tr>)}</tbody></table>
  </section>;
}
