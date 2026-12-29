import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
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
import {
  Card,
  DataTable,
  DocumentStatusBadge,
  ErrorBox,
  Loading,
  PageHeader,
  useLoad, CreateLink } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import {
  draftLineError,
  emptyPricedLine,
  PriceListSelect,
  PricedLinesEditor,
  today,
  useDocAction,
  useLookups,
  type PricedLineDraft,
} from "./commercial";
import { PrintDocumentButton } from "../components/PrintDocumentButton";
import { DocumentChatter } from "../components/DocumentChatter";
import { AttachmentsCard } from "../components/Attachments";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { RowActions } from "../components/RowActions";
import { EmptyState } from "../components/EmptyState";
import { SearchSelect } from "../components/SearchSelect";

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
  const canView = hasPerm("retail:view");
  const showActions = canView || canEdit || canCreate;
  const companyId = companyIdOf(user);
  // شاشتان: /retail/orders القائمة، /retail/orders/new الفورم.
  const isNew = Boolean(useMatch("/retail/orders/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  // مستند مفتوح لقائمة مرفقاته (كان أمر البيع بلا واجهة مرفقات أصلًا).
  const [attachFor, setAttachFor] = useState<{ id: number; number?: string | null } | null>(null);
  const [historyFor, setHistoryFor] = useState<{ id: number; number?: string | null } | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [customer, setCustomer] = useState("");
  const [branch, setBranch] = useDefaultBranch();
  const [orderDate, setOrderDate] = useState(today());
  const [priceList, setPriceList] = useState("");
  // ملاحظات حرة على المستند — الخادم يقبلها، والشاشة كانت بلا خانة لها.
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<PricedLineDraft[]>([emptyPricedLine()]);
  // نافذة التحويل الجزئي: الأمر المفتوح وكميات بنوده.
  const [convertFor, setConvertFor] = useState<SalesOrder | null>(null);
  const [convertQty, setConvertQty] = useState<Record<number, string>>({});
  const [converting, setConverting] = useState(false);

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

  // تحويل جزئي: كميات البنود تُعدّل في نافذة، والافتراضي المتبقي كاملًا.
  const openConvert = (o: SalesOrder) => {
    const rows: Record<number, string> = {};
    for (const line of o.lines ?? []) {
      const remaining = Number(line.quantity) - Number(line.invoiced_quantity ?? 0);
      if (line.id && remaining > 0) rows[line.id] = String(remaining);
    }
    setConvertFor(o);
    setConvertQty(rows);
    setFormError(null);
  };

  const submitConvert = async (e: FormEvent) => {
    e.preventDefault();
    if (!convertFor) return;
    const lines = Object.entries(convertQty)
      .map(([id, quantity]) => ({ line: Number(id), quantity: quantity.trim() }))
      .filter((row) => row.quantity !== "" && Number(row.quantity) > 0);
    if (lines.length === 0) return setFormError("حدد كمية لبند واحد على الأقل.");
    setConverting(true);
    setFormError(null);
    try {
      const inv = await apiPost<SalesInvoice>(
        `/retail/orders/${convertFor.id}/convert_to_invoice/`,
        { lines },
      );
      setNotice(
        `تم تحويل الأمر ${convertFor.number ?? convertFor.id} إلى فاتورة مسودة ${inv.number ?? inv.id}.`,
      );
      setConvertFor(null);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تحويل الأمر");
    } finally {
      setConverting(false);
    }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const lineError = draftLineError(lines, { price: true, tax: true });
    if (lineError) return setFormError(lineError);
    const valid = lines.filter((l) => l.product);
    if (!customer) return setFormError("اختر العميل.");
    if (!branch) return setFormError("اختر الفرع.");
    if (valid.length === 0)
      return setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<SalesOrder>("/retail/orders/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        customer: customer ? Number(customer) : null,
        order_date: orderDate,
        price_list: priceList ? Number(priceList) : null,
        notes: notes.trim() || null,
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
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع لقائمة أوامر البيع.
      navigate("/retail/orders");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ أمر البيع");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "أمر بيع جديد" : "أوامر البيع"}
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا بعد الحفظ"
            : "أوامر بيع العملاء وتأكيدها وتحويلها إلى فواتير"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/orders">
            ← رجوع للقائمة
          </Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات أمر البيع">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field" style={{ gridColumn: "1 / -1" }}>
                <span>ملاحظات</span>
                <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
              </label>
              <label className="field">
                <span>العميل *</span>
                <SearchSelect
                  bare
                  required
                  ariaLabel="العميل"
                  value={customer}
                  onChange={setCustomer}
                  emptyLabel={null}
                  placeholder="اكتب الاسم أو الموبايل"
                  options={(lookups.customers.data ?? []).map((c) => ({
                    value: String(c.id),
                    label: c.name,
                    extra: [c.phone, c.tax_number].filter(Boolean).join(" "),
                  }))}
                />
              </label>
              <label className="field">
                <span>الفرع *</span>
                <select
                  value={branch}
                  onChange={(e) => setBranch(e.target.value)}
                  required
                >
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={orderDate} onChange={(v) => setOrderDate(v)} required />
              </label>
              <label className="field">
                <span>قائمة الأسعار (اختياري)</span>
                <PriceListSelect
                  companyId={companyId}
                  kind="SALE"
                  value={priceList}
                  onChange={setPriceList}
                />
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
              priceList={priceList}
              partner={
                customer ? { id: customer, kind: "customer" } : undefined
              }
              onDate={orderDate}
            />
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ أمر البيع"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/retail/orders">
                رجوع للقائمة
              </Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <Card title="قائمة أوامر البيع">
          <ErrorBox message={actions.error} />
          {canCreate && (
            <div style={{ marginBottom: "0.75rem" }}>
              <CreateLink className="btn btn-primary" to="/retail/orders/new">
                + أمر بيع جديد
              </CreateLink>
            </div>
          )}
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
            <EmptyState title="لا توجد أوامر بيع بعد." />
          ) : (
            <DataTable<SalesOrder>
              rows={orders.data ?? []}
              rowKey={(o) => o.id}
              searchable={false}
              columns={[
                { key: "number", header: "الرقم", className: "nowrap", render: (o) => o.number ?? o.id },
                {
                  key: "order_date",
                  header: "التاريخ",
                  date: true,
                  render: (o) => fmtDateDMY(o.order_date),
                },
                {
                  key: "customer",
                  header: "العميل",
                  emphasis: "name",
                  render: (o) => o.customer_name ?? "—",
                },
                {
                  key: "total",
                  header: "الإجمالي",
                  numeric: true,
                  render: (o) => fmtMoney(o.total ?? 0),
                },
                {
                  key: "status",
                  header: "الحالة",
                  render: (o) => <DocumentStatusBadge status={o.status} />,
                },
                {
                  key: "attachments",
                  header: "مرفقات",
                  render: (o) => (
                    <>
                      <Button variant="secondary" size="sm" type="button" onClick={() => setAttachFor(attachFor?.id === o.id ? null : o)}>
                        {attachFor?.id === o.id ? "إخفاء" : "مرفقات"}
                      </Button>
                      <Button variant="secondary" size="sm" type="button" onClick={() => setHistoryFor(historyFor?.id === o.id ? null : o)}>
                        {historyFor?.id === o.id ? "إخفاء السجل" : "سجل"}
                      </Button>
                    </>
                  ),
                },
                ...(showActions
                  ? [
                      {
                        key: "actions",
                        header: "إجراءات",
                        render: (o: SalesOrder) => (
                          <RowActions
                            primary={
                              canView ? <PrintDocumentButton docType="sales_order" id={o.id} /> : null
                            }
                          >
                            {canEdit && o.status === "DRAFT" && (
                              <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(o.id)} onClick={() => void actions.act(o.id, "confirm")}>
                                تأكيد
                              </Button>
                            )}
                            {canCreate && o.status === "CONFIRMED" && (
                              <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(o.id)} onClick={() => openConvert(o)}>
                                تحويل لفاتورة
                              </Button>
                            )}
                            {canCreate && o.status === "CONFIRMED" && (
                              <Link className="btn btn-sm btn-outline-secondary" to="/retail/delivery-notes">
                                تسليم
                              </Link>
                            )}
                            {canEdit && (o.status === "DRAFT" || o.status === "CONFIRMED") && (
                              <Button variant="outline-danger" size="sm" type="button" disabled={actions.busy(o.id)} onClick={() => void actions.act(o.id, "cancel")}>
                                إلغاء
                              </Button>
                            )}
                          </RowActions>
                        ),
                      },
                    ]
                  : []),
              ]}
            />
          )}
        </Card>
      )}
      {historyFor && (
        <Card title={`سجل أمر البيع ${historyFor.number ?? historyFor.id}`}>
          <DocumentChatter endpoint={`/retail/orders/${historyFor.id}/history/`} />
        </Card>
      )}
      {attachFor && (
        <AttachmentsCard
          model="retail.salesorder"
          objectId={attachFor.id}
          title={`مرفقات أمر البيع ${attachFor.number ?? attachFor.id}`}
        />
      )}
      {convertFor && (
        <div className="erp-modal-backdrop" onClick={() => !converting && setConvertFor(null)}>
          <div
            className="erp-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="convert-order-title"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="erp-modal-head">
              <div>
                <h2 id="convert-order-title">
                  تحويل الأمر {convertFor.number ?? convertFor.id} إلى فاتورة
                </h2>
                <p className="muted small">
                  عدّل الكمية المطلوبة فوترةً الآن — الباقي يبقى في الأمر لفاتورة لاحقة.
                </p>
              </div>
            </div>
            <form className="form-col" onSubmit={submitConvert}>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الصنف</th>
                      <th>المتبقي</th>
                      <th>الكمية المفوترة الآن</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(convertFor.lines ?? []).map((line) => {
                      const remaining =
                        Number(line.quantity) - Number(line.invoiced_quantity ?? 0);
                      if (!line.id || remaining <= 0) return null;
                      return (
                        <tr key={line.id}>
                          <td>{line.product_name ?? line.product}</td>
                          <td>{remaining}</td>
                          <td>
                            <input
                              type="number"
                              min="0"
                              max={remaining}
                              step="0.001"
                              value={convertQty[line.id] ?? ""}
                              onChange={(e) =>
                                setConvertQty((rows) => ({ ...rows, [line.id as number]: e.target.value }))
                              }
                            />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <ErrorBox message={formError} />
              <div className="erp-modal-actions">
                <Button variant="primary" type="submit" disabled={converting}>
                  {converting ? "جارٍ التحويل…" : "تحويل"}
                </Button>
                <Button
                  variant="primary"
                  type="button"
                  disabled={converting}
                  onClick={() => setConvertFor(null)}
                >
                  إلغاء
                </Button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
