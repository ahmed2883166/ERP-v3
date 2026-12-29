// شاشتان مساعدتان لنشاط الاستيراد والتصدير:
//   1) هامش الاعتماد المستندي وسداده — /foreigntrade/lc-margins
//   2) مستند سداد مستحقات التكاليف (حساب 2120) — /foreigntrade/cost-payments
//
// الأسماء هنا مطابقة لعقد الـbackend (ft35/36/40): فتح الاعتماد يحمل
// الهامش، والسداد يستهلكه، والإقفال يعيد المتبقي. وسداد 2120 مستند مستقل
// على /foreigntrade/accrued-settlements/. تفاصيل المابات في ASSUMPTIONS.md.
import { useState, type FormEvent } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Partner } from "../../api";
import { useAuth } from "../../auth";
import { Button } from "../../components/Button";
import { DateInput } from "../../components/DateInput";
import {
  Card,
  DataTable,
  ErrorBox,
  LoadError,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
  type DataTableColumn,
} from "../../components/ui";
import { fmtDateDMY } from "../../dates";
import { usePermissions } from "../../permissions";
import { SearchSelect } from "../../components/SearchSelect";

interface TreasuryAccountOption {
  id: number;
  name: string;
}

interface LcRow {
  id: number;
  number: string;
  bank_name: string;
  supplier_name: string | null;
  shipment_number: string | null;
  amount: string;
  currency_code?: string | null;
  status: string;
  treasury_account?: number | null;
  margin_amount?: string | null;
  margin_used?: string | null;
  margin_balance?: string | null;
  opened_at?: string | null;
  settled_at?: string | null;
  closed_at?: string | null;
}

interface AccruedSettlementRow {
  id: number;
  number: string;
  settlement_date: string;
  amount: string;
  shipment?: number | null;
  shipment_number?: string | null;
  customs_declaration?: number | null;
  declaration_no?: string | null;
  supplier?: number | null;
  supplier_name?: string | null;
  cost_kind?: string | null;
  treasury_account?: number | null;
  treasury_name?: string | null;
  notes?: string;
}

interface ShipmentOption {
  id: number;
  display_number: string;
  direction?: string;
}

interface DeclarationOption {
  id: number;
  shipment: number;
  declaration_no: string;
}

const LC_STATUS_BADGE: Record<string, { label: string; tone: BadgeTone }> = {
  DRAFT: { label: "مسودة", tone: "grey" },
  OPEN: { label: "مفتوح", tone: "green" },
  AMENDED: { label: "معدّل", tone: "amber" },
  SETTLED: { label: "مسدّد", tone: "blue" },
  CANCELLED: { label: "ملغي", tone: "red" },
};

const COST_KINDS = [
  { value: "FREIGHT", label: "شحن دولي" },
  { value: "INSURANCE", label: "تأمين" },
  { value: "CUSTOMS", label: "رسوم جمركية" },
  { value: "PORT", label: "رسوم ميناء" },
  { value: "INLAND", label: "نقل داخلي" },
  { value: "OTHER", label: "أخرى" },
];

function lcBadge(status: string) {
  const badge = LC_STATUS_BADGE[status] ?? { label: status, tone: "grey" as BadgeTone };
  return <StatusBadge tone={badge.tone}>{badge.label}</StatusBadge>;
}

function errorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  return String(error);
}

function textCell(value: string | null | undefined) {
  return value && String(value).trim() ? value : "—";
}

// ------------------------------------------------------------------ الهامش

type LcAction = "open" | "settle" | "close";

export function LcMarginsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("foreigntrade:post");
  const [refreshKey, setRefreshKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [action, setAction] = useState<{ lc: LcRow; kind: LcAction } | null>(null);
  const [treasury, setTreasury] = useState("");
  const [marginAmount, setMarginAmount] = useState("");
  const [amountFc, setAmountFc] = useState("");
  const [rate, setRate] = useState("");
  const [actionDate, setActionDate] = useState("");
  const [reason, setReason] = useState("");

  const letters = useLoad<LcRow[]>(
    () => apiGet<LcRow[]>(`/foreigntrade/letters-of-credit/?company=${companyId ?? 0}`),
    [companyId, refreshKey],
  );
  const treasuries = useLoad<TreasuryAccountOption[]>(
    () => apiGet<TreasuryAccountOption[]>(`/treasury/accounts/?company=${companyId ?? 0}`),
    [companyId],
  );

  const openAction = (lc: LcRow, kind: LcAction) => {
    setAction({ lc, kind });
    setError(null);
    setTreasury(lc.treasury_account ? String(lc.treasury_account) : "");
    setMarginAmount(kind === "open" ? (lc.margin_amount ?? "") : "");
    setAmountFc("");
    setRate("");
    setActionDate("");
    setReason("");
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!action) return;
    setBusy("action");
    setError(null);
    try {
      const base = `/foreigntrade/letters-of-credit/${action.lc.id}`;
      if (action.kind === "open") {
        await apiPost(`${base}/open/`, {
          treasury_account: treasury ? Number(treasury) : null,
          margin_amount: marginAmount || "0",
          open_date: actionDate || null,
        });
      } else if (action.kind === "settle") {
        await apiPost(`${base}/settle/`, {
          amount_fc: amountFc || "0",
          rate: rate || "0",
          settlement_date: actionDate || null,
          treasury_account: treasury ? Number(treasury) : null,
        });
      } else {
        await apiPost(`${base}/close/`, {
          close_date: actionDate || null,
          reason,
        });
      }
      setAction(null);
      setRefreshKey((key) => key + 1);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const columns: DataTableColumn<LcRow>[] = [
    {
      key: "number",
      header: "رقم الاعتماد",
      width: "9rem",
      className: "col-code",
      render: (row) => <span dir="ltr">{textCell(row.number)}</span>,
    },
    { key: "bank_name", header: "البنك", width: "15rem", text: true, render: (row) => textCell(row.bank_name) },
    { key: "amount", header: "مبلغ الاعتماد", width: "9rem", numeric: true, render: (row) => fmtMoney(row.amount) },
    {
      key: "margin_amount",
      header: "الهامش",
      width: "8rem",
      numeric: true,
      render: (row) => fmtMoney(row.margin_amount ?? "0"),
    },
    {
      key: "margin_balance",
      header: "المتبقي",
      width: "8rem",
      numeric: true,
      render: (row) => fmtMoney(row.margin_balance ?? "0"),
    },
    { key: "status", header: "الحالة", width: "7rem", className: "col-status", render: (row) => lcBadge(row.status) },
    {
      key: "actions",
      header: "إجراءات",
      width: "6rem",
      // إجراء واحد لكل صف حسب مرحلته: الاعتماد يُفتح ثم يُسدَّد ثم يُقفل،
      // فجمع الثلاثة في صف واحد كان يفيض خارج الجدول على الشاشات الضيقة.
      render: (row) => {
        if (!row.opened_at && row.status !== "CANCELLED") {
          return canPost ? (
            <Button variant="outline-primary" onClick={() => openAction(row, "open")}>
              فتح
            </Button>
          ) : null;
        }
        if (row.opened_at && !row.settled_at) {
          return canPost ? (
            <Button variant="outline-primary" onClick={() => openAction(row, "settle")}>
              سداد
            </Button>
          ) : null;
        }
        if (row.opened_at && !row.closed_at) {
          return canPost ? (
            <Button variant="outline-secondary" onClick={() => openAction(row, "close")}>
              إقفال
            </Button>
          ) : null;
        }
        return null;
      },
    },
  ];

  const actionTitle =
    action?.kind === "open" ? "فتح الاعتماد وتثبيت الهامش"
      : action?.kind === "settle" ? "سداد الاعتماد"
        : "إقفال الاعتماد";

  return (
    <div>
      <PageHeader
        title="هامش الاعتمادات المستندية"
        subtitle="فتح الاعتماد بالهامش، استهلاكه عند السداد، وإعادة المتبقي عند الإقفال"
      />
      <ErrorBox message={error} />
      {action && (
        <Card title={`${actionTitle} — ${action.lc.number}`}>
          <form className="form-grid" onSubmit={submit}>
            {action.kind === "open" && (
              <label className="field">
                <span>الهامش (بالجنيه) *</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={marginAmount}
                  onChange={(event) => setMarginAmount(event.target.value)}
                  required
                />
              </label>
            )}
            {action.kind === "settle" && (
              <>
                <label className="field">
                  <span>مبلغ السداد (بالعملة) *</span>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    value={amountFc}
                    onChange={(event) => setAmountFc(event.target.value)}
                    required
                  />
                </label>
                <label className="field">
                  <span>سعر الصرف *</span>
                  <input
                    type="number"
                    step="0.000001"
                    min="0"
                    value={rate}
                    onChange={(event) => setRate(event.target.value)}
                    required
                  />
                </label>
              </>
            )}
            {(action.kind === "open" || action.kind === "settle") && (
              <label className="field">
                <span>الخزينة / البنك *</span>
                <select value={treasury} onChange={(event) => setTreasury(event.target.value)} required>
                  <option value="">— اختر —</option>
                  {(treasuries.data ?? []).map((account) => (
                    <option key={account.id} value={String(account.id)}>
                      {account.name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label className="field">
              <span>{action.kind === "close" ? "تاريخ الإقفال" : "التاريخ"}</span>
              <DateInput value={actionDate} onChange={setActionDate} />
            </label>
            {action.kind === "close" && (
              <label className="field">
                <span>سبب الإقفال</span>
                <input value={reason} onChange={(event) => setReason(event.target.value)} />
              </label>
            )}
            <div className="form-actions">
              <Button type="submit" disabled={busy === "action"}>
                تنفيذ
              </Button>
              <Button type="button" variant="outline-secondary" onClick={() => setAction(null)}>
                إلغاء
              </Button>
            </div>
          </form>
        </Card>
      )}
      <Card title="الاعتمادات">
        {letters.loading ? (
          <Loading />
        ) : letters.error ? (
          <LoadError error={letters.error} onRetry={letters.retry} />
        ) : (
          <DataTable
            columns={columns}
            rows={letters.data ?? []}
            rowKey={(row) => row.id}
            emptyMessage="لا توجد اعتمادات مستندية بعد."
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>
    </div>
  );
}

// ------------------------------------------------------- سداد تكاليف 2120

export function ShipmentCostPaymentsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("foreigntrade:create");
  const [refreshKey, setRefreshKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [shipment, setShipment] = useState("");
  const [declaration, setDeclaration] = useState("");
  const [supplier, setSupplier] = useState("");
  const [costKind, setCostKind] = useState("FREIGHT");
  const [amount, setAmount] = useState("");
  const [treasury, setTreasury] = useState("");
  const [settlementDate, setSettlementDate] = useState("");
  const [notes, setNotes] = useState("");

  const settlements = useLoad<AccruedSettlementRow[]>(
    () => apiGet<AccruedSettlementRow[]>(`/foreigntrade/accrued-settlements/?company=${companyId ?? 0}`),
    [companyId, refreshKey],
  );
  const shipments = useLoad<ShipmentOption[]>(
    () => apiGet<ShipmentOption[]>(`/foreigntrade/shipments/?company=${companyId ?? 0}`),
    [companyId],
  );
  const declarations = useLoad<DeclarationOption[]>(
    () => apiGet<DeclarationOption[]>(`/foreigntrade/customs/?company=${companyId ?? 0}`),
    [companyId],
  );
  const suppliers = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/suppliers/?company=${companyId ?? 0}`),
    [companyId],
  );
  const treasuries = useLoad<TreasuryAccountOption[]>(
    () => apiGet<TreasuryAccountOption[]>(`/treasury/accounts/?company=${companyId ?? 0}`),
    [companyId],
  );

  const shipmentDeclarations = (declarations.data ?? []).filter(
    (row) => !shipment || String(row.shipment) === shipment,
  );

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await apiPost("/foreigntrade/accrued-settlements/", {
        treasury_account: treasury ? Number(treasury) : null,
        amount: amount || "0",
        settlement_date: settlementDate || null,
        shipment: shipment ? Number(shipment) : null,
        customs_declaration: declaration ? Number(declaration) : null,
        supplier: supplier ? Number(supplier) : null,
        cost_kind: costKind,
        notes,
      });
      setAmount("");
      setNotes("");
      setRefreshKey((key) => key + 1);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const columns: DataTableColumn<AccruedSettlementRow>[] = [
    {
      // تاريخ السداد نزل سطرًا ثانويًا تحت رقم المستند بدل عمود 8.5rem:
      // العمود السابع كان يخرج الجدول عن الحاوية عند 1024 (672px في 666px).
      key: "number",
      header: "رقم المستند",
      className: "col-code",
      emphasis: "name",
      render: (row) => <span dir="ltr">{textCell(row.number)}</span>,
      secondary: (row) => `سداد: ${row.settlement_date ? fmtDateDMY(row.settlement_date) : "—"}`,
    },
    {
      key: "shipment_number",
      header: "الشحنة",
      // «البيان الجمركي» خرج من الأعمدة الظاهرة (تجاوز ٢٨px على 1024)
      // وبقى سطرًا ثانويًا تحت رقم الشحنة.
      render: (row) => <span dir="ltr">{textCell(row.shipment_number)}</span>,
      secondary: (row) => `بيان جمركي: ${textCell(row.declaration_no)}`,
    },
    {
      key: "supplier_name",
      header: "شركة الشحن / المورّد",
      text: true,
      render: (row) => textCell(row.supplier_name),
    },
    { key: "amount", header: "المبلغ (ج.م)", numeric: true, render: (row) => fmtMoney(row.amount) },
    {
      key: "treasury_name",
      header: "الخزينة / البنك",
      text: true,
      render: (row) => textCell(row.treasury_name),
    },
  ];

  return (
    <div>
      <PageHeader
        title="سداد مستحقات التكاليف"
        subtitle="سداد بنود التكلفة والرسم الجمركي المستحق — حساب 2120 مصروفات مستحقة"
      />
      <ErrorBox message={error} />
      {canCreate && (
        <Card title="سداد جديد">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>الشحنة</span>
              <select
                value={shipment}
                onChange={(event) => {
                  setShipment(event.target.value);
                  setDeclaration("");
                }}
              >
                <option value="">— بدون —</option>
                {(shipments.data ?? []).map((row) => (
                  <option key={row.id} value={String(row.id)}>
                    {row.display_number}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>البيان الجمركي</span>
              <select value={declaration} onChange={(event) => setDeclaration(event.target.value)}>
                <option value="">— بدون —</option>
                {shipmentDeclarations.map((row) => (
                  <option key={row.id} value={String(row.id)}>
                    {row.declaration_no}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>شركة الشحن / المورّد</span>
              <SearchSelect
                bare
                ariaLabel="شركة الشحن / المورّد"
                value={supplier}
                onChange={setSupplier}
                emptyLabel="— بدون —"
                placeholder="اكتب الاسم أو الموبايل"
                options={(suppliers.data ?? []).map((row) => ({
                  value: String(row.id),
                  label: row.name,
                  extra: [row.phone, row.tax_number].filter(Boolean).join(" "),
                }))}
              />
            </label>
            <label className="field">
              <span>نوع التكلفة</span>
              <select value={costKind} onChange={(event) => setCostKind(event.target.value)}>
                {COST_KINDS.map((kind) => (
                  <option key={kind.value} value={kind.value}>
                    {kind.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>المبلغ (ج.م) *</span>
              <input
                type="number"
                step="0.01"
                min="0"
                value={amount}
                onChange={(event) => setAmount(event.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>الخزينة / البنك *</span>
              <select value={treasury} onChange={(event) => setTreasury(event.target.value)} required>
                <option value="">— اختر —</option>
                {(treasuries.data ?? []).map((row) => (
                  <option key={row.id} value={String(row.id)}>
                    {row.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>تاريخ السداد *</span>
              <DateInput value={settlementDate} onChange={setSettlementDate} />
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={notes} onChange={(event) => setNotes(event.target.value)} />
            </label>
            <div className="form-actions">
              <Button type="submit" disabled={saving}>
                تسجيل السداد
              </Button>
            </div>
          </form>
        </Card>
      )}
      <Card title="السدادات المسجّلة">
        {settlements.loading ? (
          <Loading />
        ) : settlements.error ? (
          <LoadError error={settlements.error} onRetry={settlements.retry} />
        ) : (
          <DataTable
            columns={columns}
            rows={settlements.data ?? []}
            rowKey={(row) => row.id}
            emptyMessage="لا توجد سدادات مسجّلة بعد."
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>
    </div>
  );
}
