import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type ProductUnit,
  type PurchaseOrder,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { CreatePermissionNotice, Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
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
import { AttachmentsCard } from "../components/Attachments";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { DocumentHistoryPanel } from "../components/DocumentHistory";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { RowActions } from "../components/RowActions";
import { ProcStatusBadge } from "./procurement/status";
import { SearchSelect } from "../components/SearchSelect";

const STATUS_OPTIONS = [
  { value: "DRAFT", label: "مسودة" },
  { value: "APPROVED", label: "معتمدة" },
  { value: "PARTIAL", label: "مستلمة جزئيًا" },
  { value: "RECEIVED", label: "مستلمة" },
  { value: "CANCELLED", label: "ملغاة" },
];

export default function PurchaseOrdersPage() {
  const [historyDoc, setHistoryDoc] = useState<{ id: number; number?: string | null; display_number?: string | null } | null>(null);
  // مستند مفتوح لقائمة مرفقاته (كان أمر الشراء بلا واجهة مرفقات أصلًا).
  const [attachDoc, setAttachDoc] = useState<{ id: number; number?: string | null } | null>(null);
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("purchasing:create");
  const canApprove = hasPerm("purchasing:approve");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/purchasing/orders/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);
  // وحدات الأصناف: تمريرها للمحرر يُظهر عمود «الوحدة» — بند أمر الشراء
  // كان يُسجَّل بالوحدة الأساسية دائمًا لأن الشاشة لا تمرّر القائمة.
  const productUnits = useLoad<ProductUnit[]>(
    () => apiGet<ProductUnit[]>(`/retail/product-units/?company=${companyId}`),
    [companyId],
  );

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [supplier, setSupplier] = useState("");
  const [branch, setBranch] = useDefaultBranch();
  const [orderDate, setOrderDate] = useState(today());
  const [priceList, setPriceList] = useState("");
  const [notes, setNotes] = useState("");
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
    return `/purchasing/orders/?${q.toString()}`;
  };
  const orders = useLoad<PurchaseOrder[]>(
    () => apiGet<PurchaseOrder[]>(listUrl()),
    [companyId, debouncedSearch, status, dateFrom, dateTo],
  );
  const reload = async () => {
    orders.setData(await apiGet<PurchaseOrder[]>(listUrl()));
  };
  const actions = useDocAction("/purchasing/orders", reload);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const lineError = draftLineError(lines, { price: true, tax: true });
    if (lineError) return setFormError(lineError);
    const valid = lines.filter((l) => l.product);
    if (!supplier) return setFormError("اختر المورد.");
    if (!branch) return setFormError("اختر الفرع.");
    if (valid.length === 0) return setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<PurchaseOrder>("/purchasing/orders/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        supplier: supplier ? Number(supplier) : null,
        order_date: orderDate,
        price_list: priceList ? Number(priceList) : null,
        notes: notes.trim() || null,
        lines: valid.map((l) => ({
          product: Number(l.product),
          unit: l.unit ? Number(l.unit) : null,
          quantity: l.quantity,
          unit_cost: l.unit_price,
          tax_rate: l.tax_rate,
        })),
      });
      setLines([emptyPricedLine()]);
      setPriceList("");
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/purchasing/orders");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ أمر الشراء");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "أمر شراء جديد" : "أوامر الشراء"}
        subtitle={
          isNew
            ? canCreate
              ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
              : undefined
            : "إنشاء أوامر الشراء للموردين واعتمادها"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/purchasing/orders">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && !canCreate && (
        <CreatePermissionNotice
          subject="أوامر شراء"
          permission="purchasing:create"
          returnTo="/purchasing/orders"
        />
      )}
      {isNew && canCreate && (
        <Card title="بيانات أمر الشراء">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>المورد *</span>
                <SearchSelect
                  bare
                  required
                  ariaLabel="المورد"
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
                <DateInput value={orderDate} onChange={(v) => setOrderDate(v)} required />
              </label>
              <label className="field">
                <span>قائمة أسعار الشراء (اختياري)</span>
                <PriceListSelect companyId={companyId} kind="PURCHASE" value={priceList} onChange={setPriceList} />
              </label>
            </div>
            <label className="field">
              <span>ملاحظات</span>
              <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
            </label>
            <h3 className="sub-title">البنود</h3>
            <div className="purchase-invoice-lines">
              <PricedLinesEditor
                lines={lines}
                onChange={setLines}
                products={lookups.products.data ?? []}
                priceLabel="تكلفة الوحدة"
                saleMode={false}
                priceList={priceList}
                partner={
                  supplier ? { id: supplier, kind: "supplier" } : undefined
                }
                onDate={orderDate}
                tableLayout
                showTotal={false}
                units={productUnits.data ?? []}
              />
            </div>
            <p className="muted small">
              سياسة شراء الفرع (إن وُجدت) قد ترفض إنشاء الأمر: شراء معطّل في
              الفرع أو مورّد خارج المسموحين — وتظهر رسالة الرفض هنا.
            </p>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ أمر الشراء"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/purchasing/orders">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="قائمة أوامر الشراء">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/purchasing/orders/new">+ جديد</CreateLink>
        </div>
        <ErrorBox message={actions.error} />
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الأمر أو اسم المورد…"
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
          <EmptyState title="لا توجد أوامر شراء بعد." />
        ) : (
            <DataTable<PurchaseOrder>
              tableClassName="table--mobile-cards"
              rows={orders.data ?? []}
              rowKey={(o) => o.id}
              columns={[
                {
                  // «التاريخ» نزل سطرًا ثانويًا تحت الرقم: العمودان كانا يخرجان
                  // الجدول 9px عن الحاوية عند 1024 (675 مقابل 666).
                  key: "number",
                  header: "الرقم",
                  className: "nowrap",
                  render: (o) => o.number ?? o.id,
                },
                {
                  key: "order_date",
                  header: "التاريخ",
                  date: true,
                  render: (o) => fmtDateDMY(o.order_date),
                },
                {
                  key: "supplier",
                  header: "المورد",
                  emphasis: "name",
                  render: (o) => o.supplier_name ?? "—",
                  // «الحالة» نزلت سطرًا ثانويًا تحت المورد: العمودان كانا
                  // يخرجان الجدول 9px عن الحاوية عند 1024 (675 مقابل 666).
                  secondary: (o) => <ProcStatusBadge status={o.status} />,
                },
                {
                  key: "lines",
                  header: "البنود",
                  text: true,
                  render: (o) => linesSummary(o.lines ?? []),
                },
                {
                  key: "total",
                  header: "الإجمالي",
                  numeric: true,
                  render: (o) => fmtMoney(o.total ?? 0),
                },
                {
                  key: "actions",
                  header: "إجراءات",
                  render: (o) => {
                    // الخادم يرسل الحالة بحروف صغيرة (draft/approved)؛ المقارنة
                    // الحرفية القديمة كانت تُخفي زرّي «اعتماد/إلغاء» فيبقى عمود
                    // الإجراءات فارغًا. التوحيد هنا يعيد الأزرار لعملها.
                    const status = String(o.status ?? "").toUpperCase();
                    return (
                      <RowActions
                        primary={
                          canApprove && status === "DRAFT" ? (
                            <Button variant="outline-primary" size="sm" type="button" disabled={actions.busy(o.id)} onClick={() => void actions.act(o.id, "approve", o.number)}>
                              اعتماد
                            </Button>
                          ) : (
                            <Button variant="outline-secondary" size="sm" type="button" onClick={() => setHistoryDoc(historyDoc?.id === o.id ? null : o)}>
                              سجل
                            </Button>
                          )
                        }
                      >
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => setAttachDoc(attachDoc?.id === o.id ? null : o)}>
                          {attachDoc?.id === o.id ? "إخفاء المرفقات" : "مرفقات"}
                        </Button>
                        <PrintDocumentButton docType="purchase_order" id={o.id} />
                        {canApprove && (status === "DRAFT" || status === "APPROVED") && (
                          <Button variant="outline-danger" size="sm" type="button" disabled={actions.busy(o.id)} onClick={() => void actions.act(o.id, "cancel")}>
                            إلغاء
                          </Button>
                        )}
                      </RowActions>
                    );
                  },
                },
              ]}
            />
        )}
      </Card>
        </>
      )}
      {attachDoc && (
        <AttachmentsCard
          model="purchasing.purchaseorder"
          objectId={attachDoc.id}
          title={`مرفقات أمر الشراء ${attachDoc.number ?? attachDoc.id}`}
        />
      )}
      {historyDoc && (
        <Card title={`سجل أمر الشراء رقم ${historyDoc.number ?? historyDoc.id}`}>
          <DocumentHistoryPanel endpoint={`/purchasing/orders/${historyDoc.id}/history/`} />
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