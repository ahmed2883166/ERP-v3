import { useMemo, useRef, useState } from "react";
import {
  apiDownload,
  apiGet,
  apiGetPage,
  companyIdOf,
  type ApiPage,
  type AuditLogEntry,
  type AuditLogFilters,
  type User,
} from "../../api";
import { useAuth } from "../../auth";
import { Button } from "../../components/Button";
import { DateInput } from "../../components/DateInput";
import { EmptyState } from "../../components/EmptyState";
import { PrintPreview } from "../../components/PrintPreview";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { fmtDateTimeDMY } from "../../dates";

// سجل التدقيق: «مين عمل إيه على أي مستند وامتى» بجملة عربية واحدة لكل
// حدث، بدل كود الحركة ومفاتيح الحقول. التصفية بالمستخدم والموديول ونوع
// الحركة والفترة والمستند، وتحت كل حدث سطر «قبل/بعد» للحقول التي تغيّرت.

const ALL = "";

function fmtDateTime(value: string): string {
  return fmtDateTimeDMY(value);
}

/** شرط الاستعلام من الفلاتر المختارة — نفسه يُمرَّر للتصدير. */
function buildQuery(filters: {
  userId: string;
  module: string;
  action: string;
  dateFrom: string;
  dateTo: string;
  document: string;
}): string {
  const parts: string[] = [];
  if (filters.userId) parts.push(`user=${filters.userId}`);
  if (filters.module) parts.push(`module=${encodeURIComponent(filters.module)}`);
  if (filters.action) parts.push(`action=${encodeURIComponent(filters.action)}`);
  if (filters.dateFrom) parts.push(`date_from=${filters.dateFrom}`);
  if (filters.dateTo) parts.push(`date_to=${filters.dateTo}`);
  const document = filters.document.trim();
  if (document) parts.push(`q=${encodeURIComponent(document)}`);
  return parts.length ? `&${parts.join("&")}` : "";
}

/**
 * تفاصيل الحدث في سطر واحد: «٢ حقول: الإجمالي 1000 ← 900 …».
 * حقولان أو أقل يُكتبان كاملين؛ أكثر من كده يُذكر العدد وأول حقلين ويُفتح
 * الباقي بالضغط على الخلية — بدل جدول «قبل/بعد» كامل تحت كل حدث.
 */
export function auditDetailsText(entry: AuditLogEntry): string {
  const fields: string[] = [];
  if (entry.status && (entry.status.from || entry.status.to)) {
    fields.push(`الحالة: ${entry.status.from || "—"} ← ${entry.status.to || "—"}`);
  }
  // رقم القيد يتصدّر بعد الحالة قبل أي تفصيل آخر: مع قاعدة «حقلان ثم …»
  // كان «قيد العكس» يسقط من السطر (حدث العكس فيه ٣ تفاصيل)، والمحاسب
  // يدوّر على الرقم تحديدًا — ٢٨/١٢.
  const detailRows = entry.details_rows ?? [];
  const journalRows = detailRows.filter((row) => /قيد/.test(row.label));
  const otherRows = detailRows.filter((row) => !/قيد/.test(row.label));
  for (const row of journalRows) {
    fields.push(`${row.label}: ${row.value || "—"}`);
  }
  for (const change of entry.changes ?? []) {
    fields.push(`${change.label || change.field}: ${change.old || "—"} ← ${change.new || "—"}`);
  }
  for (const row of otherRows) {
    fields.push(`${row.label}: ${row.value || "—"}`);
  }
  if (fields.length === 0) return "";
  if (fields.length <= 2) return fields.join(" · ");
  return `${fields.length} حقول: ${fields.slice(0, 2).join(" · ")} …`;
}

/** المستند الذي وقع عليه الحدث: رقمه إن وُجد، وإلا نوع المستند. */
export function auditDocumentText(entry: AuditLogEntry): string {
  const label = (entry.label ?? "").trim();
  return label || entry.resource_label || "—";
}

export default function AuditLogPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [userId, setUserId] = useState(ALL);
  const [module, setModule] = useState(ALL);
  const [action, setAction] = useState(ALL);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [document, setDocument] = useState("");
  // الفلاتر المطبَّقة (زر «بحث») — لا تُعاد القراءة مع كل حرف يُكتب.
  const [applied, setApplied] = useState("");
  // ترقيم على الخادم: السجل يكبر بلا سقف، فلا تُقرأ كل الصفحات في المتصفح.
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(100);
  const [expanded, setExpanded] = useState<number | null>(null);
  const [printing, setPrinting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const tableRef = useRef<HTMLDivElement | null>(null);

  const users = useLoad<User[]>(
    () => apiGet<User[]>(`/core/users/?company=${companyId}`),
    [companyId],
  );
  // الخيارات من السجل نفسه: لا موديول ولا حركة بلا أحداث.
  const options = useLoad<AuditLogFilters>(
    () => apiGet<AuditLogFilters>(`/audit/logs/filters/?company=${companyId}`),
    [companyId],
  );
  const logs = useLoad<ApiPage<AuditLogEntry>>(
    () =>
      apiGetPage<AuditLogEntry>(
        `/audit/logs/?company=${companyId}${applied}&page=${page}&page_size=${pageSize}`,
      ),
    [companyId, applied, page, pageSize],
  );

  const rows = logs.data?.results ?? [];
  const total = logs.data?.count ?? 0;
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const filters = { userId, module, action, dateFrom, dateTo, document };
  const dateError = dateFrom && dateTo && dateFrom > dateTo ? "تاريخ «من» أكبر من تاريخ «إلى» — صحّح الفترة أولًا." : null;

  const search = () => {
    if (dateError) return;
    setExpanded(null);
    setPage(1);
    setApplied(buildQuery(filters));
  };
  const clear = () => {
    setUserId(ALL);
    setModule(ALL);
    setAction(ALL);
    setDateFrom("");
    setDateTo("");
    setDocument("");
    setExpanded(null);
    setPage(1);
    setApplied("");
  };

  const exportFile = async (format: "csv" | "xlsx") => {
    setExportError(null);
    try {
      const stamp = new Date().toISOString().slice(0, 10);
      await apiDownload(
        `/audit/logs/?company=${companyId}${applied}&export=${format}`,
        `audit-log-${stamp}.${format}`,
      );
    } catch (e: unknown) {
      setExportError(e instanceof Error ? e.message : "تعذّر تصدير السجل");
    }
  };

  const actionOptions = useMemo(
    () => (options.data?.actions ?? []).filter((item) => item.used),
    [options.data],
  );

  return (
    <div>
      <PageHeader
        title="سجل التدقيق"
        subtitle="مين عمل إيه على أي مستند وامتى — سجل قراءة فقط لا يُعدَّل ولا يُحذف"
      />

      <Card title="تصفية">
        <div className="form-grid form-grid-3">
          <label className="field">
            <span>المستخدم</span>
            <select value={userId} onChange={(e) => setUserId(e.target.value)}>
              <option value="">— الكل —</option>
              {(users.data ?? []).map((u) => (
                <option key={u.id} value={String(u.id)}>
                  {u.first_name?.trim() || u.username}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>الموديول</span>
            <select value={module} onChange={(e) => setModule(e.target.value)}>
              <option value="">— الكل —</option>
              {(options.data?.modules ?? []).map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>نوع الحركة</span>
            <select value={action} onChange={(e) => setAction(e.target.value)}>
              <option value="">— الكل —</option>
              {actionOptions.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>المستند (رقمه)</span>
            <input
              type="search"
              value={document}
              placeholder="SI-00012"
              onChange={(e) => setDocument(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") search();
              }}
            />
          </label>
          <label className="field">
            <span>من تاريخ</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى تاريخ</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
        </div>
        {dateError && (
          <span className="error-box small" role="alert">
            {dateError}
          </span>
        )}
        <div className="form-actions">
          <Button variant="primary" type="button" onClick={search} disabled={Boolean(dateError)}>
            بحث
          </Button>
          <Button variant="outline-secondary" type="button" onClick={clear}>
            مسح التصفية
          </Button>
          <Button variant="outline-secondary" type="button" onClick={() => void exportFile("xlsx")}>
            تصدير Excel
          </Button>
          <Button variant="outline-secondary" type="button" onClick={() => void exportFile("csv")}>
            تصدير CSV
          </Button>
          <Button variant="outline-primary" type="button" onClick={() => setPrinting(true)}>
            طباعة
          </Button>
        </div>
        <ErrorBox message={exportError} />
      </Card>

      <Card title="الأحداث">
        {logs.loading ? (
          <Loading />
        ) : logs.error ? (
          <ErrorBox message={logs.error} />
        ) : total === 0 ? (
          <EmptyState title="لا توجد أحداث مطابقة." />
        ) : (
          <div className="table-wrap" ref={tableRef}>
            <table className="table table-dense table--mobile-cards audit-table history-table">
              <thead>
                <tr>
                  <th scope="col" style={{ width: "10rem" }}>
                    التاريخ
                  </th>
                  <th scope="col" style={{ width: "7.5rem" }}>
                    العملية
                  </th>
                  <th scope="col" style={{ width: "10rem" }}>
                    المستخدم
                  </th>
                  <th scope="col" style={{ width: "8.5rem" }}>
                    الموديول
                  </th>
                  <th scope="col" style={{ width: "9rem" }}>
                    المستند
                  </th>
                  <th scope="col">التفاصيل</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((entry) => {
                  const details = auditDetailsText(entry);
                  const open = expanded === entry.id;
                  return (
                    <tr key={entry.id}>
                      <td data-mobile-label="التاريخ" className="num nowrap">
                        {fmtDateTime(entry.created_at)}
                      </td>
                      <td data-mobile-label="العملية" className="nowrap">
                        {entry.action_label ?? entry.action}
                      </td>
                      <td data-mobile-label="المستخدم" className="nowrap">
                        {entry.user_name ?? "—"}
                      </td>
                      <td data-mobile-label="الموديول" className="nowrap">
                        {entry.module_label ?? "—"}
                      </td>
                      <td data-mobile-label="المستند" className="nowrap">
                        <span title={entry.resource_label ?? undefined}>{auditDocumentText(entry)}</span>
                      </td>
                      <td data-mobile-label="التفاصيل">
                        <button
                          type="button"
                          className={`history-details${open ? " is-open" : ""}`}
                          title={details || undefined}
                          aria-expanded={open}
                          onClick={() => setExpanded(open ? null : entry.id)}
                        >
                          {details || "—"}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {!logs.loading && !logs.error && total > 0 && (
          <div className="audit-pager">
            <span className="muted small">
              صفحة {page} من {pages} — {total.toLocaleString("en-US")} حدث
            </span>
            <div className="audit-pager-buttons">
              <Button
                variant="outline-secondary"
                size="sm"
                type="button"
                disabled={page <= 1}
                onClick={() => setPage((value) => Math.max(1, value - 1))}
              >
                السابق
              </Button>
              <Button
                variant="outline-secondary"
                size="sm"
                type="button"
                disabled={page >= pages}
                onClick={() => setPage((value) => Math.min(pages, value + 1))}
              >
                التالي
              </Button>
              <label className="field audit-page-size">
                <span>صفوف الصفحة</span>
                <select
                  value={String(pageSize)}
                  onChange={(e) => {
                    setPage(1);
                    setPageSize(Number(e.target.value));
                  }}
                >
                  <option value="100">100</option>
                  <option value="250">250</option>
                  <option value="500">500</option>
                </select>
              </label>
            </div>
          </div>
        )}
      </Card>

      {printing && (
        <PrintPreview
          docType="audit_log"
          paper="a4-landscape"
          title="سجل التدقيق"
          showTemplates={false}
          onClose={() => setPrinting(false)}
        >
          <table className="table">
            <thead>
              <tr>
                <th>الوقت</th>
                <th>المستخدم</th>
                <th>الموديول</th>
                <th>الحدث</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((entry) => (
                <tr key={entry.id}>
                  <td>{fmtDateTime(entry.created_at)}</td>
                  <td>{entry.user_name ?? "—"}</td>
                  <td>{entry.module_label ?? "—"}</td>
                  <td>{entry.sentence ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </PrintPreview>
      )}
    </div>
  );
}
