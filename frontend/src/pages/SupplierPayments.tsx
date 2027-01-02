import { useEffect, useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPostNoBody,
  companyIdOf,
  fmtMoney,
  type PurchaseInvoice,
  type SupplierPayment,
} from "../api";
import { useAuth } from "../auth";
import { hasAnyPerm, usePermissions } from "../permissions";
import { CreatePermissionNotice, Card, DataTable, DocumentStatusBadge, ErrorBox, Loading, PageHeader, useLoad, CreateLink, PaymentStatusBadge } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { today, useLookups } from "./commercial";
import { PrintDocumentButton } from "../components/PrintDocumentButton";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { DocumentHistoryPanel } from "../components/DocumentHistory";
import { rowLinkProps } from "../components/DocumentView";
import { Button } from "../components/Button";
import { RowActions } from "../components/RowActions";
import { EmptyState } from "../components/EmptyState";
import { SearchSelect } from "../components/SearchSelect";

export default function SupplierPaymentsPage() {
  const [historyDoc, setHistoryDoc] = useState<{ id: number; number?: string | null; display_number?: string | null } | null>(null);
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // Creating a supplier payment requires purchasing:post on the backend.
  // مدفوعات الموردين: مشتريات أو شراكات (بديل إضافي).
  const canCreate = hasAnyPerm(hasPerm, ["purchasing:post", "partners:post"]);
  // Reversing one maps to purchasing:post too (SupplierPaymentViewSet).
  const canReverse = hasAnyPerm(hasPerm, ["purchasing:post", "partners:post"]);
  // حذف المسودة (دفعة لم تُرحّل بعد) — منفصل عن صلاحية العكس.
  const canDelete = hasAnyPerm(hasPerm, ["purchasing:delete", "partners:delete"]);
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/purchasing/payments/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [supplier, setSupplier] = useState("");
  const [branch, setBranch] = useDefaultBranch();
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [paymentDate, setPaymentDate] = useState(today());
  const [amount, setAmount] = useState("");
  const [notes, setNotes] = useState("");
  const [draft, setDraft] = useState(false);
  const [outstanding, setOutstanding] = useState<number | null>(null);
  const [outstandingError, setOutstandingError] = useState<string | null>(null);
  // سداد مجموعة فواتير (الحزمة ب): تخصيص مخزَّن على فواتير محددة.
  const [allocations, setAllocations] = useState<Record<number, number>>({});
  // المبلغ الأجنبي المسدد من كل فاتورة أجنبية (amount_fc): الخادم يبني به
  // القيمة الدفترية للجزء المسدد؛ بلا إرساله يُقيَّم السداد بسعر تاريخ
  // الدفع لا بسعر الفاتورة.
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
  const isForeignInvoice = (inv: PurchaseInvoice) =>
    baseCurrencyId != null && inv.currency != null && Number(inv.currency) !== Number(baseCurrencyId);

  const openInvoices = useLoad<PurchaseInvoice[]>(
    () =>
      supplier
        ? apiGet<PurchaseInvoice[]>(
            `/purchasing/invoices/?company=${companyId}&supplier=${supplier}&status=POSTED&for_allocation=1`,
          )
        : Promise.resolve([] as PurchaseInvoice[]),
    [companyId, supplier],
  );
  const openList = (openInvoices.data ?? []).filter(
    (inv) => Number(inv.remaining_amount ?? 0) > 0,
  );
  const allocatedTotal = Object.values(allocations).reduce((s, v) => s + (v || 0), 0);
  const hasAllocations = Object.keys(allocations).length > 0;

  const toggleInvoice = (inv: PurchaseInvoice, checked: boolean) => {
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
    return `/purchasing/payments/?${q.toString()}`;
  };
  const payments = useLoad<SupplierPayment[]>(
    () => apiGet<SupplierPayment[]>(listUrl()),
    [companyId, debouncedSearch, dateFrom, dateTo],
  );
  // أقدم تاريخ مسموح لدفعة المورّد: آخر دفعة مُرقَّمة — تنبيه تحت خانة التاريخ قبل الحفظ.
  const lastPayment = useLoad<{ last_date: string | null }>(
    () => apiGet<{ last_date: string | null }>("/core/last-numbered-date/?kind=supplier_payment"),
    [companyId],
  );
  const minPaymentDate = lastPayment.data?.last_date ?? "";
  const [reversingId, setReversingId] = useState<number | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [listError, setListError] = useState<string | null>(null);

  const deleteDraft = async (p: SupplierPayment) => {
    const label = p.number ?? `#${p.id}`;
    if (!window.confirm(`حذف مسودة دفعة المورد ${label} نهائيًا؟ لا يمكن التراجع.`)) return;
    setDeletingId(p.id);
    setListError(null);
    try {
      await apiDelete(`/purchasing/payments/${p.id}/?company=${companyId}`);
      payments.setData(await apiGet<SupplierPayment[]>(listUrl()));
    } catch (err) {
      setListError(err instanceof Error ? err.message : "تعذّر حذف المسودة");
    } finally {
      setDeletingId(null);
    }
  };

  const reverse = async (p: SupplierPayment) => {
    if (
      !window.confirm(
        `عكس دفعة المورد ${p.number ?? p.id} بمبلغ ${fmtMoney(p.amount)}؟ سيُعكس القيد وحركة الخزينة وتعود المستحقات على الفواتير.`,
      )
    )
      return;
    setListError(null);
    setReversingId(p.id);
    try {
      await apiPostNoBody<SupplierPayment>(`/purchasing/payments/${p.id}/reverse/`);
      payments.setData(await apiGet<SupplierPayment[]>(listUrl()));
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/purchasing/payments");
    } catch (err) {
      setListError(err instanceof Error ? err.message : "تعذّر عكس الدفعة");
    } finally {
      setReversingId(null);
    }
  };

  const post = async (p: SupplierPayment) => {
    if (
      !window.confirm(
        `ترحيل دفعة المورد ${p.number ?? p.id} بمبلغ ${fmtMoney(p.amount)}` +
          (p.supplier_name ? ` إلى ${p.supplier_name}` : "") +
          "؟ سيُرحَّل قيد الصرف من الخزينة ويُخصم من مستحقات الفواتير.",
      )
    )
      return;
    setListError(null);
    setReversingId(p.id);
    try {
      await apiPostNoBody<SupplierPayment>(`/purchasing/payments/${p.id}/post/`);
      payments.setData(await apiGet<SupplierPayment[]>(listUrl()));
    } catch (err) {
      setListError(err instanceof Error ? err.message : "تعذّر ترحيل الدفعة");
    } finally {
      setReversingId(null);
    }
  };

  useEffect(() => {
    // تخصيصات الفواتير تخص المورد المختار: تغييره يمسحها، وإلا بقيت
    // تخصيصات فواتير المورد السابق مخفية عن العين ومُرسلة مع الدفعة.
    setAllocations({});
    setAllocationsFc({});
    if (!supplier || !companyId) {
      setOutstanding(null);
      setOutstandingError(null);
      return;
    }
    let alive = true;
    apiGet<{ supplier: number; outstanding: string }>(
      `/purchasing/payments/outstanding/?company=${companyId}&supplier=${supplier}`,
    )
      .then((d) => {
        if (alive) {
          setOutstanding(Number(d.outstanding));
          setOutstandingError(null);
        }
      })
      .catch((err: unknown) => {
        if (alive) {
          setOutstanding(null);
          setOutstandingError(err instanceof Error ? err.message : "تعذّر جلب المستحق");
        }
      });
    return () => {
      alive = false;
    };
  }, [supplier, companyId]);

  const amountNum = Number(amount);
  const exceeds = outstanding != null && amountNum > outstanding;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!supplier) return setFormError("اختر المورد.");
    if (!branch) return setFormError("اختر الفرع.");
    if (!treasuryAccount) return setFormError("اختر حساب الخزينة / البنك.");
    if (!(amountNum > 0)) return setFormError("أدخل مبلغًا صحيحًا أكبر من صفر.");
    // مقارنة كسرية بتسامح: 0.10 + 0.20 لا تساوي 0.30 بالحرف في الفاصلة
    // العائمة، فكانت دفعة صحيحة تُرفض. والباقي غير الموزَّع يبقى على حساب
    // المورّد (سلفة) — مسموح؛ المرفوض أن يتجاوز التوزيع مبلغ الدفعة.
    if (allocatedTotal > amountNum + 0.005) {
      return setFormError(`مجموع التخصيصات (${allocatedTotal}) أكبر من مبلغ الدفعة (${amountNum}).`);
    }
    // تجاوز المستحق يقرره الخادم: مسموح مع توزيع يدوي، ومرفوض بدونه.
    if (exceeds && !hasAllocations) {
      return setFormError(`المبلغ أكبر من المستحق على المورد (${fmtMoney(outstanding ?? 0)}).`);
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
      await apiPost<SupplierPayment>("/purchasing/payments/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        supplier: supplier ? Number(supplier) : null,
        treasury_account: treasuryAccount ? Number(treasuryAccount) : null,
        payment_date: paymentDate,
        amount: amountNum,
        notes: notes || undefined,
        draft: draft || undefined,
        allocations_input: hasAllocations
          ? Object.entries(allocations).map(([invoice, amt]) => ({
              invoice: invoice ? Number(invoice) : null,
              amount: amt,
              amount_fc: allocationsFc[Number(invoice)] ? Number(allocationsFc[Number(invoice)]) : null,
            }))
          : undefined,
        // المستخدم وزّع بنفسه: الباقي على حساب المورّد لا FIFO صامت.
        manual_allocations: hasAllocations,
      });
      setAmount("");
      setNotes("");
      setAllocations({});
      setAllocationsFc({});
      setOutstanding(null);
      payments.setData(await apiGet<SupplierPayment[]>(listUrl()));
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الدفعة");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "دفعة مورد جديدة" : "مدفوعات الموردين"}
        subtitle={
          isNew
            ? canCreate
              ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
              : undefined
            : "سداد المستحق للموردين من الخزينة أو البنك"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/purchasing/payments">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && !canCreate && (
        <CreatePermissionNotice
          subject="مدفوعات الموردين"
          permission="purchasing:post"
          returnTo="/purchasing/payments"
        />
      )}
      {isNew && canCreate && (
        <Card title="بيانات الدفعة">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <SearchSelect
                label="المورد"
                required
                value={supplier}
                onChange={setSupplier}
                emptyLabel={null}
                placeholder="اكتب الاسم أو الموبايل"
                options={(lookups.suppliers.data ?? []).map((s) => ({
                  value: String(s.id),
                  label: s.name,
                  extra: [s.phone, s.tax_number].filter(Boolean).join(" "),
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
                      {t.name} ({t.kind}) — {fmtMoney(t.current_balance)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={paymentDate} onChange={(v) => setPaymentDate(v)} required />
                {minPaymentDate && paymentDate && paymentDate < minPaymentDate && (
                  <p className="form-warning" style={{ color: "#b02a37", margin: "0.25rem 0 0" }}>
                    التاريخ أقدم من آخر دفعة مورّد مُرقَّمة ({fmtDateDMY(minPaymentDate)}) — أقدم تاريخ مسموح {fmtDateDMY(minPaymentDate)}.
                  </p>
                )}
              </label>
              <label className="field">
                <span>المبلغ *</span>
                <input type="number" step="0.01" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} required />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            {supplier && (
              <div className="total-bar">
                {outstandingError ? (
                  <span className="error-box">{outstandingError}</span>
                ) : outstanding == null ? (
                  "جارٍ جلب المستحق…"
                ) : (
                  <>المستحق على المورد: <strong>{fmtMoney(outstanding)}</strong></>
                )}
                {exceeds && (
                  <span className="error-box">المبلغ أكبر من المستحق — قلّل المبلغ.</span>
                )}
              </div>
            )}
            {supplier && (
              <>
                <h3 className="sub-title">سداد فواتير محددة (اختياري — تخصيص مخزَّن)</h3>
                {openInvoices.loading ? (
                  <Loading />
                ) : openList.length === 0 ? (
                  <EmptyState title="لا توجد فواتير شراء مرحّلة مفتوحة لهذا المورّد." />
                ) : (
                  <div className="table-wrap">
                    <table className="table table--dense">
                  <colgroup>
                    <col className="col-code" />
                    <col className="col-date" />
                    <col />
                    <col />
                    <col className="col-money" />
                    <col className="col-status" />
                    <col />
                    <col />
                    <col className="col-actions" />
                    <col className="col-actions" />
                  </colgroup>
                      <thead>
                        <tr>
                          <th></th>
                          <th>الفاتورة</th>
                          <th>التاريخ</th>
                          <th>الإجمالي</th>
                          <th>المتبقي</th>
                          <th>المبلغ المخصص</th>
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
            <div className="form-check">
              <input
                id="payment-save-draft"
                className="form-check-input"
                type="checkbox"
                checked={draft}
                onChange={(e) => setDraft(e.target.checked)}
              />
              <label className="form-check-label" htmlFor="payment-save-draft">
                حفظ كمسودة بلا صرف — لطلب الاعتماد المالي قبل الترحيل
              </label>
            </div>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving || exceeds}>
                {saving ? "جارٍ الحفظ…" : "حفظ الدفعة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/purchasing/payments">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="قائمة المدفوعات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/purchasing/payments/new">+ دفعة جديدة</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الدفعة أو اسم المورد…"
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(payments.data ?? []).length}
          onClear={() => {
            setSearch("");
            setDateFrom("");
            setDateTo("");
          }}
        />
        <ErrorBox message={listError} />
        {payments.loading ? (
          <Loading />
        ) : payments.error ? (
          <ErrorBox message={payments.error} />
        ) : (payments.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد مدفوعات بعد." />
        ) : (
          <DataTable<SupplierPayment>
            tableClassName="table--mobile-cards"
            rows={payments.data ?? []}
            rowKey={(p) => p.id}
            searchable={false}
            rowProps={(p) => rowLinkProps(`/purchasing/payments/${p.id}`, navigate)}
            columns={[
              {
                key: "number",
                header: "الرقم",
                width: "8.5rem",
                render: (p) => <Link to={`/purchasing/payments/${p.id}`}>{p.number ?? p.id}</Link>,
              },
              {
                key: "payment_date",
                header: "التاريخ",
                date: true,
                render: (p) => fmtDateDMY(p.payment_date),
              },
              {
                key: "supplier",
                header: "المورد",
                emphasis: "name",
                render: (p) => p.supplier_name ?? "—",
                // حساب الخزينة والفواتير المسددة والملاحظات في سطر تفاصيل تحت
                // اسم المورد بدل أعمدة في الصف: معيار الجداول — بلا تمرير أفقي.
                secondary: (p) => {
                  const allocations = p.allocations ?? [];
                  return (
                    <span className="muted small">
                      {p.treasury_name ?? "—"}
                      {" · "}
                      {allocations.length > 0
                        ? allocations.map((a, index) => (
                            <span key={a.id ?? index}>
                              {index > 0 ? "، " : ""}
                              <Link to={`/purchasing/invoices/${a.invoice}`}>
                                {a.invoice_number ?? a.invoice}
                              </Link>
                              : {fmtMoney(a.amount)}{" "}
                              <PaymentStatusBadge status={a.invoice_payment_status} />
                            </span>
                          ))
                        : "بلا فواتير مسددة"}
                      {p.notes ? ` — ${p.notes}` : ""}
                    </span>
                  );
                },
              },
              {
                key: "amount",
                header: "المبلغ",
                numeric: true,
                render: (p) => fmtMoney(p.amount),
              },
              {
                key: "status",
                header: "الحالة",
                render: (p) => <DocumentStatusBadge status={p.status ?? "POSTED"} />,
              },
              {
                key: "actions",
                header: "إجراءات",
                width: "9.5rem",
                // الطباعة والسجل وحذف المسودة جوه قائمة إجراءات الصف: عمود
                // أزرار منفصل كان يضيّق عمود المورد ويكسر الصف.
                render: (p) => (
                  <RowActions
                    primary={
                      canReverse && p.status === "DRAFT" ? (
                        <Button variant="primary" size="sm" type="button" disabled={reversingId === p.id} onClick={() => void post(p)}>
                          {reversingId === p.id ? "جارٍ الترحيل…" : "ترحيل"}
                        </Button>
                      ) : (
                        <PrintDocumentButton docType="supplier_payment" id={p.id} />
                      )
                    }
                  >
                    <Button variant="outline-secondary" size="sm" type="button" onClick={() => setHistoryDoc(historyDoc?.id === p.id ? null : p)}>
                      سجل
                    </Button>
                    {canReverse && (p.status ?? "POSTED") === "POSTED" && (
                      <Button variant="outline-danger" size="sm" type="button" disabled={reversingId === p.id} onClick={() => void reverse(p)}>
                        {reversingId === p.id ? "جارٍ العكس…" : "عكس"}
                      </Button>
                    )}
                    {canDelete && p.status === "DRAFT" && (
                      <Button variant="outline-danger" size="sm" type="button" disabled={deletingId === p.id} onClick={() => void deleteDraft(p)}>
                        {deletingId === p.id ? "جارٍ…" : "حذف المسودة"}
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
        <Card title={`سجل سند الصرف رقم ${historyDoc.number ?? historyDoc.id}`}>
          <DocumentHistoryPanel endpoint={`/purchasing/payments/${historyDoc.id}/history/`} />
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