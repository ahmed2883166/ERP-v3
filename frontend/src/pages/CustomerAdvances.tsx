import { useRef, useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { useCompanyModule } from "../hooks/useCompanyModule";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  apiPostNoBody,
  companyIdOf,
  fmtMoney,
  type CustomerAdvance,
  type CustomerAdvanceAllocation,
  type CustomerAdvanceRefund,
  type SalesInvoice,
  type TreasuryAccount,
} from "../api";
import { useAuth } from "../auth";
import { hasAnyPerm, usePermissions } from "../permissions";
import { FloatingMenu } from "../components/FloatingMenu";
import { JournalEntryCard, JournalInlineLink } from "../components/JournalEntryCard";
import { DocumentHistoryPanel } from "../components/DocumentHistory";
import { Card, DataTable, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, type BadgeTone, CreateLink } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { today, useLookups } from "./commercial";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { DOCUMENT_STATUS_AR, labelOf } from "../labels";
import {
  LedgerAccountField,
  UnusedSubAccountsNotice,
  useLedgerTree,
} from "../components/LedgerTreeAccount";
import { SearchSelect } from "../components/SearchSelect";
import { ExtraOptions } from "../components/ExtraOptions";

type AdvanceStatus = CustomerAdvance["status"];

/** فاتورة مرشحة للتخصيص: نطلب فقط الحقول التي تعرضها الشاشة. */
type InvoiceOption = SalesInvoice;

const STATUS_BADGE: Record<AdvanceStatus, { label: string; tone: BadgeTone }> = {
  OPEN: { label: "مفتوحة", tone: "blue" },
  PARTIALLY_RECOGNIZED: { label: "معترف بها جزئيًا", tone: "amber" },
  RECOGNIZED: { label: "معترف بها بالكامل", tone: "green" },
  PARTIALLY_ALLOCATED: { label: "مخصصة جزئيًا", tone: "amber" },
  ALLOCATED: { label: "مخصصة بالكامل", tone: "green" },
  PARTIALLY_REFUNDED: { label: "مردود جزئيًا", tone: "amber" },
  REFUNDED: { label: "مردودة بالكامل", tone: "grey" },
  REVERSED: { label: "معكوسة", tone: "red" },
};

export default function CustomerAdvancesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // دفعة مقدمة من عميل: تجزئة أو شراكات (بديل إضافي لشركة بلا تجارة).
  const canCreate = hasAnyPerm(hasPerm, ["retail:create", "partners:create"]);
  const canPost = hasAnyPerm(hasPerm, ["retail:post", "partners:post"]);
  const canReverse = hasAnyPerm(hasPerm, ["retail:reverse", "partners:reverse"]);
  // سجل التدقيق يحتاج صلاحية audit:view — بلا الصلاحية لا يُطلب ولا يُعرض.
  const canViewAudit = hasPerm("audit:view");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/retail/customer-advances/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);
  // عقود الخدمة اختيارية: شركة موديول الخدمات عندها متوقف لا تُطلب لها
  // عقود أصلًا — الطلب كان يرد 403 «وحدة الخدمات غير مفعّلة» فيظهر تحذير
  // على شاشة الدفعات المقدمة وهي من مستندات العملاء لا الخدمات.
  const servicesActive = useCompanyModule(companyId, "services");
  const serviceContracts = useLoad<{ id: number; title: string; customer: number | null }[]>(
    () => (servicesActive ? apiGet(`/services/contracts/?company=${companyId ?? 0}`) : Promise.resolve([])),
    [companyId, servicesActive],
  );
  const ledgerTree = useLedgerTree(companyId, "2140");

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [customer, setCustomer] = useState("");
  // عقد الخدمة الذي تخصه الدفعة (MH-008): تخصيص الدفعة التلقائي يبقى داخل
  // عقدها وحده، فدفعة عقد لا تُستهلك على فاتورة عقد آخر.
  const [contract, setContract] = useState("");
  const [branch, setBranch] = useDefaultBranch();
  const [treasuryAccount, setTreasuryAccount] = useState("");
  // حساب الدليل (الالتزام) — فارغ = الجذر 2140.
  const [ledgerAccount, setLedgerAccount] = useState("");
  const [advanceDate, setAdvanceDate] = useState(today());
  const [amount, setAmount] = useState("");
  // نسبة ضريبة المخرجات على المقبوض: تُستحق يوم القبض لا يوم الفاتورة،
  // فتُرسل مع الدفعة ويُقسَّم قيد القبض بين 2140 و2100 في الخادم.
  const [taxRate, setTaxRate] = useState("");
  const [notes, setNotes] = useState("");
  // مدة الخدمة (اختيارية، معًا أو فارغتين): تولّد جدول إطفاء شهري في الخادم.
  const [serviceStartDate, setServiceStartDate] = useState("");
  const [serviceMonths, setServiceMonths] = useState("");
  // مفتاح عدم تكرار لكل نية إرسال: يثبت عند إعادة المحاولة ويتجدد بعد النجاح.
  const idempotencyKey = useRef(crypto.randomUUID());

  // اعتراف بالإيراد لدفعة محددة (نموذج مضمّن أسفل الصف).
  const [recognizingId, setRecognizingId] = useState<number | null>(null);
  const [recAmount, setRecAmount] = useState("");
  const [recDate, setRecDate] = useState(today());
  const [recRevenueCode, setRecRevenueCode] = useState("4000");
  const [recNotes, setRecNotes] = useState("");

  // تخصيص يدوي (نموذج مضمّن أسفل الصف).
  const [allocatingId, setAllocatingId] = useState<number | null>(null);
  const [allocInvoices, setAllocInvoices] = useState<InvoiceOption[]>([]);
  const [allocInvoicesLoading, setAllocInvoicesLoading] = useState(false);
  const [allocInvoice, setAllocInvoice] = useState("");
  const [allocAmount, setAllocAmount] = useState("");
  const [allocDate, setAllocDate] = useState(today());
  const [allocNotes, setAllocNotes] = useState("");

  // رد للعميل (نموذج مضمّن أسفل الصف).
  const [refundingId, setRefundingId] = useState<number | null>(null);
  const [refundAmount, setRefundAmount] = useState("");
  const [refundDate, setRefundDate] = useState(today());
  const [refundTreasury, setRefundTreasury] = useState("");
  const [refundNotes, setRefundNotes] = useState("");

  // تفاصيل التخصيصات والردود لكل دفعة.
  const [detailsId, setDetailsId] = useState<number | null>(null);
  const [journalFor, setJournalFor] = useState<number | null>(null);
  // قائمة إجراءات الصف: صف واحد مفتوح في كل مرة (نمط شاشة المستخدمين).
  const [menuFor, setMenuFor] = useState<number | null>(null);
  // أزرار الإجراءات لكل صف — القائمة الطافية تُحسب من موضع زرها.
  const menuAnchors = useRef<Record<number, HTMLButtonElement | null>>({});

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    return `/retail/customer-advances/?${q.toString()}`;
  };
  const advances = useLoad<CustomerAdvance[]>(
    () => apiGet<CustomerAdvance[]>(listUrl()),
    [companyId, debouncedSearch, dateFrom, dateTo],
  );
  const refresh = async () => {
    advances.setData(await apiGet<CustomerAdvance[]>(listUrl()));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!customer) return setFormError("اختر العميل.");
    if (!branch) return setFormError("اختر الفرع.");
    if (!treasuryAccount) return setFormError("اختر حساب الخزينة / البنك.");
    if (!(Number(amount) > 0)) return setFormError("أدخل مبلغًا صحيحًا أكبر من صفر.");
    if (taxRate && (Number(taxRate) < 0 || Number(taxRate) > 100))
      return setFormError("نسبة الضريبة يجب أن تكون بين صفر و100.");
    if (Boolean(serviceStartDate) !== Boolean(serviceMonths))
      return setFormError("مدة الخدمة: أدخل تاريخ البداية وعدد الشهور معًا أو اتركهما فارغين.");
    if (serviceMonths && !(Number(serviceMonths) > 0))
      return setFormError("عدد شهور الخدمة يجب أن يكون أكبر من صفر.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<CustomerAdvance>("/retail/customer-advances/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        customer: customer ? Number(customer) : null,
        contract: servicesActive && contract ? Number(contract) : null,
        treasury_account: treasuryAccount ? Number(treasuryAccount) : null,
        ledger_account: ledgerAccount ? Number(ledgerAccount) : null,
        advance_date: advanceDate,
        amount: Number(amount),
        tax_rate: taxRate ? Number(taxRate) : 0,
        notes: notes || undefined,
        service_start_date: serviceStartDate || null,
        service_months: serviceMonths ? Number(serviceMonths) : null,
        idempotency_key: idempotencyKey.current,
      });
      idempotencyKey.current = crypto.randomUUID();
      setAmount("");
      setTaxRate("");
      setNotes("");
      setServiceStartDate("");
      setServiceMonths("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/retail/customer-advances");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الدفعة المقدمة");
    } finally {
      setSaving(false);
    }
  };

  const runAction = async (id: number, fn: () => Promise<unknown>) => {
    setActionError(null);
    setBusyId(id);
    try {
      await fn();
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setBusyId(null);
    }
  };

  const closeForms = () => {
    setRecognizingId(null);
    setAllocatingId(null);
    setRefundingId(null);
  };

  const openRecognize = (adv: CustomerAdvance) => {
    closeForms();
    setRecognizingId(adv.id);
    setRecAmount(String(Number(adv.remaining_amount)));
    setRecDate(today());
    setRecRevenueCode("4000");
    setRecNotes("");
  };

  const submitRecognize = async (adv: CustomerAdvance) => {
    if (!(Number(recAmount) > 0)) return setActionError("أدخل مبلغ اعتراف صحيحًا أكبر من صفر.");
    if (Number(recAmount) > Number(adv.remaining_amount)) {
      return setActionError("مبلغ الاعتراف أكبر من المتبقي من الدفعة المقدمة.");
    }
    await runAction(adv.id, async () => {
      await apiPost<CustomerAdvance>(`/retail/customer-advances/${adv.id}/recognize/`, {
        amount: Number(recAmount),
        recognition_date: recDate || undefined,
        revenue_account_code: recRevenueCode || "4000",
        notes: recNotes || undefined,
      });
      setRecognizingId(null);
    });
  };

  const openAllocate = async (adv: CustomerAdvance) => {
    closeForms();
    setActionError(null);
    setAllocatingId(adv.id);
    setAllocInvoices([]);
    setAllocInvoice("");
    setAllocAmount("");
    setAllocDate(today());
    setAllocNotes("");
    if (!companyId || !adv.customer) {
      setActionError("تعذّر تحديد عميل الدفعة لجلب فواتيره.");
      return;
    }
    setAllocInvoicesLoading(true);
    try {
      const q = new URLSearchParams({
        company: String(companyId),
        customer: String(adv.customer),
        status: "POSTED",
      });
      const invoices = await apiGet<InvoiceOption[]>(`/retail/invoices/?${q.toString()}`);
      setAllocInvoices(
        (invoices ?? []).filter(
          (inv) =>
            Number(inv.remaining_amount) > 0 &&
            (adv.branch == null || inv.branch == null || inv.branch === adv.branch),
        ),
      );
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر جلب فواتير العميل");
    } finally {
      setAllocInvoicesLoading(false);
    }
  };

  const selectedAllocInvoice = allocInvoices.find((inv) => String(inv.id) === allocInvoice);

  const allocMax = (adv: CustomerAdvance): number => {
    const advanceRemaining = Number(adv.remaining_amount);
    if (!selectedAllocInvoice) return advanceRemaining;
    return Math.min(advanceRemaining, Number(selectedAllocInvoice.remaining_amount));
  };

  const onAllocInvoiceChange = (adv: CustomerAdvance, value: string) => {
    setAllocInvoice(value);
    const inv = allocInvoices.find((item) => String(item.id) === value);
    if (inv) {
      setAllocAmount(String(Math.min(Number(adv.remaining_amount), Number(inv.remaining_amount))));
    } else {
      setAllocAmount("");
    }
  };

  const submitAllocate = async (adv: CustomerAdvance) => {
    if (!allocInvoice) return setActionError("اختر الفاتورة المراد التخصيص عليها.");
    if (!(Number(allocAmount) > 0)) return setActionError("أدخل مبلغ تخصيص صحيحًا أكبر من صفر.");
    if (Number(allocAmount) > Number(adv.remaining_amount)) {
      return setActionError("مبلغ التخصيص أكبر من المتبقي من الدفعة المقدمة.");
    }
    if (selectedAllocInvoice && Number(allocAmount) > Number(selectedAllocInvoice.remaining_amount)) {
      return setActionError("مبلغ التخصيص أكبر من المتبقي من الفاتورة المختارة.");
    }
    if (allocDate && allocDate < adv.advance_date) {
      return setActionError("تاريخ التخصيص لا يسبق تاريخ الدفعة المقدمة.");
    }
    await runAction(adv.id, async () => {
      await apiPost<CustomerAdvance>(`/retail/customer-advances/${adv.id}/allocate/`, {
        invoice: Number(allocInvoice),
        amount: Number(allocAmount),
        allocation_date: allocDate || undefined,
        notes: allocNotes || undefined,
      });
      setAllocatingId(null);
    });
  };

  const openRefund = (adv: CustomerAdvance) => {
    closeForms();
    setActionError(null);
    setRefundingId(adv.id);
    setRefundAmount(String(Number(adv.remaining_amount)));
    setRefundDate(today());
    setRefundTreasury(adv.treasury_account ? String(adv.treasury_account) : "");
    setRefundNotes("");
  };

  const refundTreasuryOptions = (adv: CustomerAdvance): TreasuryAccount[] => {
    const options = lookups.treasury.data ?? [];
    if (adv.branch == null) return options;
    return [...options].sort((a, b) => {
      const aSame = a.branch === adv.branch ? 0 : 1;
      const bSame = b.branch === adv.branch ? 0 : 1;
      return aSame - bSame;
    });
  };

  const submitRefund = async (adv: CustomerAdvance) => {
    if (!(Number(refundAmount) > 0)) return setActionError("أدخل مبلغ رد صحيحًا أكبر من صفر.");
    if (Number(refundAmount) > Number(adv.remaining_amount)) {
      return setActionError("مبلغ الرد أكبر من الرصيد غير المستهلك من الدفعة المقدمة.");
    }
    if (refundDate && refundDate < adv.advance_date) {
      return setActionError("تاريخ الرد لا يسبق تاريخ الدفعة المقدمة.");
    }
    await runAction(adv.id, async () => {
      await apiPost<CustomerAdvance>(`/retail/customer-advances/${adv.id}/refund/`, {
        amount: Number(refundAmount),
        refund_date: refundDate || undefined,
        treasury_account: refundTreasury ? Number(refundTreasury) : undefined,
        notes: refundNotes || undefined,
      });
      setRefundingId(null);
    });
  };

  const reverseAdvance = async (adv: CustomerAdvance) => {
    if (!window.confirm(`عكس الدفعة المقدمة ${adv.number ?? adv.id}؟ سيُردّ المبلغ من الخزينة ويُلغى الالتزام.`)) return;
    await runAction(adv.id, () =>
      apiPostNoBody<CustomerAdvance>(`/retail/customer-advances/${adv.id}/reverse/`),
    );
  };

  const toggleAutoAllocationLock = async (adv: CustomerAdvance) => {
    const next = !adv.lock_auto_allocation;
    const message = next
      ? `قفل الدفعة ${adv.number ?? adv.id} من التخصيص التلقائي؟ لن تستهلكها الفواتير الآجلة القادمة حتى يُفتح القفل، ويظل متبقيها ${fmtMoney(Number(adv.remaining_amount))} كما هو.`
      : `فتح الدفعة ${adv.number ?? adv.id} للتخصيص التلقائي؟ ستعود مؤهلة لاستهلاك الفواتير الآجلة القادمة.`;
    if (!window.confirm(message)) return;
    await runAction(adv.id, () =>
      apiPost<CustomerAdvance>(`/retail/customer-advances/${adv.id}/auto-allocation-lock/`, {
        locked: next,
      }),
    );
  };

  const reverseRecognition = async (adv: CustomerAdvance, recognitionId: number) => {
    if (!window.confirm("عكس هذا الاعتراف بالإيراد؟ سيعود المبلغ إلى التزام الإيراد المقدم.")) return;
    await runAction(adv.id, () =>
      apiPostNoBody<CustomerAdvance>(
        `/retail/customer-advances/${adv.id}/recognitions/${recognitionId}/reverse/`,
      ),
    );
  };

  const reverseAllocation = async (adv: CustomerAdvance, allocation: CustomerAdvanceAllocation) => {
    if (
      !window.confirm(
        `عكس تخصيص ${fmtMoney(allocation.amount)} على الفاتورة ${allocation.invoice_number ?? allocation.invoice}؟ سيعود المبلغ إلى متبقي الدفعة ومتبقي الفاتورة.`,
      )
    ) {
      return;
    }
    await runAction(adv.id, () =>
      apiPostNoBody<CustomerAdvance>(
        `/retail/customer-advances/${adv.id}/allocations/${allocation.id}/reverse/`,
      ),
    );
  };

  const reverseRefund = async (adv: CustomerAdvance, refund: CustomerAdvanceRefund) => {
    if (
      !window.confirm(
        `عكس رد ${fmtMoney(refund.amount)} للعميل؟ سيعود المبلغ إلى متبقي الدفعة المقدمة.`,
      )
    ) {
      return;
    }
    await runAction(adv.id, () =>
      apiPostNoBody<CustomerAdvance>(
        `/retail/customer-advances/${adv.id}/refunds/${refund.id}/reverse/`,
      ),
    );
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "دفعة مقدمة جديدة" : "الدفعات المقدمة من العملاء"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "مبالغ مقبوضة قبل الفاتورة — التزام إيراد مقدم (2140) يُعترف به إيرادًا عند الاستحقاق"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/customer-advances">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات الدفعة">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <SearchSelect
                label="العميل"
                required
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
              {servicesActive && (
                <label className="field">
                  <span>عقد الخدمة</span>
                  <select value={contract} onChange={(e) => setContract(e.target.value)}>
                    <option value="">— بلا عقد (دفعة عامة) —</option>
                    {(serviceContracts.data ?? [])
                      .filter((c) => !customer || String(c.customer) === customer)
                      .map((c) => (
                        <option key={c.id} value={String(c.id)}>{c.title}</option>
                      ))}
                  </select>
                  <small className="muted">
                    اختر العقد إن كانت الدفعة مقدمة عقد معيّن — تخصيصها التلقائي يبقى داخل هذا العقد.
                  </small>
                </label>
              )}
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
                <span>حساب الخزينة / البنك *</span>
                <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)} required>
                  <option value="">— اختر الحساب —</option>
                  {(lookups.treasury.data ?? []).map((t) => (
                    <option key={t.id} value={String(t.id)}>
                      {t.name} ({t.kind})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={advanceDate} onChange={(v) => setAdvanceDate(v)} required />
              </label>
              <label className="field">
                <span>المبلغ *</span>
                <input type="number" step="0.01" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} required />
              </label>
              <label className="field">
                <span>نسبة ضريبة المخرجات %</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="100"
                  value={taxRate}
                  onChange={(e) => setTaxRate(e.target.value)}
                  placeholder="0"
                />
                <small className="muted">
                  المبلغ شامل الضريبة: تُستحق الضريبة يوم القبض وتُعلن في إقرار شهره. اتركه صفرًا لدفعة بلا ضريبة.
                </small>
              </label>
              <LedgerAccountField
                label="حساب الدليل (الالتزام)"
                value={ledgerAccount}
                onChange={setLedgerAccount}
                accounts={ledgerTree.data ?? []}
                hint="فارغ = الجذر 2140."
              />
                              {/* خيارات إضافية (قرار ٢ يناير): مدة الخدمة والملاحظات ثانوية —
                    الفرع والخزينة والتاريخ والمبلغ والضريبة ظاهرين دايمًا. */}
                <ExtraOptions label="خيارات إضافية (مدة الخدمة · ملاحظات)">
<label className="field">
                <span>بداية مدة الخدمة (اختياري)</span>
                <DateInput value={serviceStartDate} onChange={(v) => setServiceStartDate(v)} />
                <small className="muted">مع عدد الشهور يولّد جدول إطفاء شهريًا.</small>
              </label>
              <label className="field">
                <span>عدد شهور الخدمة</span>
                <input type="number" step="1" min="1" value={serviceMonths} onChange={(e) => setServiceMonths(e.target.value)} />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
                </ExtraOptions>
            </div>
            <p className="muted small">
              تُسجَّل النقدية مقابل التزام إيراد مقدم، دون المساس بذمم العميل أو الإيراد حتى الاعتراف.
            </p>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ الدفعة المقدمة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/retail/customer-advances">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="قائمة الدفعات المقدمة">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/retail/customer-advances/new">+ دفعة مقدمة جديدة</CreateLink>
        </div>
        <UnusedSubAccountsNotice
          accounts={ledgerTree.data ?? []}
          usedIds={(advances.data ?? []).map((a) => a.ledger_account)}
        />
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الدفعة أو اسم العميل…"
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(advances.data ?? []).length}
          onClear={() => {
            setSearch("");
            setDateFrom("");
            setDateTo("");
          }}
        />
        <ErrorBox message={actionError} />
        {advances.loading ? (
          <Loading />
        ) : advances.error ? (
          <ErrorBox message={advances.error} />
        ) : (advances.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد دفعات مقدمة بعد." />
        ) : (
          <DataTable<CustomerAdvance>
            tableClassName="table--mobile-cards"
            searchable={false}
            rowKey={(adv) => adv.id}
            rows={advances.data ?? []}
            columns={[
              {
                key: "number",
                header: "الدفعة",
                width: "9rem",
                emphasis: "name",
                render: (adv) => adv.number ?? adv.id,
                // أصل الالتزام ظاهر تحت رقم الدفعة: مقدمة وُلدت من زائد مرتجع
                // بيع تُقرأ بمصدرها، فلا تبقى دفعة بلا سند معروف.
                secondary: (adv) =>
                  [fmtDateDMY(adv.advance_date), adv.source_sales_return_number ? `زائد مرتجع ${adv.source_sales_return_number}` : null]
                    .filter(Boolean)
                    .join(" · "),
              },
              {
                key: "customer",
                header: "العميل",
                text: true,
                render: (adv) => adv.customer_name ?? "—",
              },
              {
                key: "amount",
                header: "المبلغ",
                numeric: true,
                align: "end",
                render: (adv) => fmtMoney(adv.amount),
              },
              {
                key: "remaining",
                header: "المتبقي",
                numeric: true,
                align: "end",
                render: (adv) => fmtMoney(adv.remaining_amount),
              },
              {
                // المتبقي الصافي: الاعتراف بالإيراد يستهلك الصافي وحده،
                // فبعد إطفاء الجدول كاملًا يبقى في الإجمالي جزء الضريبة
                // ظاهرًا كأنه متبقٍّ. هذا العمود هو رقم العرض الصحيح.
                key: "net_unconsumed",
                header: "المتبقي الصافي",
                numeric: true,
                align: "end",
                render: (adv) =>
                  adv.net_unconsumed_amount == null ? "—" : fmtMoney(adv.net_unconsumed_amount),
              },
              {
                key: "status",
                header: "الحالة",
                width: "9.5rem",
                render: (adv) => {
                  // حالة غير معروفة في خريطة الشاشة: تُعرض من خريطة التسميات
                  // العربية الموحّدة قبل القيمة الإنجليزية الخام.
                  const badge =
                    STATUS_BADGE[adv.status] ??
                    { label: labelOf(DOCUMENT_STATUS_AR, adv.status), tone: "grey" as BadgeTone };
                  return (
                    <>
                      <StatusBadge tone={badge.tone}>{badge.label}</StatusBadge>
                      {adv.lock_auto_allocation && (
                        <div>
                          <StatusBadge tone="amber">تحت تحكم محاسبي</StatusBadge>
                        </div>
                      )}
                    </>
                  );
                },
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (adv) => {
                  const busy = busyId === adv.id;
                  const canConsume =
                    canPost && adv.status !== "REVERSED" && Number(adv.remaining_amount) > 0;
                  return (
                    <div className="row-menu-wrap">
                      <Button
                        plain
                        className="icon-btn"
                        type="button"
                        aria-label="إجراءات"
                        aria-haspopup="menu"
                        aria-expanded={menuFor === adv.id}
                        disabled={busy}
                        ref={(element: HTMLButtonElement | null) => {
                          menuAnchors.current[adv.id] = element;
                        }}
                        onClick={() => setMenuFor(menuFor === adv.id ? null : adv.id)}
                      >
                        ⋯
                      </Button>
                      {menuFor === adv.id && (
                        <FloatingMenu
                          anchor={menuAnchors.current[adv.id]}
                          onClose={() => setMenuFor(null)}
                        >
                          {canConsume && (
                            <Button plain className="menu-item" type="button" onClick={() => { setMenuFor(null); void openAllocate(adv); }}>
                              تخصيص يدوي
                            </Button>
                          )}
                          {canConsume && (
                            <Button plain className="menu-item" type="button" onClick={() => { setMenuFor(null); openRefund(adv); }}>
                              رد للعميل
                            </Button>
                          )}
                          {canConsume && (
                            <Button plain className="menu-item" type="button" onClick={() => { setMenuFor(null); openRecognize(adv); }}>
                              اعتراف بالإيراد
                            </Button>
                          )}
                          {canPost && adv.status !== "REVERSED" && (
                            <Button plain className="menu-item" type="button" disabled={busy} onClick={() => { setMenuFor(null); void toggleAutoAllocationLock(adv); }}>
                              {adv.lock_auto_allocation
                                ? "فتح التخصيص التلقائي للدفعة"
                                : "اقفل الدفعة من التخصيص التلقائي"}
                            </Button>
                          )}
                          <Button plain className="menu-item" type="button" onClick={() => { setMenuFor(null); setDetailsId(detailsId === adv.id ? null : adv.id); }}>
                            {detailsId === adv.id ? "إخفاء التفاصيل" : "التفاصيل"}
                          </Button>
                          {canPost && adv.status !== "REVERSED" && (
                            <Button plain className="menu-item danger" type="button" disabled={busy} onClick={() => { setMenuFor(null); void reverseAdvance(adv); }}>
                              عكس الدفعة
                            </Button>
                          )}
                        </FloatingMenu>
                      )}
                    </div>
                  );
                },
              },
            ]}
            // الأعمدة الزايدة (حساب الدليل والمعترف به والمخصص والمردود) نزلت
            // لصف التفاصيل بدل تمرير أفقي: صف واحد بعرض الجدول، والاعترافات
            // والنماذج المضمّنة والتخصيصات بتظهر في نفس الصف.
            renderDetailRow={(adv) => {
              // صف التفاصيل عند الطلب فقط (زي Invoices وStockCounts): زر
              // «التفاصيل» في منيو الصف، أو تلقائيًا لما نموذج مضمّن يتفتح.
              const open =
                detailsId === adv.id ||
                recognizingId === adv.id ||
                allocatingId === adv.id ||
                refundingId === adv.id;
              if (!open) return null;
              const remaining = Number(adv.remaining_amount);
              const busy = busyId === adv.id;
              return (
                <>
                  <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
                    <span>
                      حساب الدليل:{" "}
                      <strong>
                        {adv.ledger_account_code
                          ? adv.ledger_account_name
                            ? `${adv.ledger_account_code} — ${adv.ledger_account_name}`
                            : adv.ledger_account_code
                          : "—"}
                      </strong>
                    </span>
                    <span>
                      المعترف به: <strong>{fmtMoney(adv.recognized_amount)}</strong>
                    </span>
                    <span>
                      المخصص: <strong>{fmtMoney(adv.allocated_amount ?? 0)}</strong>
                    </span>
                    <span>
                      المردود: <strong>{fmtMoney(adv.refunded_amount ?? 0)}</strong>
                    </span>
                  </div>
                  {(adv.recognitions ?? []).length > 0 && (
                    <div className="small">
                      <span className="muted">الاعترافات: </span>
                  {(adv.recognitions ?? []).map((rec) => (
                    <span key={rec.id} className="small">
                      {fmtDateDMY(rec.recognition_date)}: {fmtMoney(rec.amount)} (حساب {rec.revenue_account_code})
                      {rec.reversed ? " — معكوس" : ""}
                      {canPost && !rec.reversed && adv.status !== "REVERSED" && (
                        <>
                          {" "}
                          <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={() => reverseRecognition(adv, rec.id)}>
                            عكس الاعتراف
                          </Button>
                        </>
                      )}
                      {"؛ "}
                    </span>
                  ))}
                    </div>
                  )}
                  {recognizingId === adv.id && (
                    <>
                    <div className="form-grid">
                      <label className="field">
                        <span>مبلغ الاعتراف *</span>
                        <input type="number" step="0.01" min="0" max={remaining}
                          value={recAmount} onChange={(e) => setRecAmount(e.target.value)} />
                      </label>
                      <label className="field">
                        <span>تاريخ الاعتراف</span>
                        <DateInput value={recDate} onChange={(v) => setRecDate(v)} />
                      </label>
                      <label className="field">
                        <span>حساب الإيراد</span>
                        <input value={recRevenueCode} onChange={(e) => setRecRevenueCode(e.target.value)} />
                      </label>
                      <label className="field">
                        <span>ملاحظات الاعتراف</span>
                        <input value={recNotes} onChange={(e) => setRecNotes(e.target.value)} />
                      </label>
                    </div>
                    <div className="form-actions">
                      <Button variant="primary" type="button" disabled={busy} onClick={() => submitRecognize(adv)}>
                        {busy ? "جارٍ الاعتراف…" : "تأكيد الاعتراف"}
                      </Button>
                      <Button variant="outline-secondary" type="button" disabled={busy} onClick={() => setRecognizingId(null)}>
                        إلغاء
                      </Button>
                    </div>
                    </>
                  )}
                  {allocatingId === adv.id && (
                    <>
                    <div className="form-grid">
                      <label className="field">
                        <span>الفاتورة *</span>
                        <select
                          value={allocInvoice}
                          onChange={(e) => onAllocInvoiceChange(adv, e.target.value)}
                          disabled={allocInvoicesLoading}
                        >
                          <option value="">
                            {allocInvoicesLoading
                              ? "جارٍ جلب فواتير العميل…"
                              : allocInvoices.length === 0
                                ? "لا توجد فواتير مرحّلة بمتبقٍ لهذا العميل"
                                : "— اختر الفاتورة —"}
                          </option>
                          {allocInvoices.map((inv) => (
                            <option key={inv.id} value={String(inv.id)}>
                              {inv.number ?? inv.id}
                              {inv.invoice_date ? ` — ${fmtDateDMY(inv.invoice_date)}` : ""}
                              {` — المتبقي ${fmtMoney(inv.remaining_amount ?? 0)}`}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="field">
                        <span>مبلغ التخصيص *</span>
                        <input type="number" step="0.01" min="0" max={allocMax(adv)}
                          value={allocAmount} onChange={(e) => setAllocAmount(e.target.value)} />
                      </label>
                      <label className="field">
                        <span>تاريخ التخصيص</span>
                        <DateInput value={allocDate} onChange={(v) => setAllocDate(v)} />
                      </label>
                      <label className="field">
                        <span>ملاحظات التخصيص</span>
                        <input value={allocNotes} onChange={(e) => setAllocNotes(e.target.value)} />
                      </label>
                    </div>
                    <p className="muted small">
                      الحد الأقصى للتخصيص هو الأقل من متبقي الدفعة ({fmtMoney(remaining)})
                      {selectedAllocInvoice
                        ? ` ومتبقي الفاتورة المختارة (${fmtMoney(selectedAllocInvoice.remaining_amount)})`
                        : ""}
                      .
                    </p>
                    <div className="form-actions">
                      <Button variant="primary" type="button" disabled={busy || allocInvoicesLoading} onClick={() => submitAllocate(adv)}>
                        {busy ? "جارٍ التخصيص…" : "تأكيد التخصيص"}
                      </Button>
                      <Button variant="outline-secondary" type="button" disabled={busy} onClick={() => setAllocatingId(null)}>
                        إلغاء
                      </Button>
                    </div>
                    </>
                  )}
                  {refundingId === adv.id && (
                    <>
                    <div className="form-grid">
                      <label className="field">
                        <span>مبلغ الرد *</span>
                        <input type="number" step="0.01" min="0" max={remaining}
                          value={refundAmount} onChange={(e) => setRefundAmount(e.target.value)} />
                      </label>
                      <label className="field">
                        <span>تاريخ الرد</span>
                        <DateInput value={refundDate} onChange={(v) => setRefundDate(v)} />
                      </label>
                      <label className="field">
                        <span>حساب الخزينة / البنك</span>
                        <select value={refundTreasury} onChange={(e) => setRefundTreasury(e.target.value)}>
                          <option value="">خزينة الدفعة (الافتراضي)</option>
                          {refundTreasuryOptions(adv).map((t) => (
                            <option key={t.id} value={String(t.id)}>
                              {t.name} ({t.kind})
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="field">
                        <span>ملاحظات الرد</span>
                        <input value={refundNotes} onChange={(e) => setRefundNotes(e.target.value)} />
                      </label>
                    </div>
                    <p className="muted small">
                      الحد الأقصى للرد هو الرصيد غير المستهلك ({fmtMoney(remaining)})، والخزينة لازم تكون من نفس فرع الدفعة.
                    </p>
                    <div className="form-actions">
                      <Button variant="primary" type="button" disabled={busy} onClick={() => submitRefund(adv)}>
                        {busy ? "جارٍ الرد…" : "تأكيد الرد"}
                      </Button>
                      <Button variant="outline-secondary" type="button" disabled={busy} onClick={() => setRefundingId(null)}>
                        إلغاء
                      </Button>
                    </div>
                    </>
                  )}
                  {detailsId === adv.id && (
                    <>
                    <p className="small"><strong>التخصيصات على الفواتير</strong></p>
                    {(adv.allocations ?? []).length === 0 ? (
                      <p className="muted small">لا توجد تخصيصات على فواتير لهذه الدفعة.</p>
                    ) : (
                      <DataTable<CustomerAdvanceAllocation>
                        rows={adv.allocations ?? []}
                        searchable={false}
                        rowKey={(allocation) => allocation.id}
                        columns={[
                          {
                            key: "allocation_date",
                            header: "التاريخ",
                            date: true,
                            render: (allocation) => fmtDateDMY(allocation.allocation_date),
                          },
                          {
                            key: "invoice",
                            header: "رقم الفاتورة",
                            width: "8.5rem",
                            emphasis: "name",
                            render: (allocation) =>
                              allocation.invoice_number ?? allocation.invoice,
                          },
                          {
                            key: "amount",
                            header: "المبلغ",
                            numeric: true,
                            render: (allocation) => fmtMoney(allocation.amount),
                          },
                          {
                            key: "origin",
                            header: "المصدر",
                            render: (allocation) => (
                              <StatusBadge tone={allocation.origin === "MANUAL" ? "amber" : "blue"}>
                                {allocation.origin === "MANUAL" ? "يدوي" : "تلقائي"}
                              </StatusBadge>
                            ),
                          },
                          {
                            key: "created_by",
                            header: "خصّصه",
                            render: (allocation) => allocation.created_by_name || "—",
                          },
                          {
                            key: "notes",
                            header: "ملاحظات",
                            text: true,
                            render: (allocation) => allocation.notes || "—",
                          },
                          {
                            key: "status",
                            header: "الحالة",
                            render: (allocation) => (
                              <>
                                <StatusBadge tone={allocation.reversed ? "red" : "green"}>
                                  {allocation.reversed ? "معكوس" : "قائم"}
                                </StatusBadge>
                                {allocation.journal_entry ? (
                                  <div>
                                    <JournalInlineLink
                                      number={allocation.journal_number}
                                      onClick={() => setJournalFor(Number(allocation.journal_entry))}
                                    />
                                  </div>
                                ) : null}
                              </>
                            ),
                          },
                          {
                            key: "actions",
                            header: "إجراءات",
                            render: (allocation) => (
                              <>
                                {canReverse && !allocation.reversed && adv.status !== "REVERSED" && (
                                  <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={() => reverseAllocation(adv, allocation)}>
                                    عكس
                                  </Button>
                                )}
                              </>
                            ),
                          },
                        ]}
                      />
                    )}
                    <p className="small"><strong>الردود للعميل</strong></p>
                    {(adv.refunds ?? []).length === 0 ? (
                      <p className="muted small">لا توجد ردود للعميل من هذه الدفعة.</p>
                    ) : (
                      <DataTable<CustomerAdvanceRefund>
                        rows={adv.refunds ?? []}
                        searchable={false}
                        rowKey={(refund) => refund.id}
                        columns={[
                          {
                            key: "amount",
                            header: "المبلغ",
                            numeric: true,
                            render: (refund) => fmtMoney(refund.amount),
                          },
                          {
                            key: "refund_date",
                            header: "التاريخ",
                            date: true,
                            render: (refund) => fmtDateDMY(refund.refund_date),
                          },
                          {
                            key: "treasury",
                            header: "الخزينة",
                            emphasis: "name",
                            render: (refund) => refund.treasury_account_name ?? "—",
                          },
                          {
                            key: "notes",
                            header: "ملاحظات",
                            text: true,
                            render: (refund) => refund.notes || "—",
                          },
                          {
                            key: "status",
                            header: "الحالة",
                            render: (refund) => (
                              <StatusBadge tone={refund.reversed ? "red" : "green"}>
                                {refund.reversed ? "معكوس" : "قائم"}
                              </StatusBadge>
                            ),
                          },
                          {
                            key: "actions",
                            header: "إجراءات",
                            render: (refund) => (
                              <>
                                {canReverse && !refund.reversed && adv.status !== "REVERSED" && (
                                  <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={() => reverseRefund(adv, refund)}>
                                    عكس
                                  </Button>
                                )}
                              </>
                            ),
                          },
                        ]}
                      />
                    )}
                    {canViewAudit && (
                      <DocumentHistoryPanel
                        endpoint={`/audit/logs/?resource_type=customer_advance&object_id=${adv.id}`}
                        title="سجل التدقيق"
                      />
                    )}
                    </>
                  )}
                </>
              );
            }}
          />
        )}
      </Card>
        </>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد تخصيص الدفعة المقدمة" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}
