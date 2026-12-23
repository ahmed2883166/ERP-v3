// سجل حركة المخزون (الحزمة ب): دفتر دخول/خروج لكل منتج مع رصيد جارٍ —
// مصدره سجلات StockMovement نفسها التي تكتبها مسارات المخزون القائمة.
import { useState } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type StockLedger,
  type StockLedgerRow,
} from "../api";
import { useAuth } from "../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { monthStart, today, useLookups } from "./commercial";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { EmptyState } from "../components/EmptyState";

// أنواع حركة المخزون كما يعرّفها الخادم (retail.StockMovement.Kind) — كانت
// القائمة تحتوي ADJUSTMENT/COUNT/POS_SALE/MANUFACTURING وهي أنواع غير موجودة
// في الخادم فتعطي صفرًا دائمًا، بينما الأنواع الحقيقية (تسوية زيادة/عجز،
// صرف مشروع، رصيد افتتاحي…) لم تكن قابلة للتصفية.
const KIND_AR: Record<string, string> = {
  PURCHASE_RECEIPT: "استلام مشتريات",
  SALE: "بيع",
  SALES_RETURN: "مرتجع مبيعات",
  PURCHASE_RETURN: "مرتجع مشتريات",
  TRANSFER_IN: "تحويل وارد",
  TRANSFER_OUT: "تحويل صادر",
  DELIVERY: "إذن تسليم",
  ADJUSTMENT_GAIN: "تسوية (زيادة)",
  ADJUSTMENT_LOSS: "تسوية (عجز)",
  DAMAGE: "تلف",
  PROJECT_ISSUE: "صرف لمشروع مقاولات",
  OPENING: "رصيد افتتاحي",
  OPENING_REVERSAL: "عكس رصيد افتتاحي",
  NRV_WRITE_DOWN: "تخفيض قيمة مخزون",
};

export default function StockMovementsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [product, setProduct] = useState("");
  const [branch, setBranch] = useState("");
  const [kind, setKind] = useState("");
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());

  const ledgerUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    // الصنف فلتر اختياري: بلا اختيار تظهر حركات كل الأصناف في الفترة.
    if (product) q.set("product", product);
    if (branch) q.set("branch", branch);
    if (kind) q.set("kind", kind);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    return `/retail/stock-movements/ledger/?${q.toString()}`;
  };
  const ledger = useLoad<StockLedger>(
    () =>
      ledgerUrl()
        ? apiGet<StockLedger>(ledgerUrl())
        : Promise.resolve({ opening_balance: "0", rows: [], closing_balance: "0" }),
    [companyId, product, branch, kind, dateFrom, dateTo],
  );

  const productName =
    (lookups.products.data ?? []).find((p) => String(p.id) === product)?.name ?? "";

  return (
    <div>
      <PageHeader
        title="سجل حركة المخزون"
        subtitle="دفتر دخول وخروج لكل منتج مع رصيد افتتاحي وجارٍ — مثل أودو"
      />
      <Card title="اختر المنتج والفترة">
        <div className="form-grid">
          <label className="field">
            <span>المنتج *</span>
            <select value={product} onChange={(e) => setProduct(e.target.value)}>
              <option value="">— اختر المنتج —</option>
              {(lookups.products.data ?? []).map((p) => (
                <option key={p.id} value={String(p.id)}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>الفرع</span>
            <select value={branch} onChange={(e) => setBranch(e.target.value)}>
              <option value="">— كل الفروع —</option>
              {(lookups.branches.data ?? []).map((b) => (
                <option key={b.id} value={String(b.id)}>
                  {b.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>نوع الحركة</span>
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="">— الكل —</option>
              {Object.entries(KIND_AR).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>من</span>
            <DateInput value={dateFrom} onChange={(v) => setDateFrom(v)} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={(v) => setDateTo(v)} />
          </label>
        </div>
      </Card>

      {ledger.loading ? (
        <Loading />
      ) : ledger.error ? (
        <ErrorBox message={ledger.error} />
      ) : (
        <Card title={product ? `سجل حركة: ${productName}` : "سجل حركة المخزون — كل الأصناف"}>
          <p>
            الرصيد الافتتاحي: <strong>{ledger.data?.opening_balance ?? "0"}</strong>
            {" — "}
            الرصيد الختامي: <strong>{ledger.data?.closing_balance ?? "0"}</strong>
            {" — "}
            عدد الحركات: <strong>{ledger.data?.count ?? (ledger.data?.rows ?? []).length}</strong>
          </p>
          {(ledger.data?.rows ?? []).length === 0 ? (
            <EmptyState title="لا توجد حركات في هذه الفترة." />
          ) : (
            <DataTable<StockLedgerRow>
              rows={ledger.data?.rows ?? []}
              rowKey={(r, i) => `${r.id ?? "row"}-${i}`}
              columns={[
                { key: "date", header: "التاريخ", date: true, render: (r) => fmtDateDMY(r.date) },
                {
                  key: "product",
                  header: "الصنف",
                  emphasis: "name",
                  render: (r) => r.product_name ?? "—",
                },
                {
                  key: "kind",
                  header: "النوع",
                  render: (r) => r.kind_display ?? KIND_AR[r.kind] ?? r.kind,
                },
                {
                  key: "source",
                  header: "المستند",
                  render: (r) => `${r.source_type ?? "—"}${r.source_id ? ` #${r.source_id}` : ""}`,
                },
                {
                  key: "quantity_in",
                  header: "داخل",
                  numeric: true,
                  render: (r) => Number(r.quantity_in) || "—",
                },
                {
                  key: "quantity_out",
                  header: "خارج",
                  numeric: true,
                  render: (r) => Number(r.quantity_out) || "—",
                },
                {
                  key: "unit_cost",
                  header: "تكلفة الوحدة",
                  numeric: true,
                  render: (r) => (r.unit_cost != null ? fmtMoney(Number(r.unit_cost)) : "—"),
                },
                {
                  key: "total_cost",
                  header: "التكلفة",
                  numeric: true,
                  render: (r) => (r.total_cost != null ? fmtMoney(Number(r.total_cost)) : "—"),
                },
                {
                  key: "balance",
                  header: "الرصيد الجاري",
                  numeric: true,
                  emphasis: "total",
                  render: (r) => <strong>{r.balance}</strong>,
                },
              ]}
            />
          )}
        </Card>
      )}
    </div>
  );
}
