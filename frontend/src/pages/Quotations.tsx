import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type Quotation,
  type SalesOrder,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import {
  draftLineError,
  emptyPricedLine,
  PriceListSelect,
  PricedLinesEditor,
  statusAr,
  today,
  useDocAction,
  useLookups,
  type PricedLineDraft,
} from "./commercial";
import { PrintDocumentButton } from "../components/PrintDocumentButton";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { RowActions } from "../components/RowActions";
import { EmptyState } from "../components/EmptyState";
import { SearchSelect } from "../components/SearchSelect";

export default function QuotationsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canEdit = hasPerm("retail:edit");
  const canApprove = hasPerm("retail:approve");
  const canView = hasPerm("retail:view");
  const showActions = canView || canEdit || canApprove || canCreate;
  const companyId = companyIdOf(user);
  // شاشتان: /retail/quotations القائمة، /retail/quotations/new الفورم.
  const isNew = Boolean(useMatch("/retail/quotations/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  // فلتر الحالة (طلب أحمد ٢٨/١٢): عروض الأسعار كانت بلا أي فلتر حالة.
  const [statusFilter, setStatusFilter] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [customer, setCustomer] = useState("");
  const [branch, setBranch] = useDefaultBranch();
  const [quotationDate, setQuotationDate] = useState(today());
  const [validUntil, setValidUntil] = useState("");
  // ملاحظات حرة على المستند — الخادم يقبلها، والشاشة كانت بلا خانة لها.
  const [notes, setNotes] = useState("");
  const [priceList, setPriceList] = useState("");
  const [lines, setLines] = useState<PricedLineDraft[]>([emptyPricedLine()]);

  const quotations = useLoad<Quotation[]>(
    () => apiGet<Quotation[]>(`/retail/quotations/?company=${companyId}`),
    [companyId],
  );
  const reload = async () => {
    quotations.setData(
      await apiGet<Quotation[]>(`/retail/quotations/?company=${companyId}`),
    );
  };
  const actions = useDocAction("/retail/quotations", reload);

  const convert = async (q: Quotation) => {
    const order = await actions.act<SalesOrder>(q.id, "convert_to_order");
    if (order)
      setNotice(
        `تم تحويل العرض ${q.number ?? q.id} إلى أمر بيع ${order.number ?? order.id}.`,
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
    if (valid.length === 0)
      return setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<Quotation>("/retail/quotations/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        customer: customer ? Number(customer) : null,
        quotation_date: quotationDate,
        valid_until: validUntil || null,
        notes: notes.trim() || null,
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
      setValidUntil("");
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع لقائمة عروض الأسعار.
      navigate("/retail/quotations");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ عرض السعر");
    } finally {
      setSaving(false);
    }
  };

  const statusOptions = Array.from(
    new Set((quotations.data ?? []).map((row) => String(row.status ?? "").toUpperCase()).filter(Boolean)),
  ).map((value) => ({ value, label: statusAr(value) }));
  return (
    <div>
      <PageHeader
        title={isNew ? "عرض سعر جديد" : "عروض الأسعار"}
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا بعد الحفظ"
            : "عروض أسعار العملاء وتحويل المقبول منها إلى أمر بيع"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/quotations">
            ← رجوع للقائمة
          </Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات عرض السعر">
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
                <DateInput value={quotationDate} onChange={(v) => setQuotationDate(v)} required />
              </label>
              <label className="field">
                <span>صالح حتى</span>
                <DateInput value={validUntil} onChange={(v) => setValidUntil(v)} />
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
              onDate={quotationDate}
            />
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ عرض السعر"}
              </Button>
              <Link
                className="btn btn-outline-secondary"
                to="/retail/quotations"
              >
                رجوع للقائمة
              </Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <Card title="قائمة عروض الأسعار">
          <ErrorBox message={actions.error} />
          {canCreate && (
            <div style={{ marginBottom: "0.75rem" }}>
              <CreateLink className="btn btn-primary" to="/retail/quotations/new">
                + عرض سعر جديد
              </CreateLink>
            </div>
          )}
          {notice && <div className="success-box">{notice}</div>}
          <label className="field" style={{ maxWidth: "14rem", marginBottom: "0.6rem" }}>
            <span>الحالة</span>
            <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="">كل الحالات</option>
              {statusOptions.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          {quotations.loading ? (
            <Loading />
          ) : quotations.error ? (
            <ErrorBox message={quotations.error} />
          ) : (quotations.data ?? []).length === 0 ? (
            <EmptyState title="لا توجد عروض أسعار بعد." />
          ) : (
            <DataTable<Quotation>
              rows={(quotations.data ?? []).filter((row) =>
                statusFilter ? String(row.status ?? "").toUpperCase() === statusFilter.toUpperCase() : true,
              )}
              rowKey={(q) => q.id}
              columns={[
                { key: "number", header: "الرقم", render: (q) => q.number ?? q.id },
                {
                  key: "quotation_date",
                  header: "التاريخ",
                  date: true,
                  render: (q) => fmtDateDMY(q.quotation_date),
                },
                {
                  key: "customer",
                  header: "العميل",
                  emphasis: "name",
                  render: (q) => q.customer_name ?? "—",
                },
                {
                  key: "total",
                  header: "الإجمالي",
                  numeric: true,
                  render: (q) => fmtMoney(q.total ?? 0),
                },
                { key: "status", header: "الحالة", render: (q) => statusAr(q.status) },
                ...(showActions
                  ? [
                      {
                        key: "actions",
                        header: "إجراءات",
                        render: (q: Quotation) => (
                          <RowActions
                            primary={
                              canView ? (
                                <PrintDocumentButton docType="sales_quotation" id={q.id} />
                              ) : null
                            }
                          >
                            {canEdit && q.status === "DRAFT" && (
                              <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(q.id)} onClick={() => void actions.act(q.id, "send")}>
                                إرسال
                              </Button>
                            )}
                            {canApprove && (q.status === "SENT" || q.status === "DRAFT") && (
                              <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(q.id)} onClick={() => void actions.act(q.id, "accept")}>
                                قبول
                              </Button>
                            )}
                            {canEdit && (q.status === "SENT" || q.status === "DRAFT") && (
                              <Button variant="outline-danger" size="sm" type="button" disabled={actions.busy(q.id)} onClick={() => void actions.act(q.id, "reject")}>
                                رفض
                              </Button>
                            )}
                            {canCreate && q.status === "ACCEPTED" && (
                              <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(q.id)} onClick={() => void convert(q)}>
                                تحويل لأمر بيع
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
    </div>
  );
}
