// قائمة اختيار موظفين بالأسماء — واحدة لكل الشاشات التي تختار موظفين.
// كل موظف في سطر (الاسم · الكود · نوع العقد)، بحث وعدّاد «المحدد / الإجمالي»
// وتحديد/إلغاء الكل، ومنطقة تمرير ثابتة حتى لا يطول الفورم مهما زاد العدد.
// المربعات ١٧px — المقاس المعتمد في الشاشات (قرار أحمد).
import { useState } from "react";
import type { Employee } from "../api";
import { Button } from "./Button";

export function EmployeeChecklist({
  title,
  noun,
  options,
  selected,
  onChange,
  contractLabel,
}: {
  title: string;
  noun: string;
  options: Employee[];
  selected: number[];
  onChange: (ids: number[]) => void;
  contractLabel: (code?: string) => string;
}) {
  const [query, setQuery] = useState("");
  const needle = query.trim();
  const visible = needle
    ? options.filter((emp) => emp.full_name_ar.includes(needle) || emp.code.includes(needle))
    : options;
  const toggle = (id: number) =>
    onChange(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id]);
  return (
    <div className="field" style={{ gridColumn: "1 / -1" }}>
      <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
        <span>{title}</span>
        <input
          className="form-control"
          style={{ maxWidth: "16rem" }}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="ابحث بالاسم أو الكود…"
        />
        {/* رقم بجوار كلمته: «0 / 28» في سطر عربي يُقلب ترتيبه فيُقرأ مقلوبًا. */}
        <span className="small muted">{noun}: {selected.length}</span>
        <span className="small muted">من إجمالي {options.length}</span>
        <Button variant="outline-secondary" size="sm" type="button" onClick={() => onChange(visible.map((emp) => emp.id))}>
          تحديد الكل
        </Button>
        <Button variant="outline-secondary" size="sm" type="button" onClick={() => onChange([])}>
          إلغاء الكل
        </Button>
      </div>
      <div
        style={{
          maxHeight: "15rem",
          overflowY: "auto",
          border: "1px solid var(--border)",
          borderRadius: "var(--radius-sm)",
          padding: "0.5rem 0.65rem",
          marginTop: "0.35rem",
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill, minmax(19rem, 1fr))",
          gap: "0.2rem 1rem",
        }}
      >
        {options.length === 0 ? (
          <span className="small muted">لا موظفين نشطين.</span>
        ) : visible.length === 0 ? (
          <span className="small muted">لا موظفين مطابقين للبحث.</span>
        ) : (
          visible.map((emp) => (
            <label
              key={emp.id}
              style={{ display: "flex", alignItems: "center", gap: "0.45rem", whiteSpace: "nowrap", padding: "0.1rem 0" }}
            >
              <input
                type="checkbox"
                style={{ width: 17, height: 17 }}
                checked={selected.includes(emp.id)}
                onChange={() => toggle(emp.id)}
              />
              <span>{emp.full_name_ar}</span>
              <span className="small muted">{emp.code} · {contractLabel(emp.contract_type)}</span>
            </label>
          ))
        )}
      </div>
    </div>
  );
}
