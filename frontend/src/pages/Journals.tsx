import { Fragment, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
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
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, CreateLink, CreatePermissionNotice, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { todayISO, fmtDateDMY } from "../dates";
import { DOCUMENT_STATUS_AR, labelOf } from "../labels";
import { DateInput } from "../components/DateInput";
import { DocumentChatter } from "../components/DocumentChatter";
import { Button } from "../components/Button";
import { RowActions } from "../components/RowActions";
import { EmptyState } from "../components/EmptyState";

interface DraftLine {
  account: string;
  debit: number;
  credit: number;
  // مركز التكلفة اختياري — يُعرض لسطور حسابات المصروفات فقط.
  cost_center?: string;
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
  const [openLines, setOpenLines] = useState<number | null>(null);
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

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  // قيود كل وحدة وحدها: المجموعات تأتي من الخادم بعدد قيودها الفعلي.
  const [sourceGroup, setSourceGroup] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    if (sourceGroup) q.set("source_group", sourceGroup);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    return `/accounting/journals/?${q.toString()}`;
  };
  const journals = useLoad<Journal[]>(
    () => apiGet<Journal[]>(listUrl()),
    [companyId, debouncedSearch, status, sourceGroup, dateFrom, dateTo],
  );
  const sourceGroups = useLoad<{ groups: { key: string; label: string; count: number }[]; total: number }>(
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
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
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
              <div className="form-grid" style={{ marginBottom: "0.75rem", maxWidth: "22rem" }}>
                <label className="field">
                  <span>قيود وحدة معينة</span>
                  <select value={sourceGroup} onChange={(e) => setSourceGroup(e.target.value)}>
                    <option value="">كل الوحدات ({sourceGroups.data?.total ?? journals.data?.length ?? 0})</option>
                    {(sourceGroups.data?.groups ?? []).map((g) => (
                      <option key={g.key} value={g.key}>{g.label} ({g.count})</option>
                    ))}
                  </select>
                </label>
              </div>
            )}
            <ListFilters
              search={search}
              onSearchChange={setSearch}
              searchPlaceholder="ابحث برقم القيد أو بالبيان…"
              statusOptions={STATUS_OPTIONS}
              status={status}
              onStatusChange={setStatus}
              showDates
              dateFrom={dateFrom}
              dateTo={dateTo}
              onDateFromChange={setDateFrom}
              onDateToChange={setDateTo}
              count={(journals.data ?? []).length}
              onClear={() => {
                setSearch("");
                setStatus("");
                setSourceGroup("");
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
              <div className="table-wrap">
                {/* عمود الإجراءات مثبّت على الطرف (solo): الجدول أوسع من
                    الكارت عند ١٢٨٠/١٣٦٦ فكانت أزرار الصف تخرج عن الحافة.
                    العمود السابق «البنود» عريض، فممنوع تثبيته معه. */}
                <table className="table sticky-actions-solo">
                  <thead>
                    <tr>
                      <th>الرقم</th>
                      <th>التاريخ</th>
                      <th>البيان</th>
                      <th>الحالة</th>
                      <th>البنود</th>
                      <th>إجراءات</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(journals.data ?? []).map((j) => (
                      <Fragment key={j.id}>
                      <tr>
                        <td>{j.number ?? j.id}</td>
                        <td className="nowrap">{fmtDateDMY(j.entry_date)}</td>
                        <td className="cell-clip" title={j.description ?? "—"}>
                          {j.description ?? "—"}
                          {j.currency_code &&
                            Number(j.exchange_rate ?? 1) !== 1 && (
                              <div className="muted small">
                                بعملة {j.currency_code} (سعر {j.exchange_rate})
                              </div>
                            )}
                        </td>
                        <td className="nowrap">
                          <span className="badge">{labelOf(DOCUMENT_STATUS_AR, j.status)}</span>
                        </td>
                        <td style={{ overflow: "hidden", maxWidth: "16rem" }}>
                          <div className="journal-lines-cell">
                          {(j.lines ?? []).slice(0, 1).map((l, i) => {
                            // سطر واحد قصير لكل حساب: الطرف اللي فيه مبلغ فقط
                            // (مدين أو دائن)، والعملة الأجنبية لما تكون فعلية.
                            const isDebit = Number(l.debit ?? 0) > 0;
                            const amount = isDebit
                              ? fmtMoney(l.debit)
                              : fmtMoney(l.credit);
                            const fc = isDebit
                              ? Number(l.debit_fc ?? 0)
                              : Number(l.credit_fc ?? 0);
                            const showFc =
                              !!j.currency_code &&
                              Number(j.exchange_rate ?? 1) !== 1 &&
                              fc > 0;
                            const lineText = `${isDebit ? "مدين" : "دائن"} ${amount} — ${
                              l.account_name ?? l.account
                            }${showFc ? ` (${fmtMoney(fc)} ${j.currency_code})` : ""}${
                              l.cost_center_code ? ` — مركز: ${l.cost_center_code}` : ""
                            }`;
                            return (
                              <div
                                key={i}
                                className="small"
                                title={lineText}
                                style={{
                                  minWidth: 0,
                                  overflow: "hidden",
                                  textOverflow: "ellipsis",
                                  whiteSpace: "nowrap",
                                  flex: "1 1 0",
                                }}
                              >
                                {lineText}
                              </div>
                            );
                          })}
                          {(j.lines ?? []).length > 1 && (
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm journal-lines-toggle"
                              aria-expanded={openLines === j.id}
                              onClick={() => setOpenLines(openLines === j.id ? null : j.id)}
                            >
                              البنود ({(j.lines ?? []).length})
                            </button>
                          )}
                          </div>
                        </td>
                        <td className="row-actions">
                          <RowActions
                            primary={
                              <Button variant="outline-secondary" size="sm" type="button" onClick={() => setHistoryDoc(historyDoc?.id === j.id ? null : j)}
                              >
                                سجل
                              </Button>
                            }
                          >
                          {canPost && j.status === "DRAFT" && (
                            <Button variant="outline-secondary" size="sm" type="button" disabled={busyId === j.id} onClick={() => void postDraft(j)}
                            >
                              {busyId === j.id ? "جارٍ…" : "ترحيل"}
                            </Button>
                          )}
                          {canDelete && j.status === "DRAFT" && (
                            <Button variant="outline-danger" size="sm" type="button" disabled={busyId === j.id} onClick={() => void deleteDraft(j)}
                            >
                              {busyId === j.id ? "جارٍ…" : "حذف المسودة"}
                            </Button>
                          )}
                          {canReverse &&
                            (JOURNAL_SCREEN_REVERSIBLE_SOURCES.has(
                              j.source_type ?? "",
                            ) ? (
                              <Button variant="outline-danger" size="sm" type="button" disabled={busyId === j.id} onClick={() => void reverse(j)}
                              >
                                عكس
                              </Button>
                            ) : (
                              <span className="muted small">
                                من شاشة المستند
                              </span>
                            ))}
                          </RowActions>
                        </td>
                      </tr>
                      {openLines === j.id && (
                        <tr className="journal-lines-row">
                          <td colSpan={5}>
                            {(j.lines ?? []).map((l, i) => {
                              const isDebit = Number(l.debit ?? 0) > 0;
                              return (
                                <div key={i} className="journal-lines-detail">
                                  {isDebit ? "مدين" : "دائن"}{" "}
                                  {isDebit ? fmtMoney(l.debit) : fmtMoney(l.credit)} —{" "}
                                  {l.account_name ?? l.account}
                                </div>
                              );
                            })}
                          </td>
                        </tr>
                      )}
                      </Fragment>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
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