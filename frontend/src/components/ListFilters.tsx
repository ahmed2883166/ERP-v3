import { useEffect, useState } from "react";
import { fmtDateDMY } from "../dates";

export interface StatusOption {
  value: string;
  label: string;
}

interface ListFiltersProps {
  search: string;
  onSearchChange: (value: string) => void;
  searchPlaceholder?: string;
  statusOptions?: StatusOption[];
  status?: string;
  onStatusChange?: (value: string) => void;
  showDates?: boolean;
  dateFrom?: string;
  dateTo?: string;
  onDateFromChange?: (value: string) => void;
  onDateToChange?: (value: string) => void;
  count?: number | null;
  onClear?: () => void;
}

/** شريط بحث + فلاتر موحّد لقوائم البرنامج (بحث، شارات حالة، نطاق تاريخ، عدّاد نتائج). */
export function ListFilters(props: ListFiltersProps) {
  const {
    search,
    onSearchChange,
    searchPlaceholder = "ابحث…",
    statusOptions,
    status = "",
    onStatusChange,
    showDates,
    dateFrom = "",
    dateTo = "",
    onDateFromChange,
    onDateToChange,
    count,
    onClear,
  } = props;
  const hasActiveFilter =
    search !== "" || status !== "" || dateFrom !== "" || dateTo !== "";
  return (
    <div style={{ marginBottom: "0.75rem" }}>
      <div
        style={{
          display: "flex",
          gap: "0.5rem",
          flexWrap: "wrap",
          alignItems: "center",
        }}
      >
        <input
          type="search"
          value={search}
          onChange={(e) => onSearchChange(e.target.value)}
          placeholder={searchPlaceholder}
          style={{ flex: "1 1 220px", minWidth: "180px" }}
        />
        {showDates && (
          <>
            <label style={{ display: "flex", gap: "0.25rem", alignItems: "center" }}>
              من
              <input
                type="date"
                value={dateFrom}
                onChange={(e) => onDateFromChange?.(e.target.value)}
              />
            </label>
            <label style={{ display: "flex", gap: "0.25rem", alignItems: "center" }}>
              إلى
              <input
                type="date"
                value={dateTo}
                onChange={(e) => onDateToChange?.(e.target.value)}
              />
              {/* المتصفح يعرض خانة التاريخ بصيغة لغته؛ نورّي الصيغة المعتمدة بجوارها. */}
              <span
                className="muted"
                style={{ fontSize: "0.7rem", whiteSpace: "nowrap" }}
                data-testid="date-hint"
              >
                {dateTo ? fmtDateDMY(dateTo) : "dd/mm/yyyy"}
              </span>
            </label>
          </>
        )}
        {hasActiveFilter && onClear && (
          <button type="button" className="btn btn-sm btn-outline-secondary" onClick={onClear}>
            مسح الفلاتر
          </button>
        )}
        {count !== undefined && count !== null && (
          <span style={{ color: "var(--muted)" }}>عدد النتائج: {count}</span>
        )}
      </div>
      {statusOptions && statusOptions.length > 0 && onStatusChange && (
        <div
          style={{
            display: "flex",
            gap: "0.5rem",
            flexWrap: "wrap",
            marginTop: "0.5rem",
          }}
        >
          {[{ value: "", label: "الكل" }, ...statusOptions].map((chip) => (
            <button
              key={chip.value || "all"}
              type="button"
              className={
                status === chip.value
                  ? "btn btn-sm btn-primary"
                  : "btn btn-sm btn-outline-secondary"
              }
              onClick={() => onStatusChange(chip.value)}
            >
              {chip.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** قيمة متأخرة (debounced) للبحث — حتى لا نضرب السيرفر مع كل حرف. */
export function useDebouncedValue<T>(value: T, delayMs = 400): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(value), delayMs);
    return () => clearTimeout(t);
  }, [value, delayMs]);
  return debounced;
}
