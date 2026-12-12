import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type SalesInvoice,
  type SalesOrder,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, DocumentStatusBadge, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import {
  draftLineError,
  emptyPricedLine,
  linesSummary,
  PriceListSelect,
  PricedLinesEditor,
  today,
  useDocAction,
  useLookups,
  type PricedLineDraft,
} from "./commercial";
import { PrintDocumentButton } from "../components/PrintDocumentButton";

const STATUS_OPTIONS = [
  { value: "DRAFT", label: "مسودة" },
  { value: "CONFIRMED", label: "مؤكدة" },
  { value: "INVOICED", label: "مفوترة" },
  { value: "CANCELLED", label: "ملغاة" },
];

export default function SalesOrdersPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canEdit = hasPerm("retail:edit");
  const showActions = canEdit || canCreate;
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [customer, setCustomer] = useState("");
  const [branch, setBranch] = useState("");
  const [orderDate, setOrderDate] = useState(today());
  const [priceList, setPriceList] = useState("");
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
    return `/retail/orders/?${q.toString()}`;
  };
  const orders = useLoad<SalesOrder[]>(
    () => apiGet<SalesOrder[]>(listUrl()),
    [companyId, debouncedSearch, status, dateFrom, dateTo],
  );
  const reload = async () => {
    orders.setData(await apiGet<SalesOrder[]>(listUrl()));
  };
  const actions = useDocAction("/retail/orders", reload);

  const convert = async (o: SalesOrder) => {
    const inv = await actions.act<SalesInvoice>(o.id, "convert_to_invoice");
    if (inv) setNotice(`تم تحويل الأمر ${o.number ?? o.id} إلى فاتورة مسودة ${inv.number ?? inv.id}.`);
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
      await apiPost<SalesOrder>("/retail/orders/", {
        company: companyId,
        branch: Number(branch),
        customer: Number(customer),
        order_date: orderDate,
        price_list: priceList ? Number(priceList) : null,
        lines: valid.map((l) => ({
          product: Number(l.product),
          quantity: l.quantity,
          unit_price: l.unit_price,
          tax_rate: l.tax_rate,
          discount_amount: l.discount_amount || 0,
        })),
      });
      setLines([emptyPricedLine()]);
      setPriceList("");
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ أمر البيع");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader title="أوامر البيع" subtitle="أوامر بيع العملاء وتأكيدها وتحويلها إلى فواتير" />
      {canCreate && (
        <Card title="أمر بيع جديد">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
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
                <span>التاريخ *</span>
                <input type="date" value={orderDate} onChange={(e) => setOrderDate(e.target.value)} required />
              </label>
              <label className="field">
                <span>قائمة الأسعار (اختياري)</span>
                <PriceListSelect companyId={companyId} kind="SALE" value={priceList} onChange={setPriceList} />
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
                {saving ? "جارٍ الحفظ…" : "حفظ أمر البيع"}
              </button>
            </div>
          </form>
        </Card>
      )}

      <Card title="قائمة أوامر البيع">
        <ErrorBox message={actions.error} />
        {notice && <div className="success-box">{notice}</div>}
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الأمر أو اسم العميل…"
          statusOptions={STATUS_OPTIONS}
          status={status}
          onStatusChange={setStatus}
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(orders.data ?? []).length}
          onClear={() => {
            setSearch("");
            setStatus("");
            setDateFrom("");
            setDateTo("");
          }}
        />
        {orders.loading ? (
          <Loading />
        ) : orders.error ? (
          <ErrorBox message={orders.error} />
        ) : (orders.data ?? []).length === 0 ? (
          <p className="muted">لا توجد أوامر بيع بعد.</p>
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
                {(orders.data ?? []).map((o) => (
                  <tr key={o.id}>
                    <td>{o.number ?? o.id}</td>
                    <td>{o.order_date}</td>
                    <td>{o.customer_name ?? "—"}</td>
                    <td><DocumentStatusBadge status={o.status} /></td>
                    <td>{linesSummary(o.lines ?? [])}</td>
                    <td>{fmtMoney(o.total ?? 0)}</td>
                    <td><PrintDocumentButton docType="sales_order" id={o.id} /></td>
                    {showActions && (
                      <td className="row-actions">
                        {canEdit && o.status === "DRAFT" && (
                          <button className="btn btn-sm btn-outline-secondary" disabled={actions.busy(o.id)} onClick={() => void actions.act(o.id, "confirm")}>
                            تأكيد
                          </button>
                        )}
                        {canCreate && o.status === "CONFIRMED" && (
                          <button className="btn btn-sm btn-outline-secondary" disabled={actions.busy(o.id)} onClick={() => void convert(o)}>
                            تحويل لفاتورة
                          </button>
                        )}
                        {canCreate && o.status === "CONFIRMED" && (
                          <Link className="btn btn-sm btn-outline-secondary" to="/retail/delivery-notes">
                            تسليم
                          </Link>
                        )}
                        {canEdit && (o.status === "DRAFT" || o.status === "CONFIRMED") && (
                          <button className="btn btn-sm btn-outline-danger" disabled={actions.busy(o.id)} onClick={() => void actions.act(o.id, "cancel")}>
                            إلغاء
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
