import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type CustomerReceipt,
  type SalesInvoice,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, CreateLink } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { today, useLookups } from "./commercial";
import { PrintDocumentButton } from "../components/PrintDocumentButton";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { DocumentHistoryPanel } from "../components/DocumentHistory";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { RowActions } from "../components/RowActions";

export default function CustomerReceiptsPage() {
  const [historyDoc, setHistoryDoc] = useState<{ id: number; number?: string | null; display_number?: string | null } | null>(null);
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canReverse = hasPerm("retail:reverse");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/retail/receipts/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [customer, setCustomer] = useState("");
  const [branch, setBranch] = useDefaultBranch();
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [receiptDate, setReceiptDate] = useState(today());
  const [amount, setAmount] = useState("");
  const [notes, setNotes] = useState("");
  // سداد مجموعة فواتير (الحزمة ب): تخصيص مخزَّن على فواتير محددة.
  const [allocations, setAllocations] = useState<Record<number, number>>({});
  // المبلغ الأجنبي المسدد لكل فاتورة بعملة أجنبية — الخادم لا يشتقه من
  // سعر رسمي (قد يختلف عن سعر البنك الفعلي) فيجب أن يُرسل صراحةً.
  const [allocationsFc, setAllocationsFc] = useState<Record<number, string>>({});

  const openInvoices = useLoad<SalesInvoice[]>(
    () =>
      customer
        ? apiGet<SalesInvoice[]>(
            `/retail/invoices/?company=${companyId}&customer=${customer}&status=POSTED`,
          )
        : Promise.resolve([] as SalesInvoice[]),
    [companyId, customer],
  );
  const openList = (openInvoices.data ?? []).filter(
    (inv) => Number(inv.remaining_amount ?? 0) > 0,
  );
  const allocatedTotal = Object.values(allocations).reduce((s, v) => s + (v || 0), 0);
  const hasAllocations = Object.keys(allocations).length > 0;
  const isForeign = (inv: SalesInvoice) => Boolean(inv.currency);
  // المتبقي بالأجنبي = إجمالي الأجنبي × (المتبقي بالأساسي ÷ صافي الإجمالي).
  const remainingFc = (inv: SalesInvoice) => {
    const owed = Number(inv.total ?? 0) - Number(inv.wht_amount ?? 0);
    if (!inv.currency || owed <= 0) return 0;
    const value = Number(inv.total_fc ?? 0) * (Number(inv.remaining_amount ?? 0) / owed);
    return Math.round(value * 100) / 100;
  };

  const toggleInvoice = (inv: SalesInvoice, checked: boolean) => {
    setAllocations((prev) => {
      const next = { ...prev };
      if (checked) {
        next[inv.id] = Number(inv.remaining_amount ?? 0);
        if (inv.currency) {
          setAllocationsFc((prevFc) => ({ ...prevFc, [inv.id]: String(remainingFc(inv)) }));
        }
      } else {
        delete next[inv.id];
        setAllocationsFc((prevFc) => {
          const nextFc = { ...prevFc };
          delete nextFc[inv.id];
          return nextFc;
        });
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
    if (
      hasAllocations &&
      openList.some((inv) => isForeign(inv) && inv.id in allocations) &&
      openList.some(
        (inv) => isForeign(inv) && inv.id in allocations && !(Number(allocationsFc[inv.id]) > 0),
      )
    ) {
      return setFormError("أدخل المبلغ الأجنبي المسدد لكل فاتورة بعملة أجنبية.");
    }
    if (hasAllocations && Number(amount) !== allocatedTotal) {
      return setFormError(
        `مبلغ الإيصال (${amount}) يجب أن يساوي مجموع التخصيصات (${allocatedTotal}).`,
      );
    }
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<CustomerReceipt>("/retail/customer-receipts/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        customer: customer ? Number(customer) : null,
        treasury_account: treasuryAccount ? Number(treasuryAccount) : null,
        receipt_date: receiptDate,
        amount: Number(amount),
        notes: notes || undefined,
        allocations_input: hasAllocations
          ? Object.entries(allocations).map(([invoice, amt]) => ({
              invoice: invoice ? Number(invoice) : null,
              amount: amt,
              amount_fc:
                allocationsFc[Number(invoice)] && Number(allocationsFc[Number(invoice)]) > 0
                  ? Number(allocationsFc[Number(invoice)])
                  : undefined,
            }))
          : undefined,
      });
      setAmount("");
      setNotes("");
      setAllocations({});
      receipts.setData(await apiGet<CustomerReceipt[]>(listUrl()));
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/retail/receipts");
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
              <label className="field">
                <span>العميل *</span>
                <select
                  value={customer}
                  onChange={(e) => {
                    setCustomer(e.target.value);
                    // تخصيصات العميل السابق لا تخص العميل الجديد؛ كانت تبقى
                    // مخفية وتُرسل وتدخل في المجموع.
                    setAllocations({});
                  }}
                  required
                >
                  <option value="">— اختر العميل —</option>
                  {(lookups.customers.data ?? []).map((c) => (
                    <option key={c.id} value={String(c.id)}>{c.name}</option>
                  ))}
                </select>
              </label>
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
            <p className="muted small">يُرفض الإيصال إذا تجاوز المبلغ المستحق على العميل.</p>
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
                          <th className="num">المبلغ بالأجنبي</th>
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
                                )}
                              </td>
                              <td>
                                {checked && isForeign(inv) && (
                                  <input
                                    type="number"
                                    step="0.01"
                                    min="0"
                                    title="المبلغ المسدد بعملة الفاتورة"
                                    value={allocationsFc[inv.id] ?? ""}
                                    onChange={(e) =>
                                      setAllocationsFc((prevFc) => ({
                                        ...prevFc,
                                        [inv.id]: e.target.value,
                                      }))
                                    }
                                  />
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
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th><th>التاريخ</th><th>العميل</th><th>حساب الخزينة</th><th className="num">المبلغ</th><th>الفواتير المسددة</th><th>ملاحظات</th><th>الحالة</th><th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(receipts.data ?? []).map((r) => (
                  <tr key={r.id}>
                    <td>{r.number ?? r.id}</td>
                    <td className="nowrap">{fmtDateDMY(r.receipt_date)}</td>
                    <td>{r.customer_name ?? "—"}</td>
                    <td>{r.treasury_account_name ?? "—"}</td>
                    <td className="num">{fmtMoney(r.amount)}</td>
                    <td className="num">
                      {(r.allocations ?? []).length > 0
                        ? (r.allocations ?? [])
                            .map((a) => `${a.invoice_number ?? a.invoice}: ${fmtMoney(a.amount)}`)
                            .join("، ")
                        : "—"}
                    </td>
                    <td>{r.notes ?? "—"}</td>
                    <td>
                      {r.status === "REVERSED" ? (
                        <StatusBadge tone="red">معكوس</StatusBadge>
                      ) : (
                        <StatusBadge tone="green">مرحّل</StatusBadge>
                      )}
                    </td>
                    <td>
                      <RowActions primary={<PrintDocumentButton docType="customer_receipt" id={r.id} />}>
                        <Button variant="secondary" size="sm" type="button" onClick={() => setHistoryDoc(historyDoc?.id === r.id ? null : r)}>سجل</Button>
                        {canReverse && r.status !== "REVERSED" && (
                          <Button variant="outline-danger" size="sm" type="button" disabled={busyId === r.id} onClick={() => void reverseReceipt(r)}>
                            {busyId === r.id ? "جارٍ العكس…" : "عكس"}
                          </Button>
                        )}
                      </RowActions>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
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