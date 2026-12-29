import { useEffect, useState, type ReactNode } from "react";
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
  /** حالات تظهر في الشيبس الأساسية قبل غيرها (مثل POSTED وREVERSED). */
  primaryStatuses?: string[];
  /** «إخفاء المعكوس»: يخفي المستندات المعكوسة من القائمة. الافتراضي مخفي. */
  hideReversed?: boolean;
  onHideReversedChange?: (value: boolean) => void;
  showDates?: boolean;
  dateFrom?: string;
  dateTo?: string;
  onDateFromChange?: (value: string) => void;
  onDateToChange?: (value: string) => void;
  count?: number | null;
  onClear?: () => void;
  /** عنصر إضافي (زرار/فلتر) يظهر في نفس صف البحث */
  extra?: ReactNode;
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
    primaryStatuses,
    hideReversed = true,
    onHideReversedChange,
    showDates,
    dateFrom = "",
    dateTo = "",
    onDateFromChange,
    onDateToChange,
    count,
    onClear,
    extra,
  } = props;
  const hasActiveFilter =
    search !== "" || status !== "" || dateFrom !== "" || dateTo !== "";
  // انقلاب الفترة يُرفض في الشاشة نفسها (دفعة ٤) بدل إرساله للخادم
  // فيرد ٤٠٠ بلا تفسير ظاهر في القائمة.
  const dateError =
    showDates && dateFrom && dateTo && dateFrom > dateTo
      ? "تاريخ «من» أكبر من تاريخ «إلى» — صحّح الفترة أولًا."
      : null;
  // خمس شيبس كحد أقصى في الصف؛ الباقي في قائمة «المزيد…» فلا يلتف الصف
  // إلى سطر ثانٍ بشيب وحيد.
  const MAX_CHIPS = 5;
  const allChips = [{ value: "", label: "الكل" }, ...(statusOptions ?? [])];
  // حالات أساسية تسبق غيرها: «مرحّلة» و«معكوسة» كانتا تسقطان في «المزيد…»
  // لمجرد طول القائمة، فيظن المستخدم أن الحالة غير موجودة أو أن المستند اختفى.
  const pinned = primaryStatuses ?? [];
  const orderedChips = [
    ...allChips.filter((chip) => chip.value === "" || pinned.includes(chip.value)),
    ...allChips.filter((chip) => chip.value !== "" && !pinned.includes(chip.value)),
  ];
  const primaryChips = orderedChips.slice(0, MAX_CHIPS);
  const overflowChips = orderedChips.slice(MAX_CHIPS);
  const selectedOverflowChip = overflowChips.find((c) => c.value === status);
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
        {dateError && (
          <span className="error-box small" role="alert">
            {dateError}
          </span>
        )}
        {onHideReversedChange && (
          <label style={{ display: "flex", gap: "0.3rem", alignItems: "center", color: "var(--muted)" }}>
            <input
              type="checkbox"
              checked={hideReversed}
              onChange={(e) => onHideReversedChange(e.target.checked)}
            />
            إخفاء المعكوس
          </label>
        )}
        {extra}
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
          {primaryChips.map((chip) => (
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
          {selectedOverflowChip && (
            <button
              type="button"
              className="btn btn-sm btn-primary"
              onClick={() => onStatusChange(selectedOverflowChip.value)}
            >
              {selectedOverflowChip.label}
            </button>
          )}
          {overflowChips.length > 0 && (
            <select
              aria-label="حالات إضافية"
              value={selectedOverflowChip ? selectedOverflowChip.value : ""}
              onChange={(e) => onStatusChange(e.target.value)}
              style={{ maxWidth: "10rem" }}
            >
              <option value="">المزيد…</option>
              {overflowChips.map((chip) => (
                <option key={chip.value} value={chip.value}>
                  {chip.label}
                </option>
              ))}
            </select>
          )}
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
