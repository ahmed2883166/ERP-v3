import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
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
  formatQty,
  PricedLinesEditor,
  today,
  useDocAction,
  useLookups,
  type PricedLineDraft,
} from "./commercial";
import { PrintDocumentButton } from "../components/PrintDocumentButton";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { DocumentHistoryPanel } from "../components/DocumentHistory";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { RowActions } from "../components/RowActions";
import { rowLinkProps } from "../components/DocumentView";

const STATUS_OPTIONS = [
  { value: "DRAFT", label: "مسودة" },
  { value: "POSTED", label: "مرحّلة" },
  { value: "REVERSED", label: "معكوسة" },
];

export default function SalesReturnsPage() {
  const [historyDoc, setHistoryDoc] = useState<{ id: number; number?: string | null; display_number?: string | null } | null>(null);
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canPost = hasPerm("retail:post");
  const canReverse = hasPerm("retail:reverse");
  const canView = hasPerm("retail:view");
  const companyId = companyIdOf(user);
  // شاشتان مستقلتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/retail/returns/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [customer, setCustomer] = useState("");
  const [branch, setBranch] = useDefaultBranch();
  const [returnDate, setReturnDate] = useState(today());
  const [salesInvoice, setSalesInvoice] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  // ملاحظات حرة على المستند — الخادم يقبلها، والشاشة كانت بلا خانة لها.
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<PricedLineDraft[]>([emptyPricedLine()]);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  // «إخفاء المعكوس» افتراضيًا (طلب أحمد ٢٨/١٢): القوايم تبقى نضيفة،
  // والمستخدم يظهر المعكوس لما يحتاجه بدل ما يلاقيه مخلوطًا بالشغّال.
  const [hideReversed, setHideReversed] = useState(true);
  const isReversedRow = (value?: string | null) => String(value ?? "").toUpperCase() === "REVERSED";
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
    () => isNew
      ? apiGet<SalesInvoice[]>(`/retail/invoices/?company=${companyId}&status=POSTED&include_returnable=1`, { cache: false })
      : Promise.resolve([]),
    [companyId, isNew],
  );
  const reload = async () => {
    returns.setData(await apiGet<SalesReturn[]>(listUrl()));
  };
  const actions = useDocAction("/retail/returns", reload);

  const pickInvoice = (invoiceId: string) => {
    setSalesInvoice(invoiceId);
    setFormError(null);
    if (!invoiceId) {
      setLines([emptyPricedLine()]);
      return;
    }
    const inv = (invoices.data ?? []).find((x) => String(x.id) === invoiceId);
    if (!inv || inv.lines.some((line) => line.remaining_return_quantity == null)) {
      setLines([]);
      setFormError("تعذّر تحديد الكمية المتبقية لهذه الفاتورة.");
      return;
    }
    setCustomer(String(inv.customer ?? ""));
    // فرع المرتجع = فرع الفاتورة الأصلية (الباك-إند يرفض غيره أصلًا)،
    // فيُختار تلقائيًا بدل ما المستخدم يختاره كل مرة.
    if (inv.branch) setBranch(String(inv.branch));
    setLines(
      (inv.lines ?? [])
        .map((l) => ({
          l,
          remaining: Number(l.remaining_return_quantity),
        }))
        .filter(({ remaining }) => remaining > 0)
        .map(({ l, remaining }) => ({
          product: String(l.product),
          quantity: remaining,
          unit_price: Number(l.unit_price),
          tax_rate: Number(l.tax_rate),
          discount_amount: Number(l.discount_amount ?? 0),
          link: l.id ?? null,
          linkLabel: `${l.product_name ?? ""} — متبقي ${formatQty(remaining)} من ${formatQty(Number(l.quantity))}`,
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
    if (valid.length === 0)
      return setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<SalesReturn>("/retail/returns/", {
        branch: branch ? Number(branch) : null,
        customer: customer ? Number(customer) : null,
        sales_invoice: salesInvoice ? Number(salesInvoice) : null,
        treasury_account: treasuryAccount ? Number(treasuryAccount) : null,
        return_date: returnDate,
        notes: notes.trim() || null,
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
      setNotes("");
      setTreasuryAccount("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/retail/returns");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ المرتجع");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "مرتجع مبيعات جديد" : "مرتجعات المبيعات"}
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
            : "إرجاع بضاعة من العملاء وترحيل المرتجع"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/returns">
            ← رجوع للقائمة
          </Link>
        </div>
      )}
      {/* المسار موجود (/retail/returns/new) لكن لم يكن له زر في القائمة،
          فالوصول إليه كان بكتابة الرابط فقط. */}
      {!isNew && canCreate && (
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/retail/returns/new">
            + مرتجع جديد
          </CreateLink>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات المرتجع">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field" style={{ gridColumn: "1 / -1" }}>
                <span>ملاحظات</span>
                <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
              </label>
              <label className="field">
                <span>فاتورة البيع (اختياري — يعبئ البنود)</span>
                {invoices.error && <ErrorBox message={invoices.error} />}
                <select
                  value={salesInvoice}
                  onChange={(e) => pickInvoice(e.target.value)}
                >
                  <option value="">— بدون فاتورة —</option>
                  {(invoices.data ?? [])
                    // مسودة أو معكوسة لا يُرتجَع منها شيء.
                    .filter((inv) => inv.status === "POSTED")
                    .map((inv) => (
                      <option key={inv.id} value={String(inv.id)}>
                        {inv.number ?? inv.id} — {inv.customer_name ?? ""}
                      </option>
                    ))}
                </select>
              </label>
              <label className="field">
                <span>العميل *</span>
                <select
                  value={customer}
                  onChange={(e) => setCustomer(e.target.value)}
                  required
                >
                  <option value="">— اختر العميل —</option>
                  {(lookups.customers.data ?? []).map((c) => (
                    <option key={c.id} value={String(c.id)}>
                      {c.name}
                    </option>
                  ))}
                </select>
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
                <span>حساب الخزينة لرد النقدية (اختياري)</span>
                <select
                  value={treasuryAccount}
                  onChange={(e) => setTreasuryAccount(e.target.value)}
                >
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
                <DateInput value={returnDate} onChange={(v) => setReturnDate(v)} required />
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
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ المرتجع"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/retail/returns">
                رجوع للقائمة
              </Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
          <Card title="قائمة المرتجعات">
            <ErrorBox message={actions.error} />
            <ListFilters
              search={search}
              onSearchChange={setSearch}
              searchPlaceholder="ابحث برقم المرتجع أو اسم العميل…"
              statusOptions={STATUS_OPTIONS}
              status={status}
              onStatusChange={setStatus}
              hideReversed={hideReversed}
              onHideReversedChange={setHideReversed}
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
              <EmptyState title="لا توجد مرتجعات بعد." />
            ) : (
              <DataTable<SalesReturn>
                rows={(returns.data ?? []).filter((row) => !(hideReversed && isReversedRow(row.status)))}
                rowKey={(r) => r.id}
                searchable={false}
                rowProps={(r) => rowLinkProps(`/retail/returns/${r.id}`, navigate)}
                columns={[
                  {
                    key: "number",
                    header: "الرقم",
                    render: (r) => <Link to={`/retail/returns/${r.id}`}>{r.number ?? r.id}</Link>,
                  },
                  {
                    key: "return_date",
                    header: "التاريخ",
                    date: true,
                    render: (r) => fmtDateDMY(r.return_date),
                  },
                  {
                    key: "customer",
                    header: "العميل",
                    emphasis: "name",
                    render: (r) => r.customer_name ?? "—",
                  },
                  {
                    key: "total",
                    header: "الإجمالي",
                    numeric: true,
                    render: (r) => fmtMoney(r.total ?? 0),
                  },
                  {
                    key: "status",
                    header: "الحالة",
                    render: (r) => <DocumentStatusBadge status={r.status} />,
                  },
                  {
                    key: "actions",
                    header: "إجراءات",
                    render: (r) => (
                      <RowActions
                        primary={
                          canView ? <PrintDocumentButton docType="sales_return" id={r.id} /> : undefined
                        }
                      >
                        {canPost && r.status === "DRAFT" && (
                          <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(r.id)} onClick={() => void actions.act(r.id, "post", r.number)}>
                            ترحيل
                          </Button>
                        )}
                        {canReverse && r.status === "POSTED" && (
                          <Button variant="outline-danger" size="sm" type="button" disabled={actions.busy(r.id)} onClick={() => void actions.act(r.id, "reverse", r.number)}>
                            عكس
                          </Button>
                        )}
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => setHistoryDoc(historyDoc?.id === r.id ? null : r)}>
                          سجل
                        </Button>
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
        <Card title={`سجل مرتجع البيع رقم ${historyDoc.number ?? historyDoc.id}`}>
          <DocumentHistoryPanel endpoint={`/retail/returns/${historyDoc.id}/history/`} />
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