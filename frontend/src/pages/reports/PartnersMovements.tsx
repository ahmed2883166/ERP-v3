// حركات العملاء والموردين: جدول واحد فيه حركات كل الأطراف مرتّبة بالتاريخ،
// بنفس منطق كشف الحساب (كل الحركات، الرصيد الافتتاحي، بلا فلتر حالة) —
// الرصيد بعد كل حركة يخص طرفها، فالسطر يقرأ من كشف طرفه لا من مجموع الشاشة.
import { useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, companyIdOf, fmtMoney, type Partner } from "../../api";
import { SummaryStrip } from "../../components/SummaryStrip";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, type DataTableColumn } from "../../components/ui";
import { ReportEmpty } from "../../components/ReportEmpty";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
<<<<<<< ours
import { fmtDateDMY, todayISO } from "../../dates";
import { fmtDateArLong } from "../../datesAr";
import { useCompanyHeader } from "../../components/PrintPreview";
import { ReportPrintHost, useReportPrint } from "../../components/reportPrintHost";
import { StatementSheet } from "../../components/StatementSheet";
=======
import { fmtDateDMY } from "../../dates";
>>>>>>> theirs
import { movementTypeAr } from "./PartnerStatement";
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

  // طباعة مباشرة على ورقة A4 (٢٨/١٢): الشاشة كانت بتطبع بـwindow.print()
  // بلا `.print-area`، وCSS الطباعة ما بيطبعش غير `.print-area` — فالورقة
  // كانت تطلع فاضية. بقت زي بقية التقارير: ورقة StatementSheet مطبوعة
  // وحدها بنفس أعمدة الشاشة (مدين/دائن/الرصيد بعد الحركة).
  const print = useReportPrint();
  const printHeader = useCompanyHeader(true);
  const rep = useLoad<PartnersMovementsData>(
    () => apiGet<PartnersMovementsData>(`/reports/partners-movements/?${query}`),
    [query],
  );
  const report = rep.data;
  // نفس الأعمدة الثمانية وبنفس الترتيب، عبر الجدول الموحّد DataTable.
  const columns: DataTableColumn<MovementRow>[] = [
    { key: "date", header: "التاريخ", date: true, render: (row) => fmtDateDMY(row.date) },
    {
      // «النوع» و«نوع الحركة» و«المستند» كانوا ثلاثة أعمدة (20.5rem) تخرج
      // الجدول عن الحاوية عند 1024؛ نزلوا سطرًا ثانويًا تحت اسم الطرف
      // (نفس معيار صف التفاصيل المصغّر في الشيكات).
      key: "partner_name",
      header: "الطرف",
      text: true,
      // اسم الطرف رابط يفتح كشف حسابه بنفس الفترة — ومن الكشف يروح للأستاذ.
      render: (row) => (
        <Link
          to={`/reports/statement?party=partner&partner=${row.partner_id}&partner_type=${row.partner_type}&from=${applied.from}&to=${applied.to}`}
        >
          {row.partner_name}
        </Link>
      ),
      secondary: (row) =>
        [
          row.partner_type === "supplier" ? "مورّد" : "عميل",
          movementTypeAr(row.doc_type),
          row.number || "—",
        ].join(" · "),
    },
    { key: "debit", header: "مدين", numeric: true, width: "6.5rem", render: (row) => fmtMoney(row.debit) },
    { key: "credit", header: "دائن", numeric: true, width: "6.5rem", render: (row) => fmtMoney(row.credit) },
    {
      key: "balance",
      header: "الرصيد بعد الحركة",
      numeric: true,
      width: "7rem",
      className: "balance",
      render: (row) => <strong>{fmtMoney(row.balance)}</strong>,
    },
  ];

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
          onPrint={print.start}
        />
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <p className="muted empty-hint">اضغط «عرض» لتحميل الحركات.</p>
        ) : (
          <>
            {/* نفس شريط الملخّص الرقيق بتاع كشف الحساب وأعمار الذمم (قرار
                أحمد ٢٨/١٢): البطاقات الأربع الكبيرة كانت بتاخد الشاشة كلها
                على ٣٩٠ والجدول هو البطل. */}
            <SummaryStrip
              items={[
                { label: "عدد الحركات", value: String(report.row_count) },
                { label: "عدد الأطراف", value: String(report.partners_count) },
                { label: "إجمالي مدين", value: fmtMoney(report.totals.debit), strong: true },
                { label: "إجمالي دائن", value: fmtMoney(report.totals.credit), strong: true },
              ]}
            />
            {/* خمسة أعمدة: قاعدة الكروت التلقائية (ستة أعمدة أو أكتر) ما
                كانتش بتشتغل، فالأعمدة الأخيرة (دائن/الرصيد بعد الحركة) كانت
                تُقصّ خارج الحاوية على ٣٩٠ — يعني المستخدم مش شايف رصيده.
                الطلب الصريح للكروت يخلي كل خلية سطر «عنوان: قيمة» بعنوانها،
                زي كشف الحساب بالظبط. */}
            {report.rows.length === 0 ? (
              <ReportEmpty
                from={applied.from}
                to={applied.to}
                hint="لا حركات لهذه الفلاتر — وسّع الفترة أو غيّر الطرف."
              />
            ) : (
              <DataTable
                tableClassName="table-cards"
                columns={columns}
                rows={report.rows}
                rowKey={(row, i) => `${row.partner_id}-${row.date}-${row.number}-${i}`}
              />
            )}
          </>
        )}
      </Card>

      {print.printing && report && (
        <ReportPrintHost paper="a4" onDone={print.stop}>
          <StatementSheet
            title="حركات العملاء والموردين"
            header={{
              companyName: printHeader?.name,
              logo: printHeader?.logo,
              address: printHeader?.address,
              taxNumber: printHeader?.tax_number,
              phone: printHeader?.phone,
              email: printHeader?.email,
            }}
            period={`الفترة من ${applied.from ? fmtDateDMY(applied.from) : "أول حركة"} إلى ${fmtDateDMY(applied.to)}`}
            printDate={fmtDateArLong(todayISO())}
            meta={[
              { label: "عدد الحركات", value: String(report.row_count) },
              { label: "عدد الأطراف", value: String(report.partners_count) },
              { label: "إجمالي مدين", value: fmtMoney(report.totals.debit) },
              { label: "إجمالي دائن", value: fmtMoney(report.totals.credit) },
            ]}
            columns={[
              { label: "التاريخ" },
              { label: "الطرف" },
              { label: "مدين", numeric: true },
              { label: "دائن", numeric: true },
              { label: "الرصيد بعد الحركة", numeric: true },
            ]}
            rows={report.rows.map((row) => ({
              cells: [
                fmtDateDMY(row.date),
                `${row.partner_name} — ${movementTypeAr(row.doc_type)}${row.number ? ` (${row.number})` : ""}`,
                fmtMoney(row.debit),
                fmtMoney(row.credit),
                <strong key="b">{fmtMoney(row.balance)}</strong>,
              ],
            }))}
            footerNote="حركات العملاء والموردين — كل الأطراف في جدول واحد"
          />
        </ReportPrintHost>
      )}
    </div>
  );
}
