import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, companyIdOf, fmtMoney, type SalesInvoice } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import {
  Card,
  DataTable,
  DocumentStatusBadge,
  ErrorBox,
  Loading,
  PageHeader,
  useLoad,
  CreateLink,
} from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import {
  draftLineError,
  emptyPricedLine,
  PricedLinesEditor,
  today,
  useDocAction,
  useLookups,
  type PricedLineDraft,
} from "./commercial";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { RowActions } from "../components/RowActions";

/** مستند استبدال منتج كما يعيده الخادم. */
type ProductExchange = {
  id: number;
  number: string;
  exchange_date: string;
  status: string;
  customer?: number | null;
  customer_name?: string | null;
  sales_invoice?: number | null;
  sales_invoice_number?: string | null;
  sales_return_number?: string | null;
  replacement_invoice_number?: string | null;
  receipt_number?: string | null;
  returned_total: string;
  replacement_total: string;
  difference: string;
  lines: {
    id: number;
    side: "RETURNED" | "REPLACEMENT";
    product: number;
    product_name?: string | null;
    quantity: string;
    unit_price: string;
  }[];
};

type ExchangeReportRow = {
  id: number;
  number: string;
  exchange_date: string;
  customer_name: string;
  returned_items: string;
  replacement_items: string;
  difference: string;
  status: string;
};

const STATUS_OPTIONS = [
  { value: "DRAFT", label: "مسودة" },
  { value: "POSTED", label: "مرحّل" },
  { value: "REVERSED", label: "معكوس" },
];

const lineTotal = (line: PricedLineDraft) =>
  (Number(line.quantity) || 0) * (Number(line.unit_price) || 0);

export default function ProductExchangesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canPost = hasPerm("retail:post");
  const canReverse = hasPerm("retail:reverse");
  const companyId = companyIdOf(user);
  const isNew = Boolean(useMatch("/retail/exchanges/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [salesInvoice, setSalesInvoice] = useState("");
  const [exchangeDate, setExchangeDate] = useState(today());
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [notes, setNotes] = useState("");
  const [returnedLines, setReturnedLines] = useState<PricedLineDraft[]>([emptyPricedLine()]);
  const [replacementLines, setReplacementLines] = useState<PricedLineDraft[]>([emptyPricedLine()]);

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
    return `/retail/exchanges/?${q.toString()}`;
  };
  const exchanges = useLoad<ProductExchange[]>(
    () => apiGet<ProductExchange[]>(listUrl()),
    [companyId, debouncedSearch, status, dateFrom, dateTo],
  );
  const invoices = useLoad<SalesInvoice[]>(
    () =>
      isNew
        ? apiGet<SalesInvoice[]>(`/retail/invoices/?company=${companyId}&status=POSTED`, { cache: false })
        : Promise.resolve([]),
    [companyId, isNew],
  );
  const report = useLoad<ExchangeReportRow[]>(
    () =>
      isNew
        ? Promise.resolve([])
        : apiGet<ExchangeReportRow[]>(
            `/retail/exchanges/report/?company=${companyId}${dateFrom ? `&date_from=${dateFrom}` : ""}${
              dateTo ? `&date_to=${dateTo}` : ""
            }`,
          ),
    [companyId, isNew, dateFrom, dateTo],
  );
  const reload = async () => {
    exchanges.setData(await apiGet<ProductExchange[]>(listUrl()));
    report.setData(
      await apiGet<ExchangeReportRow[]>(
        `/retail/exchanges/report/?company=${companyId}${dateFrom ? `&date_from=${dateFrom}` : ""}${
          dateTo ? `&date_to=${dateTo}` : ""
        }`,
      ),
    );
  };
  const actions = useDocAction("/retail/exchanges", reload);

  const returnedTotal = returnedLines.reduce((sum, line) => sum + lineTotal(line), 0);
  const replacementTotal = replacementLines.reduce((sum, line) => sum + lineTotal(line), 0);
  const difference = replacementTotal - returnedTotal;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!salesInvoice) return setFormError("اختر الفاتورة الأصلية.");
    const returnedError = draftLineError(returnedLines, { price: true, tax: true });
    if (returnedError) return setFormError(`الصنف المُرتجع: ${returnedError}`);
    const replacementError = draftLineError(replacementLines, { price: true, tax: true });
    if (replacementError) return setFormError(`الصنف البديل: ${replacementError}`);
    const returned = returnedLines.filter((line) => line.product);
    const replacement = replacementLines.filter((line) => line.product);
    if (!returned.length) return setFormError("أضف الصنف المُرتجع.");
    if (!replacement.length) return setFormError("أضف الصنف البديل.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<ProductExchange>("/retail/exchanges/", {
        sales_invoice: Number(salesInvoice),
        exchange_date: exchangeDate,
        treasury_account: treasuryAccount ? Number(treasuryAccount) : null,
        notes: notes.trim() || null,
        lines: [
          ...returned.map((line) => ({
            side: "RETURNED",
            product: Number(line.product),
            quantity: line.quantity,
            unit_price: line.unit_price,
            tax_rate: line.tax_rate,
          })),
          ...replacement.map((line) => ({
            side: "REPLACEMENT",
            product: Number(line.product),
            quantity: line.quantity,
            unit_price: line.unit_price,
            tax_rate: line.tax_rate,
          })),
        ],
      });
      setReturnedLines([emptyPricedLine()]);
      setReplacementLines([emptyPricedLine()]);
      setSalesInvoice("");
      setNotes("");
      setTreasuryAccount("");
      navigate("/retail/exchanges");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الاستبدال");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "استبدال منتج جديد" : "استبدالات المنتجات"}
        subtitle={
          isNew
            ? "صنف يرجع وصنف بديل يستلمه العميل — الفرق وحده يُحصَّل أو يُسجَّل على حسابه"
            : "مرتجع + بديل في مستند واحد، والفرق وحده هو ما يُحصَّل من العميل"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/exchanges">
            ← رجوع للقائمة
          </Link>
        </div>
      )}
      {!isNew && canCreate && (
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/retail/exchanges/new">
            + استبدال جديد
          </CreateLink>
        </div>
      )}

      {isNew && canCreate && (
        <Card title="بيانات الاستبدال">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>الفاتورة الأصلية *</span>
                {invoices.error && <ErrorBox message={invoices.error} />}
                <select value={salesInvoice} onChange={(e) => setSalesInvoice(e.target.value)} required>
                  <option value="">— اختر الفاتورة —</option>
                  {(invoices.data ?? [])
                    .filter((inv) => inv.status === "POSTED")
                    .map((inv) => (
                      <option key={inv.id} value={String(inv.id)}>
                        {inv.number ?? inv.id} — {inv.customer_name ?? ""}
                      </option>
                    ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={exchangeDate} onChange={(v) => setExchangeDate(v)} required />
              </label>
              <label className="field">
                <span>خزينة تحصيل الفرق (اختياري)</span>
                <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)}>
                  <option value="">— الفرق على حساب العميل —</option>
                  {(lookups.treasury.data ?? []).map((t) => (
                    <option key={t.id} value={String(t.id)}>
                      {t.name} ({t.kind})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field" style={{ gridColumn: "1 / -1" }}>
                <span>ملاحظات</span>
                <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
              </label>
            </div>
            <h3 className="sub-title">الصنف المُرتجع (يرجع للمخزن بطبقة تكلفته)</h3>
            <PricedLinesEditor
              lines={returnedLines}
              onChange={setReturnedLines}
              products={lookups.products.data ?? []}
              priceLabel="سعر الوحدة"
              saleMode
            />
            <h3 className="sub-title">الصنف البديل (يخرج من المخزن بطبقة تكلفته)</h3>
            <PricedLinesEditor
              lines={replacementLines}
              onChange={setReplacementLines}
              products={lookups.products.data ?? []}
              priceLabel="سعر الوحدة"
              saleMode
            />
            <p>
              إجمالي المرتجع: <strong>{fmtMoney(returnedTotal)}</strong> · إجمالي البديل:{" "}
              <strong>{fmtMoney(replacementTotal)}</strong> · الفرق: <strong>{fmtMoney(difference)}</strong>
              {difference > 0
                ? " (يُحصَّل من العميل)"
                : difference < 0
                  ? " (رصيد لصالح العميل يُرد بمستند استرداد)"
                  : " (لا فرق)"}
            </p>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ الاستبدال"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/retail/exchanges">
                رجوع للقائمة
              </Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
          <Card title="قائمة الاستبدالات">
            <ErrorBox message={actions.error} />
            <ListFilters
              search={search}
              onSearchChange={setSearch}
              searchPlaceholder="ابحث برقم الاستبدال أو اسم العميل…"
              statusOptions={STATUS_OPTIONS}
              status={status}
              onStatusChange={setStatus}
              showDates
              dateFrom={dateFrom}
              dateTo={dateTo}
              onDateFromChange={setDateFrom}
              onDateToChange={setDateTo}
              count={(exchanges.data ?? []).length}
              onClear={() => {
                setSearch("");
                setStatus("");
                setDateFrom("");
                setDateTo("");
              }}
            />
            {exchanges.loading ? (
              <Loading />
            ) : exchanges.error ? (
              <ErrorBox message={exchanges.error} />
            ) : (exchanges.data ?? []).length === 0 ? (
              <EmptyState title="لا توجد استبدالات بعد." />
            ) : (
              <DataTable<ProductExchange>
                rows={exchanges.data ?? []}
                rowKey={(r) => r.id}
                searchable={false}
                tableClassName="table--mobile-cards"
                columns={[
                  {
                    key: "number",
                    header: "الرقم",
                    render: (r) => r.number ?? r.id,
                  },
                  {
                    key: "exchange_date",
                    header: "التاريخ",
                    date: true,
                    render: (r) => fmtDateDMY(r.exchange_date),
                  },
                  {
                    key: "customer",
                    header: "العميل",
                    emphasis: "name",
                    render: (r) => r.customer_name ?? "—",
                  },
                  {
                    key: "returned",
                    header: "الصنف المُرتجع",
                    render: (r) =>
                      r.lines
                        .filter((line) => line.side === "RETURNED")
                        .map((line) => `${line.product_name ?? ""} × ${line.quantity}`)
                        .join("، ") || "—",
                  },
                  {
                    key: "replacement",
                    header: "الصنف البديل",
                    render: (r) =>
                      r.lines
                        .filter((line) => line.side === "REPLACEMENT")
                        .map((line) => `${line.product_name ?? ""} × ${line.quantity}`)
                        .join("، ") || "—",
                  },
                  {
                    key: "difference",
                    header: "الفرق",
                    numeric: true,
                    render: (r) => fmtMoney(Number(r.difference)),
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
                      <RowActions>
                        {canPost && r.status === "DRAFT" && (
                          <Button
                            variant="outline-secondary"
                            size="sm"
                            type="button"
                            disabled={actions.busy(r.id)}
                            onClick={() => void actions.act(r.id, "post", r.number)}
                          >
                            ترحيل
                          </Button>
                        )}
                        {canReverse && r.status === "POSTED" && (
                          <Button
                            variant="outline-danger"
                            size="sm"
                            type="button"
                            disabled={actions.busy(r.id)}
                            onClick={() => void actions.act(r.id, "reverse", r.number)}
                          >
                            عكس
                          </Button>
                        )}
                      </RowActions>
                    ),
                  },
                ]}
              />
            )}
          </Card>

          <Card title="تقرير الاستبدالات">
            {report.loading ? (
              <Loading />
            ) : report.error ? (
              <ErrorBox message={report.error} />
            ) : (report.data ?? []).length === 0 ? (
              <EmptyState title="لا توجد استبدالات في هذه الفترة." />
            ) : (
              <DataTable<ExchangeReportRow>
                rows={report.data ?? []}
                rowKey={(r) => r.id}
                searchable={false}
                tableClassName="table--mobile-cards"
                columns={[
                  { key: "exchange_date", header: "التاريخ", date: true, render: (r) => fmtDateDMY(r.exchange_date) },
                  { key: "number", header: "الرقم", render: (r) => r.number },
                  { key: "customer", header: "العميل", emphasis: "name", render: (r) => r.customer_name || "—" },
                  { key: "returned", header: "الصنف المُرتجع", render: (r) => r.returned_items || "—" },
                  { key: "replacement", header: "الصنف البديل", render: (r) => r.replacement_items || "—" },
                  {
                    key: "difference",
                    header: "الفرق",
                    numeric: true,
                    render: (r) => fmtMoney(Number(r.difference)),
                  },
                ]}
              />
            )}
          </Card>
        </>
      )}
    </div>
  );
}
