import { useEffect, useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  clearApiCache,
  companyIdOf,
  fmtMoney,
  type CustomerAdvance,
  type CustomerReceipt,
  type SalesInvoice,
} from "../api";
import { useAuth } from "../auth";
import { hasAnyPerm, usePermissions } from "../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, CreateLink, PaymentStatusBadge } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { today, useLookups } from "./commercial";
import { PrintDocumentButton } from "../components/PrintDocumentButton";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { DocumentHistoryPanel } from "../components/DocumentHistory";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { RowActions } from "../components/RowActions";
import { rowLinkProps } from "../components/DocumentView";
import { SearchSelect } from "../components/SearchSelect";

/** مفتاح عدم تكرار لإيصال العميل (ضغطتان/إعادة إرسال = إيصال واحد). */
function newReceiptKey(): string {
  const cryptoObj = globalThis.crypto as Crypto | undefined;
  if (cryptoObj?.randomUUID) return cryptoObj.randomUUID();
  return `rcpt-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export default function CustomerReceiptsPage() {
  const [historyDoc, setHistoryDoc] = useState<{ id: number; number?: string | null; display_number?: string | null } | null>(null);
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // إيصال عميل: يُقبل بصلاحية التجزئة أو بصلاحية الشراكات (بديل إضافي).
  const canCreate = hasAnyPerm(hasPerm, ["retail:create", "partners:create"]);
  const canReverse = hasAnyPerm(hasPerm, ["retail:reverse", "partners:reverse"]);
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/retail/receipts/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  // فلتر الحالة (طلب أحمد ٢٨/١٢): القوايم كانت بلا فلتر حالة خالص.
  const [statusFilter, setStatusFilter] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // مفتاح الإيصال: يُولَّد مع بدء نموذج جديد، ويثبت على إعادة الإرسال/الخطأ،
  // ويتبدّل بعد نجاح الحفظ فقط — فدبل-كليك أو retry شبكة لا ينشئ إيصالين
  // ولا سلفتين ولا حركتي خزينة.
  const [receiptKey, setReceiptKey] = useState(() => newReceiptKey());
  const prefill = (() => {
    const q = new URLSearchParams(window.location.search);
    const invoiceId = Number(q.get("invoice") ?? 0) || null;
    const amountValue = q.get("amount") ?? "";
    return { invoiceId, customer: q.get("customer") ?? "", amount: amountValue,
      allocate: invoiceId && Number(amountValue) > 0 ? Number(amountValue) : null };
  })();
  const [customer, setCustomer] = useState(prefill.customer);
  const [branch, setBranch] = useDefaultBranch();
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [receiptDate, setReceiptDate] = useState(today());
  const [amount, setAmount] = useState(prefill.amount);
  // نسبة ضريبة المخرجات على الزائد عن المستحق (الدفعة المقدمة).
  // فاضية = الخادم يستنبطها: نسبة فواتير الإيصال، ثم آخر فاتورة للعميل.
  const [taxRate, setTaxRate] = useState("");
  const [notes, setNotes] = useState("");
  // سداد مجموعة فواتير (الحزمة ب): تخصيص مخزَّن على فواتير محددة.
  const [allocations, setAllocations] = useState<Record<number, number>>(
    prefill.invoiceId && prefill.allocate ? { [prefill.invoiceId]: prefill.allocate } : {},
  );
  // المبلغ الأجنبي المسدد من كل فاتورة أجنبية: الخادم يقبل amount_fc
  // ويستخدمه لتحديد القيمة الدفترية للجزء المسدد. بلا إرساله كان السداد
  // يُقيَّم بسعر الصرف في تاريخ التحصيل، فيختلف عن سعر الفاتورة.
  const [allocationsFc, setAllocationsFc] = useState<Record<number, string>>({});
  const currencies = useLoad<{
    base_currency: { id: number; code: string };
    currencies: { id: number; code: string }[];
  }>(
    () =>
      apiGet<{ base_currency: { id: number; code: string }; currencies: { id: number; code: string }[] }>(
        `/currency/list/?company=${companyId}`,
      ),
    [companyId],
  );
  const baseCurrencyId = currencies.data?.base_currency?.id ?? null;
  const currencyCode = (id: number | null | undefined) =>
    (currencies.data?.currencies ?? []).find((c) => Number(c.id) === Number(id))?.code ?? "";
  /** فاتورة بعملة غير عملة الشركة — تحتاج المبلغ الأجنبي مع التخصيص. */
  const isForeignInvoice = (inv: SalesInvoice) =>
    baseCurrencyId != null && inv.currency != null && Number(inv.currency) !== Number(baseCurrencyId);

  const openInvoices = useLoad<SalesInvoice[]>(
    () =>
      customer
        ? apiGet<SalesInvoice[]>(
            `/retail/invoices/?company=${companyId}&customer=${customer}&status=POSTED&for_allocation=1`,
          )
        : Promise.resolve([] as SalesInvoice[]),
    [companyId, customer],
  );
  const openList = (openInvoices.data ?? []).filter(
    (inv) => Number(inv.remaining_amount ?? 0) > 0,
  );
  // مقدمات العميل المتاحة (بند ١): القبض لا يُمنع، لكن المحاسب لازم يشوف
  // الفلوس القديمة قبل ما يقبض نقدًا جديدًا — وإلا تكرر التحصيل صامتًا.
  const openAdvances = useLoad<CustomerAdvance[]>(
    async () => {
      if (!customer) return [];
      const list = await apiGet<CustomerAdvance[]>(
        `/retail/customer-advances/?company=${companyId}&customer=${customer}`,
      );
      const exhausted = new Set(["ALLOCATED", "REFUNDED", "REVERSED"]);
      return list.filter((row) => Number(row.remaining_amount ?? 0) > 0 && !exhausted.has(row.status ?? ""));
    },
    [companyId, customer],
  );
  const availableAdvanceRows = openAdvances.data ?? [];
  const availableAdvanceTotal = availableAdvanceRows.reduce(
    (sum, row) => sum + Number(row.remaining_amount ?? 0),
    0,
  );
  const advanceWarning =
    availableAdvanceTotal > 0
      ? `العميل عنده مقدمة غير مخصصة ${fmtMoney(availableAdvanceTotal)} — ${availableAdvanceRows
          .map((row) => `${row.number ?? row.id} (${fmtMoney(Number(row.remaining_amount ?? 0))})`)
          .join("، ")}. خصصها على الفاتورة بدل قبض نقدي جديد، وإلا بقيت رصيدًا دائنًا.`
      : null;
  // التعبئة المسبقة مرة واحدة: بعد وصول فواتير العميل، تُختار الفاتورة
  // المطلوبة ويُملأ مبلغها المتبقي في سطر التخصيص ومبلغ الإيصال.
  const [prefillDone, setPrefillDone] = useState(false);
  useEffect(() => {
    if (!isNew || prefillDone || !prefill.invoiceId) return;
    const list = openInvoices.data ?? [];
    if (!list.length) return;
    const target = list.find((inv) => inv.id === prefill.invoiceId);
    if (!target) {
      setPrefillDone(true);
      return;
    }
    const remaining = Number(target.remaining_amount ?? 0);
    // مبلغ صريح في الرابط (?amount=) يتقدّم على المتبقي — ما نكتبلوش فوقه.
    if (remaining > 0 && !prefill.allocate) {
      setAllocations((prev) => ({ ...prev, [target.id]: remaining }));
      setAmount((prev) => prev || String(remaining));
    }
    setPrefillDone(true);
  }, [isNew, prefillDone, prefill, openInvoices.data]);

  const allocatedTotal = Object.values(allocations).reduce((s, v) => s + (v || 0), 0);
  const hasAllocations = Object.keys(allocations).length > 0;

  const toggleInvoice = (inv: SalesInvoice, checked: boolean) => {
    setAllocations((prev) => {
      const next = { ...prev };
      if (checked) {
        next[inv.id] = Number(inv.remaining_amount ?? 0);
      } else {
        delete next[inv.id];
      }
      return next;
    });
    setAllocationsFc((prev) => {
      const next = { ...prev };
      if (checked && isForeignInvoice(inv)) {
        // الافتراضي: نصيب المتبقي من إجمالي الفاتورة بالأجنبي.
        const total = Number(inv.total ?? 0);
        const totalFc = Number(inv.total_fc ?? 0);
        const remaining = Number(inv.remaining_amount ?? 0);
        next[inv.id] = total > 0 ? (totalFc * remaining / total).toFixed(2) : "";
      } else {
        delete next[inv.id];
      }
      return next;
    });
  };

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    return `/retail/customer-receipts/?${q.toString()}`;
  };
  const receipts = useLoad<CustomerReceipt[]>(
    () => apiGet<CustomerReceipt[]>(listUrl()),
    [companyId, debouncedSearch, dateFrom, dateTo],
  );
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  // أقدم تاريخ مسموح لسند القبض: آخر سند مُرقَّم. الخادم يرفض ما قبله بعد
  // الحفظ، فالتحذير يظهر تحت خانة التاريخ قبل الحفظ.
  const lastReceipt = useLoad<{ last_date: string | null }>(
    () => apiGet<{ last_date: string | null }>("/core/last-numbered-date/?kind=customer_receipt"),
    [companyId],
  );
  const minReceiptDate = lastReceipt.data?.last_date ?? "";

  /** عكس الإيصال: يُلغي القيد ويردّ حركة الخزينة ويعيد ذمة الفواتير. */
  const reverseReceipt = async (receipt: CustomerReceipt) => {
    const label = receipt.number ?? receipt.id;
    if (
      !window.confirm(
        `عكس إيصال القبض ${label} بمبلغ ${fmtMoney(receipt.amount)}؟ سيُلغى قيد التحصيل وتُردّ الحركة من الخزينة وتعود ذمة الفواتير كما كانت قبل الإيصال.`,
      )
    ) {
      return;
    }
    setActionError(null);
    setBusyId(receipt.id);
    try {
      await apiPost<CustomerReceipt>(`/retail/customer-receipts/${receipt.id}/reverse/`, {});
      receipts.setData(await apiGet<CustomerReceipt[]>(listUrl()));
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر عكس الإيصال");
    } finally {
      setBusyId(null);
    }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!customer) return setFormError("اختر العميل.");
    if (!branch) return setFormError("اختر الفرع.");
    if (!treasuryAccount) return setFormError("اختر حساب الخزينة / البنك.");
    if (!(Number(amount) > 0)) return setFormError("أدخل مبلغًا صحيحًا أكبر من صفر.");
    // الباقي غير الموزَّع يبقى على الحساب (دفعة مقدمة) — مسموح ومقصود؛
    // المرفوض أن يتجاوز التوزيع مبلغ الإيصال.
    if (allocatedTotal > Number(amount) + 0.009) {
      return setFormError(
        `مجموع التخصيصات (${allocatedTotal}) أكبر من مبلغ الإيصال (${amount}).`,
      );
    }
    const missingFc = openList.find(
      (inv) => inv.id in allocations && isForeignInvoice(inv) && !(Number(allocationsFc[inv.id]) > 0),
    );
    if (missingFc) {
      return setFormError(`أدخل المبلغ الأجنبي المسدد من الفاتورة ${missingFc.number ?? missingFc.id}.`);
    }
    setFormError(null);
    setSaving(true);
    try {
      const saved = await apiPost<CustomerReceipt>("/retail/customer-receipts/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        customer: customer ? Number(customer) : null,
        treasury_account: treasuryAccount ? Number(treasuryAccount) : null,
        receipt_date: receiptDate,
        amount: Number(amount),
        tax_rate: taxRate === "" ? undefined : Number(taxRate),
        notes: notes || undefined,
        allocations_input: hasAllocations
          ? Object.entries(allocations).map(([invoice, amt]) => ({
              invoice: invoice ? Number(invoice) : null,
              amount: amt,
              amount_fc: allocationsFc[Number(invoice)] ? Number(allocationsFc[Number(invoice)]) : null,
            }))
          : undefined,
        // المستخدم وزّع بنفسه: الباقي على الحساب لا FIFO على فواتير لم يخترها.
        manual_allocations: hasAllocations,
        idempotency_key: receiptKey,
      });
      // إيصال جديد بعد النجاح: مفتاح جديد، فلا يُعاد استخدام مفتاح إيصال محفوظ.
      setReceiptKey(newReceiptKey());
      setAmount("");
      setTaxRate("");
      setNotes("");
      setAllocations({});
      setAllocationsFc({});
      receipts.setData(await apiGet<CustomerReceipt[]>(listUrl()));
      // الزائد عن المستحق صار دفعة مقدمة: تنبيه صريح قبل مغادرة الشاشة
      // (القرار: لا نرفض نقدًا استلمه المستخدم، لكن لا نمرّره بصمت).
      // تحذير الخادم بعد الحفظ: الزائد دفعة مقدمة، ومقدمة قديمة غير مخصصة
      // للعميل — التنبيه قبل مغادرة الشاشة حتى لا يتكرر التحصيل صامتًا.
      const serverWarnings = [saved.warning_ar, ...(saved.warnings ?? [])].filter(
        (line): line is string => Boolean(line),
      );
      if (serverWarnings.length > 0) window.alert(serverWarnings.join("\n\n"));
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      if (prefill.invoiceId) {
        clearApiCache();
        navigate(`/retail/invoices/${prefill.invoiceId}`);
      } else {
        navigate("/retail/receipts");
      }
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الإيصال");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "إيصال عميل جديد" : "إيصالات العملاء"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "تحصيلات من العملاء تخصم من مستحقاتهم"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/receipts">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات الإيصال">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <SearchSelect
                label="العميل"
                required
                value={customer}
                onChange={(v) => {
                  setCustomer(v);
                  // تخصيصات العميل السابق لا تخص العميل الجديد؛ كانت تبقى
                  // مخفية وتُرسل وتدخل في المجموع.
                  setAllocations({});
                  setAllocationsFc({});
                }}
                emptyLabel={null}
                placeholder="اكتب الاسم أو الموبايل"
                options={(lookups.customers.data ?? []).map((c) => ({
                  value: String(c.id),
                  label: c.name,
                  extra: [c.phone, c.tax_number].filter(Boolean).join(" "),
                }))}
              />
              <label className="field">
                <span>الفرع *</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>{b.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>حساب الخزينة / البنك *</span>
                <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)} required>
                  <option value="">— اختر الحساب —</option>
                  {(lookups.treasury.data ?? []).map((t) => (
                    <option key={t.id} value={String(t.id)}>
                      {t.name} ({t.kind})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={receiptDate} onChange={(v) => setReceiptDate(v)} required />
                {minReceiptDate && receiptDate && receiptDate < minReceiptDate && (
                  <p className="form-warning" style={{ color: "#b02a37", margin: "0.25rem 0 0" }}>
                    التاريخ أقدم من آخر سند قبض مُرقَّم ({fmtDateDMY(minReceiptDate)}) — أقدم تاريخ مسموح {fmtDateDMY(minReceiptDate)}.
                  </p>
                )}
              </label>
              <label className="field">
                <span>المبلغ *</span>
                <input type="number" step="0.01" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} required />
              </label>
              {advanceWarning && (
                <p className="form-warning" style={{ color: "#b02a37", margin: 0 }}>
                  {advanceWarning}
                </p>
              )}
              <label className="field">
                <span>ضريبة المخرجات على الزائد %</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="100"
                  value={taxRate}
                  onChange={(e) => setTaxRate(e.target.value)}
                  placeholder="تلقائي"
                />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            <p className="muted small">
              الباقي غير الموزَّع يبقى رصيدًا دائنًا للعميل (دفعة مقدمة) — قبض العميل بلا فواتير مفتوحة مسموح.
              والزائد عن المستحق «أداء ثمن» لتوريد قادم، فتستحق ضريبته يوم القبض: اترك النسبة فاضية ليأخذها
              من فواتير الإيصال أو آخر فاتورة للعميل، أو اكتبها لتتغلب على الاثنين.
            </p>
            {customer && (
              <>
                <h3 className="sub-title">سداد فواتير محددة (اختياري — تخصيص مخزَّن)</h3>
                {openInvoices.loading ? (
                  <Loading />
                ) : openList.length === 0 ? (
                  <EmptyState title="لا توجد فواتير مرحّلة مفتوحة لهذا العميل." />
                ) : (
                  <div className="table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th></th>
                          <th>الفاتورة</th>
                          <th>التاريخ</th>
                          <th className="num">الإجمالي</th>
                          <th className="num">المتبقي</th>
                          <th className="num">المبلغ المخصص</th>
                        </tr>
                      </thead>
                      <tbody>
                        {openList.map((inv) => {
                          const checked = inv.id in allocations;
                          return (
                            <tr key={inv.id}>
                              <td>
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={(e) => toggleInvoice(inv, e.target.checked)}
                                />
                              </td>
                              <td>{inv.number ?? inv.id}</td>
                              <td className="nowrap">{fmtDateDMY(inv.invoice_date)}</td>
                              <td className="num">{fmtMoney(inv.total)}</td>
                              <td className="num">{fmtMoney(Number(inv.remaining_amount ?? 0))}</td>
                              <td>
                                {checked && (
                                  <div style={{ display: "grid", gap: "0.25rem" }}>
                                    <input
                                      type="number"
                                      step="0.01"
                                      min="0"
                                      max={Number(inv.remaining_amount ?? 0)}
                                      value={allocations[inv.id] ?? ""}
                                      onChange={(e) =>
                                        setAllocations((prev) => ({
                                          ...prev,
                                          [inv.id]: Number(e.target.value),
                                        }))
                                      }
                                    />
                                    {isForeignInvoice(inv) && (
                                      <input
                                        type="number"
                                        step="0.01"
                                        min="0"
                                        required
                                        aria-label={`المبلغ الأجنبي للفاتورة ${inv.number ?? inv.id}`}
                                        placeholder={`المبلغ بالأجنبي ${currencyCode(inv.currency)} *`}
                                        value={allocationsFc[inv.id] ?? ""}
                                        onChange={(e) =>
                                          setAllocationsFc((prev) => ({
                                            ...prev,
                                            [inv.id]: e.target.value,
                                          }))
                                        }
                                      />
                                    )}
                                  </div>
                                )}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
                {hasAllocations && (
                  <p>
                    مجموع التخصيصات: <strong>{fmtMoney(allocatedTotal)}</strong>{" "}
                    <Button variant="primary" size="sm" type="button" onClick={() => setAmount(String(allocatedTotal))}
                    >
                      تعبئة المبلغ من التخصيصات
                    </Button>
                  </p>
                )}
              </>
            )}
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ الإيصال"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/retail/receipts">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="قائمة الإيصالات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/retail/receipts/new">+ جديد</CreateLink>
        </div>
        <ListFilters
            statusOptions={[
              { value: "POSTED", label: "مرحّل" },
              { value: "REVERSED", label: "معكوس" },
            ]}
            status={statusFilter}
            onStatusChange={setStatusFilter}
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الإيصال أو اسم العميل…"
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(receipts.data ?? []).length}
          onClear={() => {
            setSearch("");
            setDateFrom("");
            setDateTo("");
          }}
        />
        <ErrorBox message={actionError} />
        {receipts.loading ? (
          <Loading />
        ) : receipts.error ? (
          <ErrorBox message={receipts.error} />
        ) : (receipts.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد إيصالات بعد." />
        ) : (
          <DataTable<CustomerReceipt>
            rows={(receipts.data ?? []).filter((row) =>
              statusFilter ? String(row.status ?? "").toUpperCase() === statusFilter.toUpperCase() : true,
            )}
            rowKey={(r) => r.id}
            searchable={false}
            rowProps={(r) => rowLinkProps(`/retail/receipts/${r.id}`, navigate)}
            columns={[
              {
                key: "number",
                header: "الرقم",
                width: "8.5rem",
                render: (r) => <Link to={`/retail/receipts/${r.id}`}>{r.number ?? r.id}</Link>,
              },
              {
                key: "receipt_date",
                header: "التاريخ",
                date: true,
                render: (r) => fmtDateDMY(r.receipt_date),
              },
              {
                key: "customer",
                header: "العميل",
                emphasis: "name",
                render: (r) => r.customer_name ?? "—",
                // الحقول الزايدة (حساب الخزينة، الفواتير المسددة، الملاحظات)
                // تنزل سطر تفاصيل تحت اسم العميل بدل أعمدة في الصف: معيار
                // الجداول — الصف يبقى خمسة أعمدة وارتفاعه ثابت.
                secondary: (r) => {
                  const allocations = r.allocations ?? [];
                  return (
                    <span className="muted small">
                      {r.treasury_account_name ?? "—"}
                      {" · "}
                      {allocations.length > 0
                        ? allocations.map((a, index) => (
                            <span key={a.id ?? index}>
                              {index > 0 ? "، " : ""}
                              <Link to={`/retail/invoices/${a.invoice}`}>
                                {a.invoice_number ?? a.invoice}
                              </Link>
                              : {fmtMoney(a.amount)}{" "}
                              <PaymentStatusBadge status={a.invoice_payment_status} />
                            </span>
                          ))
                        : "بلا فواتير مسددة"}
                      {r.notes ? ` — ${r.notes}` : ""}
                    </span>
                  );
                },
              },
              {
                key: "amount",
                header: "المبلغ",
                numeric: true,
                render: (r) => fmtMoney(r.amount),
              },
              {
                key: "status",
                header: "الحالة",
                render: (r) =>
                  r.status === "REVERSED" ? (
                    <StatusBadge tone="red">معكوس</StatusBadge>
                  ) : (
                    <StatusBadge tone="green">مرحّل</StatusBadge>
                  ),
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (r) => (
                  <RowActions primary={<PrintDocumentButton docType="customer_receipt" id={r.id} />}>
                    <Button variant="secondary" size="sm" type="button" onClick={() => setHistoryDoc(historyDoc?.id === r.id ? null : r)}>
                      سجل
                    </Button>
                    {canReverse && r.status !== "REVERSED" && (
                      <Button variant="outline-danger" size="sm" type="button" disabled={busyId === r.id} onClick={() => void reverseReceipt(r)}>
                        {busyId === r.id ? "جارٍ العكس…" : "عكس"}
                      </Button>
                    )}
                  </RowActions>
                ),
              },
            ]}
          />
        )}
      </Card>
        </>
      )}
      {historyDoc && (
        <Card title={`سجل إيصال القبض رقم ${historyDoc.number ?? historyDoc.id}`}>
          <DocumentHistoryPanel endpoint={`/retail/customer-receipts/${historyDoc.id}/history/`} />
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