import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate, useSearchParams } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPostNoBody,
  companyIdOf,
  costCentersApi,
  fmtMoney,
  type Account,
  type AccountingPeriod,
  type CostCenter,
  type Journal,
  type Partner,
} from "../api";
import { useAuth } from "../auth";
import { searchParam } from "../deepLink";
import { usePermissions } from "../permissions";
import { DataTable, Card, CreateLink, CreatePermissionNotice, DocumentStatusBadge, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { todayISO, fmtDateDMY } from "../dates";
import { journalSideLabel } from "../journalLines";
import { DateInput } from "../components/DateInput";
import { DocumentChatter } from "../components/DocumentChatter";
import { PrintDocumentButton } from "../components/PrintDocumentButton";
import { Button } from "../components/Button";
import { RowActions } from "../components/RowActions";
import { EmptyState } from "../components/EmptyState";
import { TableSearch, filterRows } from "../components/TableSearch";
import { JournalEntryDetail } from "../components/JournalEntryDetail";
import { journalRowText, sourceDocumentUrl, sourceFilterValue } from "../journalSources";

// مُعاد التصدير لبقية الشاشات واختباراتها: الرابط والفلتر صارا في وحدة
// مستقلة لأن مكوّن تفاصيل القيد يستخدمهما أيضًا.
export { sourceDocumentUrl, sourceFilterValue };

interface DraftLine {
  account: string;
  debit: number;
  credit: number;
  // مركز التكلفة اختياري — يُعرض لسطور حسابات المصروفات فقط.
  cost_center?: string;
  // طرف السطر (اختياري): "customer:12" أو "supplier:5" — عميل أو مورّد من
  // دليل الأطراف. وصف للسطر لا حساب: لا يغيّر مبلغًا ولا توازنًا.
  partner?: string;
}

// قيمة اختيار الطرف ← حقول الطلب: عميل واحد أو مورّد واحد، لا الاثنان.
function partnerPayload(value?: string): { customer?: number; supplier?: number } {
  if (!value) return {};
  const [kind, rawId] = value.split(":");
  const id = Number(rawId);
  if (!id) return {};
  return kind === "supplier" ? { supplier: id } : { customer: id };
}

// قيود المستندات تُعكس من شاشة مستندها لا من اليومية (CF-02)؛
// الخادم هو الحكم، وهذه القائمة لإخفاء زر سيرفضه أصلًا.
const JOURNAL_SCREEN_REVERSIBLE_SOURCES = new Set([
  "",
  "opening_entry",
  "asset_depreciation",
  "treasury_transaction",
  "treasury_transfer",
  "customer_advance_recognition",
  "supplier_advance_consumption",
  "asset_disposal",
  "asset_insurance_collection",
]);

function today(): string {
  return todayISO();
}

const STATUS_OPTIONS = [
  { value: "DRAFT", label: "مسودة" },
  { value: "POSTED", label: "مرحّلة" },
  { value: "REVERSED", label: "معكوسة" },
];

export default function JournalsPage() {
  // معاينة طباعة القيد: الحالة في الصفحة لا في قائمة الصف (القائمة تُفكَّك
  // بأي نقرة فتغلق المعاينة التي فتحها زرها).
  const [printId, setPrintId] = useState<number | null>(null);
  // القيد المفتوح يأتي من الرابط (?open=123): شاشة المستند الأصلي تصل
  // إلى قيده مباشرة، والقائمة نفسها تفتحه بالضغط على الصف.
  const [params, setParams] = useSearchParams();
  const openParam = params.get("open");
  const detailId = openParam && /^\d+$/.test(openParam) ? Number(openParam) : null;
  const openEntry = (id: number) => {
    const next = new URLSearchParams(params);
    next.set("open", String(id));
    setParams(next);
  };
  const closeEntry = () => {
    const next = new URLSearchParams(params);
    next.delete("open");
    setParams(next, { replace: true });
  };
  // بحث محلي في الجدول: أسماء الحسابات وأرقام المستندات وأجزاء البيان،
  // بلا رحلة للسيرفر مع كل حرف (فلتر الخادم في شريط الفلاتر كما هو).
  const [rowSearch, setRowSearch] = useState("");
  const [historyDoc, setHistoryDoc] = useState<{ id: number; number?: string | null; display_number?: string | null } | null>(null);
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // Backend: creating a journal requires accounting:post.
  const canPost = hasPerm("accounting:post");
  const canReverse = hasPerm("accounting:reverse");
  const canDelete = hasPerm("accounting:delete");
  const companyId = companyIdOf(user);
  // شاشتان مستقلتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/accounting/journals/new"));
  const navigate = useNavigate();
  const [formError, setFormError] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  const [entryDate, setEntryDate] = useState(today());
  // الفترة المقفلة تظهر قبل محاولة الترحيل: الخادم يرفض القيد، لكن
  // المستخدم يجب أن يعرف السبب من الشاشة لا من رسالة خطأ بعد الحفظ.
  const periods = useLoad<AccountingPeriod[]>(
    () => apiGet<AccountingPeriod[]>(`/core/periods/?company=${companyId}`),
    [companyId],
  );
  const closedPeriod = (periods.data ?? []).find(
    (p) => p.is_closed && p.start_date <= entryDate && entryDate <= p.end_date,
  );
  const [description, setDescription] = useState("");
  const [lines, setLines] = useState<DraftLine[]>([
    { account: "", debit: 0, credit: 0 },
    { account: "", debit: 0, credit: 0 },
  ]);

  // فلتر جاهز من رابط البحث العام (Ctrl+K).
  const [search, setSearch] = useState(() => searchParam());
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  // «إخفاء المعكوس» افتراضيًا (طلب أحمد ٢٨/١٢): القوايم تبقى نضيفة،
  // والمستخدم يظهر المعكوس لما يحتاجه بدل ما يلاقيه مخلوطًا بالشغّال.
  const [hideReversed, setHideReversed] = useState(true);
  const isReversedRow = (value?: string | null) => String(value ?? "").toUpperCase() === "REVERSED";
  // فلتر المصدر المتعدد: كل نوع مصدر بتسميته وعدده من الخادم، واختيار
  // أكثر من نوع في الطلب نفسه (‏?source_type=a,b).
  // فلتر جاهز من رابط: ?source_type=payroll&source_id=12 — يفتح قيود دورة
  // مرتبات بعينها من زر «قيود اليومية» في شاشة المرتبات (بعد الترحيل).
  const initialParams = new URLSearchParams(window.location.search);
  const [sourceTypes, setSourceTypes] = useState<string[]>(() => {
    const raw = initialParams.get("source_type") ?? "";
    return raw ? raw.split(",").filter(Boolean) : [];
  });
  // مستند واحد بعينه (source_id): قيود الدورة المفتوحة من الرابط فقط.
  const [sourceId, setSourceId] = useState<string>(() => initialParams.get("source_id") ?? "");
  const [sourceOpen, setSourceOpen] = useState(false);
  const sourceTypesKey = sourceTypes.join(",");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    if (sourceTypes.length) q.set("source_type", sourceTypes.map(sourceFilterValue).join(","));
    if (sourceId) q.set("source_id", sourceId);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    return `/accounting/journals/?${q.toString()}`;
  };
  const journals = useLoad<Journal[]>(
    () => apiGet<Journal[]>(listUrl()),
    [companyId, debouncedSearch, status, sourceTypesKey, sourceId, dateFrom, dateTo],
  );
  // بحث محلي داخل الجدول: يفلتر الصفوف المحمّلة وحدها، فلا يمس طلب
  // الخادم ولا الإجماليات التي يجلبها.
  const sourceGroups = useLoad<{
    groups: {
      key: string;
      label: string;
      count: number;
      types: { value: string; label: string; count: number }[];
    }[];
    total: number;
  }>(
    () => apiGet(`/accounting/journals/source-groups/?company=${companyId}`),
    [companyId, journals.data],
  );
  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  const centers = useLoad<CostCenter[]>(
    () => costCentersApi.list(companyId ?? 0),
    [companyId],
  );
  // دليل الأطراف لاختيار الطرف على السطر: يُقرأ في شاشة الإنشاء وحدها،
  // لا في قائمة القيود (لا حاجة له هناك).
  const customers = useLoad<Partner[]>(
    () =>
      isNew
        ? apiGet<Partner[]>(`/partners/customers/?company=${companyId}`)
        : Promise.resolve([] as Partner[]),
    [companyId, isNew],
  );
  const suppliers = useLoad<Partner[]>(
    () =>
      isNew
        ? apiGet<Partner[]>(`/partners/suppliers/?company=${companyId}`)
        : Promise.resolve([] as Partner[]),
    [companyId, isNew],
  );

  // الصفوف المعروضة بعد البحث المحلي — نفس ترتيب القادم من الخادم.
  const visibleRows = filterRows(journals.data ?? [], rowSearch, journalRowText).filter(
    (row) => !(hideReversed && isReversedRow(row.status)),
  );

  const totalDebit = lines.reduce((s, l) => s + (Number(l.debit) || 0), 0);
  const totalCredit = lines.reduce((s, l) => s + (Number(l.credit) || 0), 0);
  const balanced = Math.abs(totalDebit - totalCredit) < 0.005;
  // قيد بلا مبالغ (0 = 0) يظهر «متوازن» ويُحفظ؛ نطلب مبلغًا فعليًا.
  const hasAmount = totalDebit > 0;

  const setLine = (i: number, patch: Partial<DraftLine>) =>
    setLines((prev) =>
      prev.map((l, idx) => (idx === i ? { ...l, ...patch } : l)),
    );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const validLines = lines.filter((l) => l.account);
    if (validLines.length < 2) {
      setFormError("القيد يحتاج سطرين على الأقل بحسابات محددة.");
      return;
    }
    if (!hasAmount) {
      setFormError("أدخل مبلغًا في أحد بنود القيد قبل الحفظ.");
      return;
    }
    if (!balanced) {
      setFormError(
        "القيد غير متوازن — مجموع المدين يجب أن يساوي مجموع الدائن.",
      );
      return;
    }
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<Journal>("/accounting/journals/", {
        company: companyId,
        entry_date: entryDate,
        description,
        lines: validLines.map((l) => ({
          account: Number(l.account),
          debit: Number(l.debit) || 0,
          credit: Number(l.credit) || 0,
          ...(l.cost_center ? { cost_center: Number(l.cost_center) } : {}),
          ...partnerPayload(l.partner),
        })),
      });
      setDescription("");
      setLines([
        { account: "", debit: 0, credit: 0 },
        { account: "", debit: 0, credit: 0 },
      ]);
      const fresh = await apiGet<Journal[]>(listUrl());
      journals.setData(fresh);
      // الشاشتان منفصلتان: بعد الحفظ نرجع لقائمة القيود.
      navigate("/accounting/journals");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ القيد");
    } finally {
      setSaving(false);
    }
  };

  // حذف المسودة مسموح (ما دخلتش الدفاتر)، والقيد المرحّل ممنوع حذفه —
  // تصحيحه بقيد عكسي (قاعدة أحمد ٢٧ ديسمبر ٢٠٢٦).
  const deleteDraft = async (j: Journal) => {
    const label = j.number ?? `#${j.id}`;
    if (!window.confirm(`حذف مسودة القيد ${label} نهائيًا؟ لا يمكن التراجع.`)) return;
    setBusyId(j.id);
    setRowError(null);
    try {
      await apiDelete(`/accounting/journals/${j.id}/?company=${companyId}`);
      journals.setData(await apiGet<Journal[]>(listUrl()));
    } catch (err) {
      setRowError(err instanceof Error ? err.message : "تعذّر حذف المسودة");
    } finally {
      setBusyId(null);
    }
  };

  const postDraft = async (j: Journal) => {
    if (!window.confirm(`ترحيل القيد المسودة ${j.number || j.id}؟ سيُرقَّم ويظهر في الدفاتر.`)) return;
    setBusyId(j.id);
    setRowError(null);
    try {
      // البوابة على الخادم: قيد مسودة فوق حد الاعتماد لا يُرحَّل قبل
      // اعتماد مالي من غير منشئه — الرسالة الراجعة هي سبب الرفض.
      await apiPostNoBody(`/accounting/journals/${j.id}/post/`);
      const fresh = await apiGet<Journal[]>(listUrl());
      journals.setData(fresh);
    } catch (err) {
      setRowError(err instanceof Error ? err.message : "تعذّر ترحيل القيد");
    } finally {
      setBusyId(null);
    }
  };

  const reverse = async (j: Journal) => {
    if (
      !window.confirm(
        `عكس القيد ${j.number ?? j.id}؟ سيُنشأ قيد عكس ولا يمكن التراجع عن العملية.`,
      )
    )
      return;
    setBusyId(j.id);
    setRowError(null);
    try {
      await apiPostNoBody(`/accounting/journals/${j.id}/reverse/`);
      const fresh = await apiGet<Journal[]>(listUrl());
      journals.setData(fresh);
    } catch (err) {
      setRowError(err instanceof Error ? err.message : "تعذّر عكس القيد");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "قيد يومية جديد" : "القيود المحاسبية"}
        subtitle={
          isNew
            ? canPost
              ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
              : undefined
            : "قيود اليومية اليدوية وعكس القيود"
        }
      />
      {isNew && canPost && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/accounting/journals">
            ← رجوع للقائمة
          </Link>
        </div>
      )}
      {isNew && !canPost && (
        <CreatePermissionNotice
          subject="قيد يومية"
          permission="accounting:post"
          returnTo="/accounting/journals"
        />
      )}
      {isNew && canPost && (
        <Card title="بيانات القيد">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={entryDate} onChange={(v) => setEntryDate(v)} required />
              </label>
              {closedPeriod && (
                <div className="error-box" role="status" style={{ gridColumn: "1 / -1" }}>
                  الفترة «{closedPeriod.name}» مقفلة (
                  {fmtDateDMY(closedPeriod.start_date)} — {fmtDateDMY(closedPeriod.end_date)}) — لا يمكن الترحيل
                  بتاريخ داخلها. أعد فتح الفترة من صفحة السنوات المالية إن كان القفل غير مقصود.
                </div>
              )}
              <label className="field">
                <span>البيان</span>
                <input
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="وصف القيد"
                />
              </label>
            </div>
            <h3 className="sub-title">بنود القيد</h3>
            {lines.map((l, i) => (
              <div key={i} className="line-row">
                <select
                  value={l.account}
                  onChange={(e) =>
                    setLine(i, {
                      account: e.target.value,
                      cost_center: undefined,
                    })
                  }
                >
                  <option value="">— اختر الحساب —</option>
                  {(accounts.data ?? []).map((a) => (
                    <option key={a.id} value={String(a.id)}>
                      {a.code} — {a.name_ar}
                    </option>
                  ))}
                </select>
                {l.account && (
                  <select
                    className="line-partner"
                    value={l.partner ?? ""}
                    onChange={(e) =>
                      setLine(i, { partner: e.target.value || undefined })
                    }
                    title="الطرف (اختياري) — عميل أو مورّد"
                  >
                    <option value="">— الطرف —</option>
                    {(customers.data ?? []).length > 0 && (
                      <optgroup label="عملاء">
                        {(customers.data ?? []).map((p) => (
                          <option key={`c-${p.id}`} value={`customer:${p.id}`}>
                            {p.name}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {(suppliers.data ?? []).length > 0 && (
                      <optgroup label="موردون">
                        {(suppliers.data ?? []).map((p) => (
                          <option key={`s-${p.id}`} value={`supplier:${p.id}`}>
                            {p.name}
                          </option>
                        ))}
                      </optgroup>
                    )}
                  </select>
                )}
                {(accounts.data ?? []).find((a) => String(a.id) === l.account)
                  ?.kind === "expense" && (
                  <select
                    value={l.cost_center ?? ""}
                    onChange={(e) =>
                      setLine(i, { cost_center: e.target.value || undefined })
                    }
                    title="مركز التكلفة (اختياري)"
                  >
                    <option value="">— مركز التكلفة —</option>
                    {(centers.data ?? []).map((c) => (
                      <option key={c.id} value={String(c.id)}>
                        {c.code} — {c.name}
                      </option>
                    ))}
                  </select>
                )}
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  placeholder="مدين"
                  value={l.debit}
                  onChange={(e) =>
                    setLine(i, { debit: Number(e.target.value) })
                  }
                />
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  placeholder="دائن"
                  value={l.credit}
                  onChange={(e) =>
                    setLine(i, { credit: Number(e.target.value) })
                  }
                />
                <Button variant="outline-secondary" size="sm" type="button" onClick={() =>
                    setLines((prev) => prev.filter((_, idx) => idx !== i))
                  }
                  disabled={lines.length <= 2}
                >
                  حذف
                </Button>
              </div>
            ))}
            <Button variant="outline-secondary" type="button" onClick={() =>
                setLines((prev) => [
                  ...prev,
                  { account: "", debit: 0, credit: 0 },
                ])
              }
            >
              + إضافة سطر
            </Button>
            <div
              className={`balance-bar ${balanced ? "balanced" : "unbalanced"}`}
            >
              مجموع المدين: {fmtMoney(totalDebit)} — مجموع الدائن:{" "}
              {fmtMoney(totalCredit)} —{" "}
              {!hasAmount
                ? "أدخل مبالغ في بنود القيد"
                : balanced
                  ? "القيد متوازن ✓"
                  : "القيد غير متوازن"}
            </div>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving || !balanced || !hasAmount || Boolean(closedPeriod)}>
                {saving ? "جارٍ الحفظ…" : "حفظ القيد"}
              </Button>
              <Link
                className="btn btn-outline-secondary"
                to="/accounting/journals"
              >
                رجوع للقائمة
              </Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
          <Card title="قيود اليومية">
            {canPost && (
              <div style={{ marginBottom: "0.75rem" }}>
                <CreateLink className="btn btn-primary" to="/accounting/journals/new">+ قيد يومية جديد</CreateLink>
              </div>
            )}
            <ErrorBox message={rowError} />
            {(sourceGroups.data?.groups ?? []).length > 0 && (
              <div style={{ marginBottom: "0.75rem" }}>
                <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    aria-expanded={sourceOpen}
                    onClick={() => setSourceOpen(!sourceOpen)}
                  >
                    المصدر: {sourceTypes.length ? `${sourceTypes.length} مختار` : "كل المصادر"} ▾
                  </Button>
                  {sourceTypes.length > 0 && (
                    <Button variant="outline-secondary" size="sm" type="button" onClick={() => setSourceTypes([])}>
                      مسح الاختيار
                    </Button>
                  )}
                  {sourceId && (
                    <Button variant="outline-secondary" size="sm" type="button" onClick={() => setSourceId("")}>
                      مستند محدد (رقم {sourceId}) — إظهار كل القيود
                    </Button>
                  )}
                </div>
                {sourceOpen && (
                  <div
                    className="source-filter-panel"
                    style={{
                      marginTop: "0.5rem",
                      padding: "0.6rem 0.75rem",
                      border: "1px solid var(--erp-border, #dee2e6)",
                      borderRadius: "0.5rem",
                      maxHeight: "18rem",
                      overflowY: "auto",
                      background: "var(--erp-surface, #fff)",
                      // مجموعات المصادر جنب بعضها في أعمدة بدل عمود واحد
                      // طويل: الشاشة عربية RTL والمجموعة قصيرة.
                      display: "grid",
                      gridTemplateColumns: "repeat(auto-fill, minmax(15rem, 1fr))",
                      gap: "0.75rem 1.25rem",
                      alignItems: "start",
                    }}
                  >
                    {(sourceGroups.data?.groups ?? []).map((g) => (
                      <div key={g.key}>
                        <div className="muted small" style={{ marginBottom: "0.25rem" }}>
                          {g.label} ({g.count})
                        </div>
                        <div style={{ display: "flex", flexDirection: "column", gap: "0.2rem" }}>
                          {(g.types ?? []).map((t) => (
                            <label
                              key={t.value || "manual"}
                              style={{ display: "inline-flex", alignItems: "center", gap: "0.3rem", whiteSpace: "nowrap" }}
                            >
                              <input
                                type="checkbox"
                                checked={sourceTypes.includes(t.value)}
                                onChange={() =>
                                  setSourceTypes((prev) =>
                                    prev.includes(t.value)
                                      ? prev.filter((v) => v !== t.value)
                                      : [...prev, t.value],
                                  )
                                }
                              />
                              <span className="small">
                                {t.label || "غير معروف"} ({t.count})
                              </span>
                            </label>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
            <ListFilters
              search={search}
              onSearchChange={setSearch}
              searchPlaceholder="ابحث برقم القيد أو بالبيان…"
              statusOptions={STATUS_OPTIONS}
              status={status}
              onStatusChange={setStatus}
              hideReversed={hideReversed}
              onHideReversedChange={setHideReversed}
              showDates
              dateFrom={dateFrom}
              dateTo={dateTo}
              onDateFromChange={setDateFrom}
              onDateToChange={setDateTo}
              count={(journals.data ?? []).length}
              onClear={() => {
                setSearch("");
                setStatus("");
                setSourceTypes([]);
                setDateFrom("");
                setDateTo("");
              }}
            />
            {journals.loading ? (
              <Loading />
            ) : journals.error ? (
              <ErrorBox message={journals.error} />
            ) : (journals.data ?? []).length === 0 ? (
              <EmptyState title="لا توجد قيود بعد." />
            ) : (
            <>
            <TableSearch
              value={rowSearch}
              onChange={setRowSearch}
              placeholder="ابحث برقم القيد أو المستند أو اسم الحساب أو البيان…"
              shown={visibleRows.length}
              total={(journals.data ?? []).length}
              label="قيود اليومية"
            />
            {visibleRows.length === 0 ? (
              <EmptyState title="لا توجد قيود مطابقة للبحث." />
            ) : (
              <DataTable
                tableClassName="sticky-actions-solo"
                searchable={false}
                rowProps={(j) => ({
                  onClick: () => openEntry(j.id),
                  onKeyDown: (event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      openEntry(j.id);
                    }
                  },
                  tabIndex: 0,
                  role: "button",
                  title: "اضغط لعرض القيد كاملًا",
                  style: { cursor: "pointer" },
                })}
                columns={[
                  {
                    key: "number",
                    header: "الرقم",
                    className: "nowrap",
                    width: "7rem",
                    render: (j) => j.number ?? j.id,
                  },
                  {
                    key: "source",
                    header: "المصدر",
                    width: "9rem",
                    render: (j) => (
                      <>
                        <div className="small">{j.source_label || "—"}</div>
                        {sourceDocumentUrl(j) && (
                          <Link
                            className="small"
                            to={sourceDocumentUrl(j) ?? ""}
                            title="فتح المستند الأصلي"
                            onClick={(event) => event.stopPropagation()}
                          >
                            {j.source_number || "فتح المستند"}
                          </Link>
                        )}
                      </>
                    ),
                  },
                  {
                    key: "entry_date",
                    header: "التاريخ",
                    date: true,
                    render: (j) => fmtDateDMY(j.entry_date),
                  },
                  {
                    key: "description",
                    header: "البيان",
                    className: "cell-clip",
                    text: true,
                    render: (j) => (
                      <>
                        {j.description ?? "—"}
                        {/* طرف القيد ومبلغه تحت البيان بدل عمود «البنود»
                            الزايد: معيار الجداول — بلا تمرير أفقي، والتفاصيل
                            تنزل تحت الصف. */}
                        <div className="muted small">{journalSideLabel(j.lines)}</div>
                        {j.currency_code && Number(j.exchange_rate ?? 1) !== 1 && (
                          <div className="muted small">
                            بعملة {j.currency_code} (سعر {j.exchange_rate})
                          </div>
                        )}
                      </>
                    ),
                  },
                  {
                    key: "status",
                    header: "الحالة",
                    width: "8rem",
                    render: (j) => (
                      <DocumentStatusBadge status={j.status} />
                    ),
                  },
                  {
                    key: "actions",
                    header: "إجراءات",
                    render: (j) => (
                      <div onClick={(event) => event.stopPropagation()}>
                        <RowActions
                          primary={
                            <Button
                              variant="primary"
                              size="sm"
                              type="button"
                              onClick={() => openEntry(j.id)}
                            >
                              عرض
                            </Button>
                          }
                        >
                          <Button variant="outline-secondary" size="sm" type="button" onClick={() => setPrintId(j.id)}>
                            طباعة
                          </Button>
                          <Button
                            variant="outline-secondary"
                            size="sm"
                            type="button"
                            onClick={() => setHistoryDoc(historyDoc?.id === j.id ? null : j)}
                          >
                            سجل
                          </Button>
                          {canPost && j.status === "DRAFT" && (
                            <Button
                              variant="outline-secondary"
                              size="sm"
                              type="button"
                              disabled={busyId === j.id}
                              onClick={() => void postDraft(j)}
                            >
                              {busyId === j.id ? "جارٍ…" : "ترحيل"}
                            </Button>
                          )}
                          {canDelete && j.status === "DRAFT" && (
                            <Button
                              variant="outline-danger"
                              size="sm"
                              type="button"
                              disabled={busyId === j.id}
                              onClick={() => void deleteDraft(j)}
                            >
                              {busyId === j.id ? "جارٍ…" : "حذف المسودة"}
                            </Button>
                          )}
                          {canReverse &&
                            (JOURNAL_SCREEN_REVERSIBLE_SOURCES.has(j.source_type ?? "") ? (
                              <Button
                                variant="outline-danger"
                                size="sm"
                                type="button"
                                disabled={busyId === j.id}
                                onClick={() => void reverse(j)}
                              >
                                عكس
                              </Button>
                            ) : (
                              <span className="muted small">من شاشة المستند</span>
                            ))}
                        </RowActions>
                      </div>
                    ),
                  },
                ]}
                rows={visibleRows}
                rowKey={(j) => j.id}
              />
            )}
            </>
            )}
          </Card>
        </>
      )}
      {detailId !== null && (
        <div style={{ marginTop: "0.75rem" }}>
          <JournalEntryDetail id={detailId} companyId={companyId} onClose={closeEntry} />
        </div>
      )}
      {printId !== null && (
        <PrintDocumentButton
          docType="journal_entry"
          id={printId}
          open
          onClose={() => setPrintId(null)}
        />
      )}
      {historyDoc && (
        <Card title={`سجل القيد رقم ${historyDoc.number ?? historyDoc.id}`}>
          <DocumentChatter endpoint={`/accounting/journals/${historyDoc.id}/history/`} title="" />
          <div className="form-actions">
            <Button variant="outline-secondary" type="button" onClick={() => setHistoryDoc(null)}>
              إغلاق
            </Button>
          </div>
        </Card>
      )}
    </div>
  );
}