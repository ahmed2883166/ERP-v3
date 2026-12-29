import { useState } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  companyIdOf,
  fmtMoney,
  type BankReconciliation,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { todayISO, fmtDateDMY } from "../../dates";
import { usePermissions } from "../../permissions";
import { DataTable,
  Card,
  DocumentStatusBadge,
  ErrorBox,
  Loading,
  PageHeader,
  useLoad, CreateLink, LoadError } from "../../components/ui";
import { StatementImportPanel } from "./StatementImportPanel";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

/**
 * مطابقة البنك:
 * - إنشاء مطابقة شهرية لحساب بنكي (رصيد كشف البنك يُدخل يدويًا).
 * - بنود كشف تُضاف يدويًا وتُطابَق بقيود دفترية؛ الملخص يحسب الرصيد
 *   الدفتري والإيداعات بالطريق والشيكات المعلّقة والرصيد المعدّل والفرق.
 * - الإكمال مقفل بفرق صفر وبلا موانع (قيود مسودة على الحساب)؛
 *   المطابقة المكتملة مقفلة ولا تُعاد إلا بإعادة فتح صريحة.
 * - البنود الدفترية غير المطابَقة عند الإكمال ترحَّل معلّقة إلى
 *   المطابقة التالية لنفس الحساب (لا تُسقَط بصمت).
 */
/** حالة الفاتورة كما تُعرض جنب الرابط — الرابط يبقى حتى للمدفوعة أو الملغاة. */
const INVOICE_STATUS_AR: Record<string, string> = {
  DRAFT: "(مسودة)",
  APPROVED: "(معتمدة)",
  POSTED: "(مرحّلة)",
  REVERSED: "(معكوسة)",
  CANCELLED: "(ملغاة)",
};

export default function ReconciliationPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canManage = hasPerm("reconciliation:post");
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/reconciliation/new"));
  const navigate = useNavigate();
  const canCreate = hasPerm("reconciliation:create");
  const canEdit = hasPerm("reconciliation:edit");
  const companyId = companyIdOf(user);
  const today = new Date();
  const [accountId, setAccountId] = useState<number | "">("");
  const [year, setYear] = useState(today.getFullYear());
  const [month, setMonth] = useState(today.getMonth() + 1);
  const [statementBalance, setStatementBalance] = useState("");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [lineDate, setLineDate] = useState(todayISO());
  const [lineDesc, setLineDesc] = useState("");
  const [lineAmount, setLineAmount] = useState("");
  const [lineKind, setLineKind] = useState<"deposit" | "withdrawal">("deposit");
  const [matchLineId, setMatchLineId] = useState<number | "">("");
  const [matchEntryId, setMatchEntryId] = useState<number | "">("");
  const [editBalance, setEditBalance] = useState("");

  const accounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );
  const bankAccounts = (accounts.data ?? []).filter((a) => a.kind === "BANK");

  const recons = useLoad<BankReconciliation[]>(
    () =>
      apiGet<BankReconciliation[]>(
        `/reconciliation/reconciliations/?company=${companyId}`,
      ),
    [companyId, reloadKey],
  );
  const detail = useLoad<BankReconciliation | null>(
    () =>
      selectedId
        ? apiGet<BankReconciliation>(
            `/reconciliation/reconciliations/${selectedId}/?company=${companyId}`,
          )
        : Promise.resolve(null),
    [selectedId, companyId, reloadKey],
  );
  const selected = detail.data ?? null;
  const summary = selected?.summary ?? null;

  const reload = () => {
    setReloadKey((k) => k + 1);
    setError(null);
    setMsg(null);
  };

  const createRecon = async () => {
    if (!canCreate) return;
    if (!accountId || !statementBalance) {
      setError("اختر حساب البنك وأدخل رصيد كشف البنك.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const created = await apiPost<BankReconciliation>(
        "/reconciliation/reconciliations/",
        {
          treasury_account: accountId,
          year,
          month,
          statement_balance: statementBalance,
        },
      );
      setSelectedId(created.id);
      setMsg("أُنشئت المطابقة.");
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/reconciliation");
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر إنشاء المطابقة.");
    } finally {
      setBusy(false);
    }
  };

  const addLine = async () => {
    if (!selected || !lineAmount) return;
    const amount =
      lineKind === "withdrawal" ? -Math.abs(Number(lineAmount)) : Math.abs(Number(lineAmount));
    if (
      !window.confirm(
        `إضافة بند كشف بتاريخ ${fmtDateDMY(lineDate)} بمبلغ ${fmtMoney(Math.abs(amount))}` +
          ` (${lineKind === "withdrawal" ? "سحب" : "إيداع"})` +
          (lineDesc ? ` — ${lineDesc}` : "") +
          "؟",
      )
    )
      return;
    setBusy(true);
    setError(null);
    try {
      await apiPost(
        `/reconciliation/reconciliations/${selected.id}/statement-lines/`,
        { line_date: lineDate, description: lineDesc, amount },
      );
      setLineDesc("");
      setLineAmount("");
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّرت إضافة البند.");
    } finally {
      setBusy(false);
    }
  };

  const doMatch = async () => {
    if (!selected || !matchLineId || !matchEntryId) return;
    const line = (summary?.statement_lines ?? []).find((l) => l.id === matchLineId);
    if (
      !window.confirm(
        `مطابقة بند الكشف ${line?.description ?? matchLineId}` +
          (line ? ` بمبلغ ${fmtMoney(line.amount)}` : "") +
          ` مع القيد المختار؟ المطابقة تُقصي البند من فرق الكشف.`,
      )
    )
      return;
    setBusy(true);
    setError(null);
    try {
      await apiPost(
        `/reconciliation/reconciliations/${selected.id}/match/`,
        { statement_line: matchLineId, journal_entry: matchEntryId },
      );
      setMatchLineId("");
      setMatchEntryId("");
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّرت المطابقة.");
    } finally {
      setBusy(false);
    }
  };

  const doUnmatch = async (lineId: number) => {
    if (!selected) return;
    if (!window.confirm("فك مطابقة هذا البند؟ سيعود إلى قائمة غير المطابَق.")) return;
    setBusy(true);
    setError(null);
    try {
      await apiPost(`/reconciliation/reconciliations/${selected.id}/unmatch/`, {
        statement_line: lineId,
      });
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر فك المطابقة.");
    } finally {
      setBusy(false);
    }
  };

  const deleteLine = async (lineId: number) => {
    if (!selected || !window.confirm("حذف بند الكشف؟")) return;
    setBusy(true);
    setError(null);
    try {
      await apiDelete(
        `/reconciliation/reconciliations/${selected.id}/statement-lines/${lineId}/`,
      );
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر حذف البند.");
    } finally {
      setBusy(false);
    }
  };

  const doBankLineEntry = async (lineId: number, amount: number) => {
    if (!selected) return;
    const income = amount > 0;
    if (
      !window.confirm(
        income
          ? "تسجيل هذا البند الموجب إيرادًا بنكيًا ومطابقته؟ سيُرحَّل قيد مدين البنك / دائن حساب الإيراد البنكي المربوط."
          : "تسجيل هذا البند السالب رسومًا بنكية ومطابقته؟ سيُرحَّل قيد مدين حساب الرسوم / دائن البنك.",
      )
    )
      return;
    setBusy(true);
    setError(null);
    try {
      await apiPost(
        `/reconciliation/reconciliations/${selected.id}/statement-lines/${lineId}/${income ? "bank-income" : "bank-fee"}/`,
        {},
      );
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر تسجيل البند.");
    } finally {
      setBusy(false);
    }
  };

  const doComplete = async () => {
    if (!selected) return;
    if (
      !window.confirm(
        `إكمال المطابقة يقفل الكشف ولا يُضاف بند أو يُطابَق بعده إلا بإعادة فتح. متابعة؟`,
      )
    )
      return;
    setBusy(true);
    setError(null);
    try {
      await apiPost(
        `/reconciliation/reconciliations/${selected.id}/complete/`,
        {},
      );
      setMsg("اكتملت المطابقة بفرق صفر.");
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر الإكمال.");
    } finally {
      setBusy(false);
    }
  };

  const doReopen = async () => {
    // fix3-ب10: إعادة الفتح بالتسلسل من الأحدث للأقدم قصدًا — فتح
    // قديمة مع أحدث مكتملة يترك فترتين مفتوحتين على رصيد واحد.
    if (!selected || !window.confirm("إعادة فتح المطابقة المكتملة؟ تُفتح المطابقات الأحدث أولًا بالتسلسل.")) return;
    setBusy(true);
    setError(null);
    try {
      await apiPost(
        `/reconciliation/reconciliations/${selected.id}/reopen/`,
        {},
      );
      setMsg("أُعيد فتح المطابقة.");
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّرت إعادة الفتح.");
    } finally {
      setBusy(false);
    }
  };

  const saveBalance = async () => {
    if (!selected || !editBalance) return;
    setBusy(true);
    setError(null);
    try {
      await apiPatch(`/reconciliation/reconciliations/${selected.id}/`, {
        statement_balance: editBalance,
      });
      setEditBalance("");
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر حفظ الرصيد.");
    } finally {
      setBusy(false);
    }
  };

  if (accounts.loading || recons.loading) return <Loading />;
  // فشل تحميل المطابقات كان يُعرض «لا توجد مطابقات بعد» فيبدو الدفتر غير مطابَق.
  if (recons.error || accounts.error)
    return (
      <LoadError
        error={recons.error ?? accounts.error}
        onRetry={() => {
          recons.retry();
          accounts.retry();
        }}
      />
    );
  const unmatchedBook = (summary?.book_items ?? []).filter((i) => !i.matched);
  const unmatchedLines = summary?.unmatched_statement_lines ?? [];

  return (
    <div>
      <PageHeader
        title={isNew ? "مطابقة بنك جديدة" : "مطابقة البنك"}
        subtitle={isNew ? "اختر حساب البنك والشهر — بنود الكشف تُضاف بعد الإنشاء" : "مطابقة شهرية بين كشف البنك والدفاتر — الإكمال بفرق صفر فقط، وبلا أي قيد محاسبي"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/reconciliation">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={error} />
      {msg && <div className="success-box">{msg}</div>}

      {isNew && (
      <Card title="بيانات المطابقة">
        {bankAccounts.length === 0 && (
          <div className="alert alert-warning">
            لا يوجد حساب بنكي بعد. أنشئ حسابًا فرعيًا تحت «البنك» في دليل الحسابات فيظهر هنا تلقائيًا،
            أو أضِفه من شاشة <Link to="/treasury">الخزينة والبنوك</Link>.
          </div>
        )}
        <div className="form-grid">
          <label>
            حساب البنك
            <select
              value={accountId}
              onChange={(e) =>
                setAccountId(e.target.value ? Number(e.target.value) : "")
              }
            >
              <option value="">— اختر —</option>
              {bankAccounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            السنة
            <input
              type="number"
              value={year}
              onChange={(e) => setYear(Number(e.target.value))}
            />
          </label>
          <label>
            الشهر
            <input
              type="number"
              min={1}
              max={12}
              value={month}
              onChange={(e) => setMonth(Number(e.target.value))}
            />
          </label>
          <label>
            رصيد كشف البنك
            <input
              type="number"
              step="0.01"
              value={statementBalance}
              onChange={(e) => setStatementBalance(e.target.value)}
              placeholder="كما في كشف البنك"
            />
          </label>
          <Button variant="primary" type="button" disabled={busy || !canCreate} onClick={createRecon}>
            إنشاء المطابقة
          </Button>
        </div>
      </Card>
      )}

{!isNew && (
        <>
      <Card title="المطابقات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/reconciliation/new">+ مطابقة</CreateLink>
        </div>
        {recons.error ? (
          <LoadError error={recons.error} onRetry={recons.retry} />
        ) : (recons.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد مطابقات بعد." />
        ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rows={recons.data ?? []}
            rowKey={(r) => r.id}
            columns={[
              {
                key: "c0",
                header: "الحساب",
                render: (r) => r.treasury_account_name,
              },
              {
                key: "c1",
                header: "الفترة",
                render: (r) => r.period,
              },
              {
                key: "c2",
                header: "رصيد الكشف",
                numeric: true,
                render: (r) => fmtMoney(r.statement_balance),
              },
              {
                key: "c3",
                header: "الفرق",
                numeric: true,
                render: (r) => r.difference != null ? fmtMoney(r.difference) : "—",
              },
              {
                key: "c4",
                header: "الحالة",
                render: (r) => <DocumentStatusBadge status={r.status} />,
              },
              {
                key: "c5",
                header: "",
                render: (r) => (
                  <>
  <Button variant="outline-secondary" size="sm" type="button" onClick={() => {
      setSelectedId(r.id);
      setError(null);
      setMsg(null);
    }}
  >
    فتح
  </Button>
                  </>
                ),
              },
            ]}
          />
        )}
      </Card>
        </>
      )}

      {selected && (
        <>
          <Card
            title={`مطابقة ${selected.treasury_account_name ?? "—"} — ${selected.period ?? "—"}`}
          >
            {detail.loading ? (
              <Loading />
            ) : summary ? (
              <div>
                {summary.currency_code && (
                  <p className="muted">
                    هذه المطابقة بعملة الحساب ({summary.currency_code}): رصيد الكشف
                    والبنود والفرق كلها بالـ{summary.currency_code}، والرصيد الدفتري
                    محسوب بعملة الحساب من حركات العملة الأجنبية المرحّلة.
                  </p>
                )}
                <div className="form-grid">
                  <span>
                    الرصيد الدفتري: <strong>{fmtMoney(summary.book_balance)}</strong>
                    {summary.currency_code ? ` ${summary.currency_code}` : ""}
                  </span>
                  <span>
                    إيداعات بالطريق:{" "}
                    <strong>{fmtMoney(summary.deposits_in_transit)}</strong>
                  </span>
                  <span>
                    شيكات معلّقة:{" "}
                    <strong>{fmtMoney(summary.outstanding_cheques)}</strong>
                  </span>
                  <span>
                    الرصيد المعدّل:{" "}
                    <strong>{fmtMoney(summary.adjusted_balance)}</strong>
                  </span>
                  <span>
                    رصيد الكشف:{" "}
                    <strong>{fmtMoney(summary.statement_balance)}</strong>
                  </span>
                  <span>
                    الفرق:{" "}
                    <strong
                      style={{
                        color:
                          Number(summary.difference) === 0
                            ? "var(--success)"
                            : "var(--danger)",
                      }}
                    >
                      {fmtMoney(summary.difference)}
                    </strong>
                  </span>
                </div>
                {Number(summary.statement_lines_total) !== 0 &&
                  Number(summary.statement_balance) !==
                    Number(summary.statement_lines_total) && (
                    <p className="muted">
                      تنبيه: مجموع بنود الكشف المدخلة (
                      {fmtMoney(summary.statement_lines_total)}) لا يساوي رصيد
                      الكشف المدخَل — راجع البنود قبل الإكمال.
                    </p>
                  )}
                {selected.status === "DRAFT" && (
                  <div className="form-grid">
                    <label>
                      تعديل رصيد الكشف
                      <input
                        type="number"
                        step="0.01"
                        value={editBalance}
                        onChange={(e) => setEditBalance(e.target.value)}
                        placeholder={String(selected.statement_balance)}
                      />
                    </label>
                    <Button variant="outline-secondary" size="sm" type="button" disabled={busy || !editBalance} onClick={saveBalance}>
                      حفظ الرصيد
                    </Button>
                  </div>
                )}
                {summary.blockers.length > 0 && (
                  <div className="error-box">
                    <strong>موانع الإكمال:</strong>
                    {summary.blockers.map((b) => (
                      <div key={b.kind}>
                        {b.title} ({b.count}):{" "}
                        {b.items
                          .map((i) => (i.detail ? `${i.label} — ${i.detail}` : i.label))
                          .join("، ")}
                        {b.kind === "foreign_manual_entries" && (
                          <div className="muted">
                            قيود مسجّلة على حساب البنك بعملة الشركة ولا يمكن
                            مقارنتها بكشف بعملة الحساب — اعكسها أو سجّلها على
                            حساب بعملة الشركة، ثم أعد المطابقة.
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
                {(summary.exceptions ?? []).length > 0 && (
                  <div className="error-box">
                    <strong>مستندات بلا قيد محاسبي (استثناءات لا فروق مطابقة):</strong>
                    {(summary.exceptions ?? []).map((x) => (
                      <div key={`${x.document}-${x.date}`}>
                        {x.cheque ? <Link to={`/documents/cheque/${x.cheque}`}>{x.document}</Link> : x.document} —{" "}
                        {x.date} — {fmtMoney(x.amount)}: {x.detail}
                      </div>
                    ))}
                  </div>
                )}
                {unmatchedLines.length > 0 && (
                  <div className="error-box">
                    <strong>بنود كشف بلا أثر في الدفاتر:</strong>{" "}
                    {unmatchedLines
                      .map((l) => `${l.description || "بند"} (${fmtMoney(l.amount)})`)
                      .join("، ")}{" "}
                    — سجّلها في الدفاتر أولًا حتى يصبح الفرق صفرًا.
                  </div>
                )}
                <div className="form-grid">
                  {selected.status === "DRAFT" ? (
                    <Button variant="primary" type="button" disabled={busy || !canManage || !summary.can_complete} onClick={doComplete}>
                      إكمال المطابقة
                    </Button>
                  ) : (
                    <Button variant="primary" type="button" disabled={busy || !canManage} onClick={doReopen}>
                      إعادة فتح المطابقة
                    </Button>
                  )}
                  {!summary.can_complete && selected.status === "DRAFT" && (
                    <span className="muted">
                      الإكمال متاح فقط عند فرق صفر وبلا موانع.
                    </span>
                  )}
                </div>
              </div>
            ) : (
              <p className="muted">تعذّر تحميل الملخص.</p>
            )}
          </Card>

          {selected.status === "DRAFT" && (
            <StatementImportPanel
              reconciliationId={selected.id}
              canEdit={canEdit}
              onDone={reload}
            />
          )}

          {selected.status === "DRAFT" && (
            <Card title="إضافة بند كشف">
              <div className="form-grid">
                <label>
                  التاريخ
                  <DateInput value={lineDate} onChange={setLineDate} />
                </label>
                <label>
                  البيان
                  <input
                    value={lineDesc}
                    onChange={(e) => setLineDesc(e.target.value)}
                    placeholder="مثال: إيداع عميل / مصاريف بنكية"
                  />
                </label>
                <label>
                  النوع
                  <select
                    value={lineKind}
                    onChange={(e) =>
                      setLineKind(e.target.value as "deposit" | "withdrawal")
                    }
                  >
                    <option value="deposit">إيداع (+)</option>
                    <option value="withdrawal">سحب (−)</option>
                  </select>
                </label>
                <label>
                  المبلغ
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    value={lineAmount}
                    onChange={(e) => setLineAmount(e.target.value)}
                  />
                </label>
                <Button variant="primary" type="button" disabled={busy || !lineAmount} onClick={addLine}>
                  إضافة البند
                </Button>
              </div>
            </Card>
          )}

          <Card title="بنود الكشف">
            {(summary?.statement_lines ?? []).length === 0 ? (
              <EmptyState title="لا توجد بنود كشف بعد — أضف بنود الكشف يدويًا." />
            ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rows={summary?.statement_lines ?? []}
            rowKey={(l) => l.id}
            columns={[
              {
                key: "c0",
                header: "التاريخ",
                render: (l) => fmtDateDMY(l.line_date),
              },
              {
                key: "c1",
                header: "البيان",
                render: (l) => l.description || "—",
              },
              {
                key: "c2",
                header: "المبلغ",
                numeric: true,
                render: (l) => fmtMoney(l.amount),
              },
              {
                key: "c3",
                header: "القيد المطابَق",
                // رقم القيد المطابَق كان نصًّا لا يُفتح: صار رابطًا يفتح القيد
                // في شاشة القيود (قاعدة أحمد: كل عملية ليها قيد يبان منها).
                render: (l) =>
                  l.matched_entry_number ? (
                    <Link
                      className="btn btn-outline-secondary btn-sm"
                      to={`/accounting/journals?search=${encodeURIComponent(l.matched_entry_number)}`}
                      title="فتح القيد في شاشة القيود"
                    >
                      {l.matched_entry_number}
                    </Link>
                  ) : (
                    "غير مطابَق"
                  ),
              },
              {
                key: "c4",
                header: "الفواتير",
                render: (l) => (
                  <>
  {(l.invoices ?? []).length === 0 ? (
    "—"
  ) : (
    (l.invoices ?? []).map((inv) => (
      <div key={`${inv.source}-${inv.document_id}-${inv.invoice_id}`}>
        <Link
          to={
            inv.invoice_side === "sales"
              ? `/retail/invoices/${inv.invoice_id}`
              : `/purchasing/invoices/${inv.invoice_id}`
          }
        >
          {inv.invoice_number || `#${inv.invoice_id}`}
        </Link>
        <span className="text-muted" style={{ fontSize: "0.75rem" }}>
          {" "}
          {INVOICE_STATUS_AR[inv.invoice_status ?? ""] ?? inv.invoice_status}
        </span>
      </div>
    ))
  )}
                  </>
                ),
              },
              {
                key: "c5",
                header: "",
                render: (l) => (
                  <>
  {selected.status === "DRAFT" && (
    <>
      {l.matched_entry ? (
        <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={() => doUnmatch(l.id)}
        >
          فك المطابقة
        </Button>
      ) : (
        <>
          <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={() => doBankLineEntry(l.id, Number(l.amount))}
          >
            {Number(l.amount) > 0 ? "إيراد بنكي" : "رسوم بنكية"}
          </Button>{" "}
          <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={() => deleteLine(l.id)}
          >
            حذف
          </Button>
        </>
      )}
    </>
  )}
                  </>
                ),
              },
            ]}
          />
            )}
            {selected.status === "DRAFT" && unmatchedLines.length > 0 && unmatchedBook.length > 0 && (
              <div className="form-grid">
                <label>
                  بند الكشف
                  <select
                    value={matchLineId}
                    onChange={(e) =>
                      setMatchLineId(e.target.value ? Number(e.target.value) : "")
                    }
                  >
                    <option value="">— اختر —</option>
                    {unmatchedLines.map((l) => (
                      <option key={l.id} value={l.id}>
                        {fmtDateDMY(l.line_date)} — {l.description || "بند"} (
                        {fmtMoney(l.amount)})
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  القيد الدفتري
                  <select
                    value={matchEntryId}
                    onChange={(e) =>
                      setMatchEntryId(e.target.value ? Number(e.target.value) : "")
                    }
                  >
                    <option value="">— اختر —</option>
                    {unmatchedBook.map((i) => (
                      <option key={i.entry_id} value={i.entry_id}>
                        {i.number} — {fmtDateDMY(i.entry_date)} ({fmtMoney(i.amount)})
                        {i.carried ? " — معلّق سابق" : ""}
                      </option>
                    ))}
                  </select>
                </label>
                <Button variant="primary" type="button" disabled={busy || !matchLineId || !matchEntryId} onClick={doMatch}>
                  طابِق
                </Button>
              </div>
            )}
          </Card>

          <Card title="القيود الدفترية على حساب البنك">
            {(summary?.book_items ?? []).length === 0 ? (
              <EmptyState title="لا توجد قيود دفترية على الحساب في هذه الفترة." />
            ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rows={summary?.book_items ?? []}
            rowKey={(_i, idx) => idx}
            columns={[
              {
                key: "c0",
                header: "القيد",
                render: (i) => i.number,
              },
              {
                key: "c1",
                header: "التاريخ",
                render: (i) => fmtDateDMY(i.entry_date),
              },
              {
                key: "c2",
                header: "البيان",
                render: (i) => i.description || "—",
              },
              {
                key: "c3",
                header: "مدين",
                numeric: true,
                render: (i) => fmtMoney(i.debit),
              },
              {
                key: "c4",
                header: "دائن",
                numeric: true,
                render: (i) => fmtMoney(i.credit),
              },
              {
                key: "c5",
                header: "المطابقة",
                render: (i) => (
                  <>
  {i.matched
    ? "مطابَق"
    : i.carried
      ? "معلّق سابق — غير مطابَق"
      : "غير مطابَق"}
                  </>
                ),
              },
            ]}
          />
            )}
            {(selected.carried_items ?? []).length > 0 && (
              <p className="muted">
                بنود معلّقة رحّلتها هذه المطابقة عند إكمالها:{" "}
                {(selected.carried_items ?? [])
                  .map((c) => `${c.entry_number} (${fmtMoney(c.amount)})`)
                  .join("، ")}
              </p>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
