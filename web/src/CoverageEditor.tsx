import {useEffect, useState} from "react";

type Field<Key extends string> = {key: Key; label: string};
type Entry<Key extends string> = {key: string; label: string; counts: Record<Key, number>};

function Count({label, value, onChange}: {label: string; value?: number; onChange: (n: number) => void}) {
  const [text, setText] = useState(value === undefined || Number.isNaN(value) ? "" : String(value));
  useEffect(() => {
    setText(previous => {
      if (value === undefined) return "";
      if (Number.isNaN(value)) return /^\d+$/.test(previous) && Number.isSafeInteger(Number(previous)) ? "" : previous;
      return /^\d+$/.test(previous) && Number(previous) === value ? previous : String(value);
    });
  }, [value]);
  const invalid = Number.isNaN(value);
  return (
    <label className="count-field">
      <span>{label}</span>
      <input
        type="text"
        inputMode="numeric"
        aria-invalid={invalid || undefined}
        placeholder={value === undefined ? "各班不同" : undefined}
        value={text}
        onChange={event => {
          const next = event.target.value;
          const parsed = Number(next);
          setText(next);
          onChange(/^\d+$/.test(next) && Number.isSafeInteger(parsed) ? parsed : Number.NaN);
        }}
      />
      {invalid && <small role="alert">請輸入非負整數</small>}
    </label>
  );
}

export function CoverageEditor<Key extends string>({
  entries,
  fields,
  bulkFields = fields,
  onChange,
}: {
  entries: Entry<Key>[];
  fields: readonly Field<Key>[];
  bulkFields?: readonly Field<Key>[];
  onChange: (field: Key, value: number, entryKey?: string) => void;
}) {
  const [selection, setSelection] = useState("");
  const selected = entries.find(entry => entry.key === selection) ?? entries[0];
  if (!selected) return null;

  return (
    <fieldset className="coverage-bulk">
      <legend>每班人力需求</legend>
      <div role="group" aria-label="套用所有已選時段">
        <p>變更會套用到目前已選的所有時段。</p>
        {bulkFields.map(({key, label}) => {
          const first = entries[0].counts[key];
          const value = entries.every(entry => Object.is(entry.counts[key], first)) ? first : undefined;
          return <Count key={key} label={label} value={value} onChange={n => onChange(key, n)} />;
        })}
      </div>
      <details className="coverage-details">
        <summary>設定個別班次</summary>
        <label>
          星期與班別{" "}
          <select value={selected.key} onChange={event => setSelection(event.target.value)}>
            {entries.map(entry => <option key={entry.key} value={entry.key}>{entry.label}</option>)}
          </select>
        </label>
        <fieldset key={selected.key}>
          <legend>{selected.label}</legend>
          {fields.map(({key, label}) => (
            <Count key={key} label={label} value={selected.counts[key]} onChange={n => onChange(key, n, selected.key)} />
          ))}
        </fieldset>
      </details>
    </fieldset>
  );
}
