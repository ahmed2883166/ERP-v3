// حركات العملاء والموردين: جدول واحد فيه حركات كل الأطراف مرتّبة بالتاريخ،
// بنفس منطق كشف الحساب (كل الحركات، الرصيد الافتتاحي، بلا فلتر حالة) —
// الرصيد بعد كل حركة يخص طرفها، فالسطر يقرأ من كشف طرفه لا من مجموع الشاشة.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney, type Partner } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportEmpty } from "../../components/ReportEmpty";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { fmtDateDMY } from "../../dates";
import { labelOf, DOC_TYPE_AR } from "../../labels";
import { today } from "../commercial";

interface MovementRow {
  date: string;
  partner_id: number;
  partner_name: string;
  partner_type: string;
  doc_type: string;
  number: string;
  debit: string;
  credit: string;
  balance: string;
  is_opening: boolean;
}

interface PartnersMovementsData {
  company: number;
  date_from: string;
  date_to: string;
  partner_type: string;
  rows: MovementRow[];
  totals: { debit: string; credit: string };
  row_count: number;
  partners_count: number;
  doc_types: string[];
}

// أنواع الحركات التي ينتجها كشف الحساب — للفلترة بلا طلب إضافي.
const DOC_TYPES = [
  "فاتورة مبيعات",
  "عكس فاتورة مبيعات",
  "إيصال تحصيل",
  "عكس إيصال تحصيل",
  "مرتجع مبيعات",
  "فاتورة شراء",
  "عكس فاتورة شراء",
  "دفعة لمورّد",
  "عكس دفعة لمورّد",
  "مرتجع مورّد",
  "رصيد افتتاحي",
  "رصيد ما قبل الفترة",
];

export function PartnersMovementsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState(today());
  const [partnerType, setPartnerType] = useState<"all" | "customer" | "supplier">("all");
  const [partnerId, setPartnerId] = useState("");
  const [docType, setDocType] = useState("");
  const [applied, setApplied] = useState({
    from: "",
    to: today(),
    type: "all" as "all" | "customer" | "supplier",
    partner: "",
    docType: "",
  });

  const partners = useLoad<Partner[]>(
    () =>
      partnerType === "supplier"
        ? apiGet<Partner[]>(`/partners/suppliers/?company=${companyId}`)
        : apiGet<Partner[]>(`/partners/customers/?company=${companyId}`),
    [companyId, partnerType],
  );

  const query = (() => {
    const parts = [
      `company=${companyId}`,
      `partner_type=${applied.type}`,
      `date_to=${applied.to}`,
    ];
    if (applied.from) parts.push(`date_from=${applied.from}`);
    if (applied.partner) parts.push(`partner=${applied.partner}`);
    if (applied.docType) parts.push(`doc_types=${encodeURIComponent(applied.docType)}`);
    return parts.join("&");
  })();

  const rep = useLoad<PartnersMovementsData>(
    () => apiGet<PartnersMovementsData>(`/reports/partners-movements/?${query}`),
    [query],
  );
  const report = rep.data;

  return (
    <div>
      <PageHeader
        title="حركات العملاء والموردين"
        subtitle="كل الأطراف في جدول واحد — حركة حركة برصيدها بعدها"
      />
      <Card title="الفلاتر">
        <div className="form-grid-inline">
          <label className="field">
            <span>النوع</span>
            <select
              value={partnerType}
              onChange={(e) => {
                setPartnerType(e.target.value as "all" | "customer" | "supplier");
                setPartnerId("");
              }}
            >
              <option value="all">الكل</option>
              <option value="customer">عملاء</option>
              <option value="supplier">موردون</option>
            </select>
          </label>
          <label className="field">
            <span>الطرف</span>
            <select
              value={partnerId}
              onChange={(e) => setPartnerId(e.target.value)}
              disabled={partnerType === "all"}
            >
              <option value="">— الكل —</option>
              {(partners.data ?? []).map((p) => (
                <option key={p.id} value={String(p.id)}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>نوع الحركة</span>
            <select value={docType} onChange={(e) => setDocType(e.target.value)}>
              <option value="">الكل</option>
              {(report?.doc_types?.length ? report.doc_types : DOC_TYPES).map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>من (فاضي = كل الحركات)</span>
            <DateInput value={dateFrom} onChange={setDateFrom} placeholder="من أول حركة" />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() =>
                setApplied({ from: dateFrom, to: dateTo, type: partnerType, partner: partnerId, docType })
              }
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="الحركات">
        <ReportToolbar
          path="/reports/partners-movements/"
          query={query}
          disabled={!report}
          onPrint={() => window.print()}
        />
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <p className="muted empty-hint">اضغط «عرض» لتحميل الحركات.</p>
        ) : (
          <>
            <div className="kpi-row">
              <div className="kpi">
                <span>عدد الحركات</span>
                <strong>{report.row_count}</strong>
              </div>
              <div className="kpi">
                <span>عدد الأطراف</span>
                <strong>{report.partners_count}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي مدين</span>
                <strong>{fmtMoney(report.totals.debit)}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي دائن</span>
                <strong>{fmtMoney(report.totals.credit)}</strong>
              </div>
            </div>
            {report.rows.length === 0 ? (
              <ReportEmpty
                from={applied.from}
                to={applied.to}
                hint="لا حركات لهذه الفلاتر — وسّع الفترة أو غيّر الطرف."
              />
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>التاريخ</th>
                      <th>الطرف</th>
                      <th>النوع</th>
                      <th>نوع الحركة</th>
                      <th>المستند</th>
                      <th>مدين</th>
                      <th>دائن</th>
                      <th>الرصيد بعد الحركة</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.rows.map((row, i) => (
                      <tr key={`${row.partner_id}-${row.date}-${row.number}-${i}`}>
                        <td className="nowrap">{fmtDateDMY(row.date)}</td>
                        <td>{row.partner_name}</td>
                        <td>{row.partner_type === "supplier" ? "مورّد" : "عميل"}</td>
                        <td>{labelOf(DOC_TYPE_AR, row.doc_type, row.doc_type)}</td>
                        <td>{row.number || "—"}</td>
                        <td className="num">{fmtMoney(row.debit)}</td>
                        <td className="num">{fmtMoney(row.credit)}</td>
                        <td className="num">
                          <strong>{fmtMoney(row.balance)}</strong>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </Card>
    </div>
  );
}
