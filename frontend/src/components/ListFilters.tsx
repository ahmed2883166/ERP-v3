import { useEffect, useState } from "react";
import { DateInput } from "./DateInput";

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
              <DateInput
                className="date-input-compact"
                value={dateFrom}
                onChange={(value) => onDateFromChange?.(value)}
                ariaLabel="من تاريخ"
              />
            </label>
            <label style={{ display: "flex", gap: "0.25rem", alignItems: "center" }}>
              إلى
              <DateInput
                className="date-input-compact"
                value={dateTo}
                onChange={(value) => onDateToChange?.(value)}
                ariaLabel="إلى تاريخ"
              />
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
