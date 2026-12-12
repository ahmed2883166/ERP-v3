import { useState, type FormEvent } from "react";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type SalesInvoice,
  type SalesReturn,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, DocumentStatusBadge, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import {
  draftLineError,
  emptyPricedLine,
  linesSummary,
  PricedLinesEditor,
  today,
  useDocAction,
  useLookups,
  type PricedLineDraft,
} from "./commercial";
import { PrintDocumentButton } from "../components/PrintDocumentButton";

const STATUS_OPTIONS = [
  { value: "DRAFT", label: "مسودة" },
  { value: "POSTED", label: "مرحّلة" },
  { value: "REVERSED", label: "معكوسة" },
];

export default function SalesReturnsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canPost = hasPerm("retail:post");
  const canReverse = hasPerm("retail:reverse");
  const showActions = canPost || canReverse;
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [customer, setCustomer] = useState("");
  const [branch, setBranch] = useState("");
  const [returnDate, setReturnDate] = useState(today());
  const [salesInvoice, setSalesInvoice] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [lines, setLines] = useState<PricedLineDraft[]>([emptyPricedLine()]);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    return `/retail/returns/?${q.toString()}`;
  };
  const returns = useLoad<SalesReturn[]>(
    () => apiGet<SalesReturn[]>(listUrl()),
    [companyId, debouncedSearch, status, dateFrom, dateTo],
  );
  const invoices = useLoad<SalesInvoice[]>(
    () => apiGet<SalesInvoice[]>(`/retail/invoices/?company=${companyId}`),
    [companyId],
  );
  const reload = async () => {
    returns.setData(await apiGet<SalesReturn[]>(listUrl()));
  };
  const actions = useDocAction("/retail/returns", reload);

  const pickInvoice = (invoiceId: string) => {
    setSalesInvoice(invoiceId);
    if (!invoiceId) return;
    const inv = (invoices.data ?? []).find((x) => String(x.id) === invoiceId);
    if (!inv) return;
    setCustomer(String(inv.customer ?? ""));
    setLines(
      (inv.lines ?? []).map((l) => ({
        product: String(l.product),
        quantity: l.quantity,
        unit_price: Number(l.unit_price),
        tax_rate: Number(l.tax_rate),
        discount_amount: Number(l.discount_amount ?? 0),
        link: l.id ?? null,
        linkLabel: l.product_name ?? "",
      })),
    );
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const lineError = draftLineError(lines, { price: true, tax: true });
    if (lineError) return setFormError(lineError);
    const valid = lines.filter((l) => l.product);
    if (!customer) return setFormError("اختر العميل.");
    if (!branch) return setFormError("اختر الفرع.");
    if (valid.length === 0) return setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<SalesReturn>("/retail/returns/", {
        branch: Number(branch),
        customer: Number(customer),
        sales_invoice: salesInvoice ? Number(salesInvoice) : null,
        treasury_account: treasuryAccount ? Number(treasuryAccount) : null,
        return_date: returnDate,
        lines: valid.map((l) => ({
          product: Number(l.product),
          invoice_line: l.link ?? null,
          quantity: l.quantity,
          unit_price: l.unit_price,
          tax_rate: l.tax_rate,
          discount_amount: l.discount_amount || 0,
        })),
      });
      setLines([emptyPricedLine()]);
      setSalesInvoice("");
      setTreasuryAccount("");
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ المرتجع");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader title="مرتجعات المبيعات" subtitle="إرجاع بضاعة من العملاء وترحيل المرتجع" />
      {canCreate && (
        <Card title="مرتجع جديد">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>فاتورة البيع (اختياري — يعبئ البنود)</span>
                <select value={salesInvoice} onChange={(e) => pickInvoice(e.target.value)}>
                  <option value="">— بدون فاتورة —</option>
                  {(invoices.data ?? []).map((inv) => (
                    <option key={inv.id} value={String(inv.id)}>
                      {inv.number ?? inv.id} — {inv.customer_name ?? ""}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>العميل *</span>
                <select value={customer} onChange={(e) => setCustomer(e.target.value)} required>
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
                <span>حساب الخزينة لرد النقدية (اختياري)</span>
                <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)}>
                  <option value="">— بدون رد نقدي —</option>
                  {(lookups.treasury.data ?? []).map((t) => (
                    <option key={t.id} value={String(t.id)}>
                      {t.name} ({t.kind})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <input type="date" value={returnDate} onChange={(e) => setReturnDate(e.target.value)} required />
              </label>
            </div>
            <h3 className="sub-title">البنود</h3>
            <PricedLinesEditor
              lines={lines}
              onChange={setLines}
              products={lookups.products.data ?? []}
              priceLabel="سعر الوحدة"
              saleMode
              showDiscount
            />
            <ErrorBox message={formError} />
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ المرتجع"}
              </button>
            </div>
          </form>
        </Card>
      )}

      <Card title="قائمة المرتجعات">
        <ErrorBox message={actions.error} />
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم المرتجع أو اسم العميل…"
          statusOptions={STATUS_OPTIONS}
          status={status}
          onStatusChange={setStatus}
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(returns.data ?? []).length}
          onClear={() => {
            setSearch("");
            setStatus("");
            setDateFrom("");
            setDateTo("");
          }}
        />
        {returns.loading ? (
          <Loading />
        ) : returns.error ? (
          <ErrorBox message={returns.error} />
        ) : (returns.data ?? []).length === 0 ? (
          <p className="muted">لا توجد مرتجعات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th><th>التاريخ</th><th>العميل</th><th>الحالة</th>
                  <th>البنود</th><th>الإجمالي</th>
                  <th>طباعة</th>{showActions && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {(returns.data ?? []).map((r) => (
                  <tr key={r.id}>
                    <td>{r.number ?? r.id}</td>
                    <td>{r.return_date}</td>
                    <td>{r.customer_name ?? "—"}</td>
                    <td><DocumentStatusBadge status={r.status} /></td>
                    <td>{linesSummary(r.lines ?? [])}</td>
                    <td>{fmtMoney(r.total ?? 0)}</td>
<td><PrintDocumentButton docType="sales_return" id={r.id} /></td>
                    {showActions && (
                      <td className="row-actions">
                        {canPost && r.status === "DRAFT" && (
                          <button className="btn btn-sm btn-outline-secondary" disabled={actions.busy(r.id)} onClick={() => void actions.act(r.id, "post", r.number)}>
                            ترحيل
                          </button>
                        )}
                        {canReverse && r.status === "POSTED" && (
                          <button className="btn btn-sm btn-outline-danger" disabled={actions.busy(r.id)} onClick={() => void actions.act(r.id, "reverse", r.number)}>
                            عكس
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
