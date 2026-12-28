import { useEffect, useState } from "react";
import { Link, useMatch, useNavigate, useSearchParams } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  clearChequeWithEarlyConfirm,
  companyIdOf,
  fmtMoney,
  type Cheque,
  type ChequeAllocation,
  type Company,
  type DueCheques,
  type Partner,
  type PurchaseInvoice,
  type SalesInvoice,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { searchParam } from "../../deepLink";
import { usePermissions } from "../../permissions";
import { DataTable, Card, ChequeStatusBadge, ErrorBox, Loading, PageHeader, useLoad, CreateLink, LoadError, PaymentStatusBadge } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { todayISO, fmtDateDMY } from "../../dates";
import { PrintDocumentButton } from "../../components/PrintDocumentButton";
import { AttachmentsCard } from "../../components/Attachments";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { chequesSubtitle } from "./chequesSubtitle";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { EmptyState } from "../../components/EmptyState";

const CLOSED_STATUSES = new Set(["CLEARED", "BOUNCED", "CANCELLED"]);

// تسمية مختصرة لنوع قيد الشيك — تظهر بجوار أرقام القيود في تفاصيل الشيك.
function journalSourceLabel(sourceType?: string | null): string {
  const labels: Record<string, string> = {
    cheque_post_dated: "إصدار",
    cheque_post_dated_clearance: "تحصيل",
    cheque_post_dated_reversal: "عكس",
    cheque_under_collection_deposit: "إيداع للتحصيل",
    cheque_under_collection_clearance: "تحصيل",
    cheque_medical: "شيك طبي",
    cheque_bounce_fee: "مصاريف ارتجاع",
  };
  return labels[sourceType ?? ""] ?? "";
}

/** عدد الأيام من تاريخ إلى آخر (موجب = ماضٍ، سالب = مستقبل). */
function daysBetween(from: string | null | undefined, to: string): number | null {
  if (!from) return null;
  const a = Date.parse(`${String(from).slice(0, 10)}T00:00:00`);
  const b = Date.parse(`${to.slice(0, 10)}T00:00:00`);
  if (Number.isNaN(a) || Number.isNaN(b)) return null;
  return Math.round((b - a) / 86400000);
}

/**
 * أعمار الشيك في عمود التواريخ: عمره من الإصدار، وتأخره عن الاستحقاق.
 * كان العمود يعرض تواريخ فقط، والورقة المتأخرة ٤٠ يومًا تبدو كالمتأخرة يومًا.
 */
function ChequeAging({
  issueDate,
  dueDate,
  status,
  today,
}: {
  issueDate: string;
  dueDate: string;
  status: string;
  today: string;
}) {
  const age = daysBetween(issueDate, today);
  const overdue = daysBetween(dueDate, today);
  const closed = CLOSED_STATUSES.has(status);
  return (
    <>
      {age != null && age >= 0 && (
        <div className="text-muted" style={{ fontSize: "0.75rem" }}>
          عمر {age} يوم
        </div>
      )}
      {!closed && overdue != null && overdue > 0 && (
        <div style={{ fontSize: "0.75rem", color: "var(--danger)" }}>
          متأخر {overdue} يوم
        </div>
      )}
    </>
  );
}

/**
 * الشيكات الآجلة:
 * - سجل شيكات واردة (من عملاء) وصادرة (لموردين)؛ التسجيل بلا أي قيد.
 * - التحصيل/الصرف إجراء صريح عند الاستحقاق (وارد: إيصال تحصيل
 *   مدين البنك / دائن 1100؛ صادر: دفعة مورّد مدين 2000 / دائن البنك).
 * - الارتداد بعد التحصيل يعكس القيد ويعيد المستحق؛ وقبل التحصيل
 *   يعلَّم مرتدًا بلا قيد. لا تحصيل تلقائي أبدًا.
 */
export default function ChequesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("cheques:create");
  // الإيداع للتحصيل انتقال حالة بلا قيد، والخادم يطلبه بصلاحية التعديل
  // (cheques:edit) لا الإنشاء — الزر يتبع الخادم حتى لا يُقفَل على من يملكها.
  const canEdit = hasPerm("cheques:edit");
  const canClear = hasPerm("cheques:post");
  const canBounce = hasPerm("cheques:reverse");
  const companyId = companyIdOf(user);
  // مفتاح «الشيكات المؤجلة» في الشركة: العنوان تحته كان ثابتًا «بلا قيد»
  // حتى مع تفعيل المؤجل، فيُضلّل المحاسب عن توقيت الأثر.
  const companyState = useLoad(
    async () => (companyId ? apiGet<Company>(`/core/companies/${companyId}/`) : null),
    [companyId],
  );
  const postDatedEnabled = companyState.data?.post_dated_cheques_enabled === true;
  const today = todayISO();
  const [kindFilter, setKindFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  // بطاقات لوحة التحكم تفتح الشاشة مفلترة: ?due=overdue أو ?due=soon.
  const [dueFilter, setDueFilter] = useState(
    () => new URLSearchParams(window.location.search).get("due") || "",
  );
  // فلتر جاهز من رابط البحث العام (Ctrl+K).
  const [search, setSearch] = useState(() => searchParam());
  const debouncedSearch = useDebouncedValue(search);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  // رسالة «مفيش قيد» تفتح إعدادات الشركة مباشرة — أحمد مش عارف منين يفعّل المفتاح.
  const [msgNeedsSettings, setMsgNeedsSettings] = useState(false);
  // شاشتان: سجل الشيكات ومسار تسجيل شيك.
  const isNew = Boolean(useMatch("/cheques/new"));
  const navigate = useNavigate();
  // فتح شيك من فاتورة البيع (بند ١٦): ?customer=&invoice= يعبّي الطرف وخطة
  // التوزيع على الفاتورة بالمتبقي — نفس الشاشة والقواعد.
  const [searchParams] = useSearchParams();
  const prefillCustomer = isNew ? Number(searchParams.get("customer") ?? 0) : 0;
  const prefillInvoice = isNew ? Number(searchParams.get("invoice") ?? 0) : 0;
  const [busy, setBusy] = useState(false);
  // شيك مفتوح لقائمة مرفقاته (cheques.cheque كان مسموحًا في الخادم بلا شاشة).
  const [attachFor, setAttachFor] = useState<Cheque | null>(null);
  // كارت القيد: رقم القيد اللي المستخدم فتحه من عمود «القيد».
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [kind, setKind] = useState<"RECEIVED" | "ISSUED">("RECEIVED");
  const [number, setNumber] = useState("");
  const [bankName, setBankName] = useState("");
  const [amount, setAmount] = useState("");
  const [issueDate, setIssueDate] = useState(today);
  const [dueDate, setDueDate] = useState(today);
  const [partnerId, setPartnerId] = useState<number | "">(prefillCustomer || "");
  const [accountId, setAccountId] = useState<number | "">("");
  // خطة التوزيع: فاتورة ← مبلغ. الباقي غير الموزَّع يمشي على الحساب
  // (دفعة مقدمة) عند التحصيل — مش خطأ؛ المرفوض مجموع أكبر من الشيك.
  const [plan, setPlan] = useState<Record<number, number>>({});
  // «الشيك على حساب العميل»: الشيك بلا خطة فواتير لازم يقول صراحةً أين
  // يقع مبلغه، وإلا رفضه الخادم (cheques/services.py) بـ400.
  // يُقفل تلقائيًا بمجرد إضافة سطر خطة — التوزيع هو الذي يحدد المصير.
  const [allocateToBalance, setAllocateToBalance] = useState(true);
  const [invoiceQuery, setInvoiceQuery] = useState("");
  const [notes, setNotes] = useState("");
  // إيداع الشيك في البنك للتحصيل: تاريخ الإيداع يُدخَل هنا. كان الزر يرسل
  // الطلب بلا تاريخ فيأخذ الخادم تاريخ اليوم دائمًا، فيظهر الشيك في
  // استثناءات مطابقة البنك بتاريخ غير يوم الإيداع الفعلي.
  const [depositing, setDepositing] = useState<Cheque | null>(null);
  const [depositDate, setDepositDate] = useState(today);
  // تحصيل/صرف مع تخصيص على فواتير (الحزمة ب): الشيك قيد التحصيل + مبالغ التخصيص.
  const [clearing, setClearing] = useState<Cheque | null>(null);
  // تعديل شيك قبل التحصيل (شيكات 11): رقم/بنك/مبلغ/استحقاق/ملاحظات.
  const [editing, setEditing] = useState<Cheque | null>(null);
  const [editForm, setEditForm] = useState({ cheque_number: "", bank_name: "", amount: "", due_date: "", notes: "" });
  const [clearAllocs, setClearAllocs] = useState<Record<number, number>>({});
  // fix3-7: تاريخ التحصيل/الصرف الفعلي من الشاشة — كان يُرسل فارغًا
  // فيقع القيد بتاريخ الإدخال لا بتاريخ البنك.
  const [clearDate, setClearDate] = useState(today);
  // سعر صرف يوم التحصيل للشيك الأجنبي (فارغ = سعر التسجيل بلا فرق).
  const [clearRate, setClearRate] = useState<string>("");
  // بند ٤٩: الجزء المحصَّل الآن (فارغ = كل المتبقي على الشيك).
  const [clearAmount, setClearAmount] = useState<string>("");
  // شيك مفتوح لنافذة إيقاف الصرف (سبب مكتوب إلزامي).
  const [stopping, setStopping] = useState<Cheque | null>(null);
  const [stopReason, setStopReason] = useState("");
  const [stopDate, setStopDate] = useState(today);

  // فواتير مفتوحة (مرحّلة غير مسددة) لشريك الشيك قيد التحصيل.
  const clearInvoices = useLoad<(SalesInvoice | PurchaseInvoice)[]>(
    async () => {
      if (!clearing) return [];
      if (clearing.kind === "RECEIVED" && clearing.customer) {
        const list = await apiGet<SalesInvoice[]>(
          `/retail/invoices/?company=${companyId}&customer=${clearing.customer}&status=POSTED&for_allocation=1`,
        );
        return list.filter((i) => Number(i.remaining_amount ?? 0) > 0);
      }
      if (clearing.kind === "ISSUED" && clearing.supplier) {
        const list = await apiGet<PurchaseInvoice[]>(
          `/purchasing/invoices/?company=${companyId}&supplier=${clearing.supplier}&status=POSTED&for_allocation=1`,
        );
        return list.filter((i) => Number(i.remaining_amount ?? 0) > 0);
      }
      return [];
    },
    [clearing, companyId],
  );

  // فواتير الطرف المفتوحة لخطة التوزيع: بيع للوارد وشراء للصادر.
  const planInvoices = useLoad<(SalesInvoice | PurchaseInvoice)[]>(
    async () => {
      if (!partnerId) return [];
      if (kind === "RECEIVED") {
        const list = await apiGet<SalesInvoice[]>(
          `/retail/invoices/?company=${companyId}&customer=${partnerId}&status=POSTED&for_allocation=1`,
        );
        return list;
      }
      const list = await apiGet<PurchaseInvoice[]>(
        `/purchasing/invoices/?company=${companyId}&supplier=${partnerId}&status=POSTED&for_allocation=1`,
      );
      return list;
    },
    [partnerId, kind, companyId],
  );

  // تعبئة مسبقة مرة واحدة عند القدوم من فاتورة: سطر خطة على الفاتورة
  // بالمتبقي، ومبلغ الشيك = المتبقي (قابل للتعديل).
  const [prefillDone, setPrefillDone] = useState(false);
  useEffect(() => {
    if (!isNew || prefillDone || !prefillInvoice) return;
    const list = planInvoices.data ?? [];
    if (!list.length) return;
    const target = list.find((inv) => inv.id === prefillInvoice);
    if (target) {
      const remaining = Number((target as { remaining_amount?: string | number }).remaining_amount ?? 0);
      if (remaining > 0) {
        setPlan((prev) => ({ ...prev, [target.id]: remaining }));
        setAmount((prev) => prev || String(remaining));
        setAllocateToBalance(false);
      }
    }
    setPrefillDone(true);
  }, [isNew, prefillDone, prefillInvoice, planInvoices.data]);

  const planTotal = Object.values(plan).reduce((sum, value) => sum + Number(value || 0), 0);
  const planRows = Object.entries(plan)
    .filter(([, amount]) => Number(amount) > 0)
    .map(([invoice, amount]) => ({ invoice: Number(invoice), amount: Number(amount) }));
  const planOverAmount = planTotal > Number(amount || 0) + 0.009;

  const openEdit = (cheque: Cheque) => {
    setEditing(cheque);
    setEditForm({
      cheque_number: cheque.cheque_number,
      bank_name: cheque.bank_name,
      amount: String(cheque.amount),
      due_date: String(cheque.due_date).slice(0, 10),
      notes: cheque.notes ?? "",
    });
    setError(null);
    setMsg(null);
  };

  const saveEdit = async () => {
    if (!editing) return;
    setBusy(true);
    setError(null);
    try {
      await apiPatch(`/cheques/cheques/${editing.id}/?company=${companyId}`, {
        cheque_number: editForm.cheque_number,
        bank_name: editForm.bank_name,
        amount: editForm.amount,
        due_date: editForm.due_date,
        notes: editForm.notes,
      });
      setMsg(`تم تعديل الشيك ${editForm.cheque_number}.`);
      setEditing(null);
      setReloadKey((k) => k + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر تعديل الشيك.");
    } finally {
      setBusy(false);
    }
  };

  const openClear = (cheque: Cheque) => {
    setClearing(cheque);
    setClearDate(today);
    // فارغ = كل المتبقي؛ يكتب المحاسب مبلغًا أقل فيصير تحصيلًا جزئيًا.
    setClearAmount("");
    setClearRate(cheque.exchange_rate ?? "");
    // نافذة التحصيل تبدأ من خطة الشيك: المستخدم يرى ما اختاره عند الإصدار
    // ويعدّله إن تغيّرت الفواتير قبل التحصيل.
    setClearAllocs(
      Object.fromEntries(((cheque.allocations ?? []) as ChequeAllocation[]).map((row) => [row.invoice_id, Number(row.amount)])),
    );
    setError(null);
    setMsg(null);
  };

  const confirmClear = async () => {
    if (!clearing) return;
    const allocations = Object.entries(clearAllocs)
      .filter(([, amt]) => Number(amt) > 0)
      .map(([invoice, amount]) => ({ invoice: Number(invoice), amount: Number(amount) }));
    const allocatedTotal = allocations.reduce((s, a) => s + a.amount, 0);
    const chequeAmount = Number(clearing.amount);
    // الباقي غير الموزَّع يبقى على الحساب (دفعة مقدمة) — مسموح ومقصود.
    if (allocatedTotal > chequeAmount + 0.009) {
      setError(`مجموع التوزيع (${fmtMoney(allocatedTotal)}) أكبر من مبلغ الشيك (${fmtMoney(chequeAmount)}).`);
      return;
    }
    // الربط لا يُكتب فوقه: تحصيل على فواتير لا تشمل الفاتورة المربوطة
    // يستحق تحذيرًا صريحًا قبل التنفيذ (الخادم يعلّم عدم التطابق).
    if (
      clearing.related_invoice_id &&
      allocations.length > 0 &&
      !allocations.some((row) => row.invoice === clearing.related_invoice_id)
    ) {
      if (
        !window.confirm(
          `الشيك مربوط بالفاتورة ${clearing.related_invoice_number ?? clearing.related_invoice_id} وهي ليست في التوزيع — التحصيل سيقع على فواتير أخرى. تكمل؟`,
        )
      )
        return;
    }
    const portion = clearAmount.trim() ? Number(clearAmount) : chequeAmount;
    if (!portion || portion <= 0) {
      setError("المبلغ المحصَّل غير صحيح.");
      return;
    }
    if (portion > chequeAmount + 0.009) {
      setError(`المبلغ المحصَّل (${fmtMoney(portion)}) أكبر من المتبقي على الشيك (${fmtMoney(chequeAmount)}).`);
      return;
    }
    if (
      portion < chequeAmount - 0.009 &&
      !window.confirm(
        `تحصيل جزئي: ${fmtMoney(portion)} من ${fmtMoney(chequeAmount)}، ويبقى ${fmtMoney(chequeAmount - portion)} مستحقًا على الشيك. تكمل؟`,
      )
    )
      return;
    if (!window.confirm(`تحصيل/صرف الشيك ${clearing.cheque_number} بمبلغ ${fmtMoney(portion)}؟ سيُرحَّل القيد فورًا.`)) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await clearChequeWithEarlyConfirm<Cheque>(clearing.id, {
        allocations: allocations.length > 0 ? allocations : undefined,
        clear_date: clearDate || undefined,
        // بند ٤٩: الجزء المحصَّل الآن — فارغ يعني كل المتبقي.
        amount: clearAmount.trim() ? clearAmount.trim() : undefined,
        // الشيك الأجنبي: سعر يوم التحصيل — الفرق بينه وبين سعر التسجيل
        // يُرحَّل على فروق العملة المحققة لا على البنك.
        clearance_rate: clearing.amount_fc && clearRate.trim() ? clearRate.trim() : undefined,
      });
      // رفض المستخدم التحصيل المبكر: لا تغيير ولا رسالة خطأ.
      if (updated === null) return;
      setMsg(`تم تحصيل/صرف الشيك ${clearing.cheque_number} (قيد ${updated.journal_entry_number ?? ""}).`);
      setClearing(null);
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر تنفيذ الإجراء.");
    } finally {
      setBusy(false);
    }
  };

  const confirmDeposit = async () => {
    if (!depositing) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await apiPost<Cheque>(`/cheques/cheques/${depositing.id}/deposit/`, {
        ...(depositDate ? { deposit_date: depositDate } : {}),
      });
      setMsg(
        `أُودع الشيك ${updated.cheque_number} للتحصيل بتاريخ ${fmtDateDMY(
          updated.deposit_date ?? depositDate,
        )} (بلا قيد محاسبي).`,
      );
      setDepositing(null);
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر إيداع الشيك.");
    } finally {
      setBusy(false);
    }
  };

  const removeCheque = async (cheque: Cheque) => {
    if (
      !window.confirm(
        `حذف الشيك ${cheque.cheque_number}؟ الحذف نهائي — يختفي من كل القوائم والتقارير والعدّادات، ` +
          "ويتشال معاه قيد استلامه (يُعكس) فيبقى الدفتر متوازنًا. " +
          "الشيك الذي سبق إيداعه أو تحصيله أو توزيعه على فواتير لا يُحذف (يُلغى أو يُعكس أثره).",
      )
    )
      return;
    setBusy(true);
    setError(null);
    try {
      await apiDelete(`/cheques/cheques/${cheque.id}/`);
      setMsg(`حُذف الشيك ${cheque.cheque_number}.`);
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر حذف الشيك.");
    } finally {
      setBusy(false);
    }
  };

  const chequeHref = (id: number) => `/documents/cheque/${id}`;

  const cheques = useLoad<Cheque[]>(
    () => {
      const q = new URLSearchParams();
      if (kindFilter) q.set("kind", kindFilter);
      if (statusFilter) q.set("status", statusFilter);
      if (dueFilter) q.set("due", dueFilter);
      if (debouncedSearch) q.set("search", debouncedSearch);
      if (dateFrom) q.set("date_from", dateFrom);
      if (dateTo) q.set("date_to", dateTo);
      return apiGet<Cheque[]>(`/cheques/cheques/?${q.toString()}`);
    },
    [kindFilter, statusFilter, dueFilter, debouncedSearch, dateFrom, dateTo, reloadKey],
  );
  const due = useLoad<DueCheques>(
    () => apiGet<DueCheques>("/cheques/cheques/due/"),
    [reloadKey],
  );
  const accounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );
  const customers = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/customers/?company=${companyId}`),
    [companyId],
  );
  const suppliers = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/suppliers/?company=${companyId}`),
    [companyId],
  );
  const bankAccounts = (accounts.data ?? []).filter((a) => a.kind === "BANK");
  const partners = kind === "RECEIVED" ? customers.data ?? [] : suppliers.data ?? [];

  const reload = () => {
    setReloadKey((k) => k + 1);
    setError(null);
    setMsg(null);
  };

  const createCheque = async () => {
    if (!number || !bankName || !amount || !partnerId || !accountId) {
      setError("أكمل بيانات الشيك: الرقم والبنك والمبلغ والشريك وحساب البنك.");
      return;
    }
    if (planOverAmount) {
      setError(
        `مجموع التوزيع (${fmtMoney(planTotal)}) أكبر من مبلغ الشيك (${fmtMoney(Number(amount))}) — قلّل التوزيع.`,
      );
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const created = await apiPost<Cheque>("/cheques/cheques/", {
        kind,
        cheque_number: number,
        bank_name: bankName,
        amount,
        issue_date: issueDate,
        due_date: dueDate,
        customer: kind === "RECEIVED" ? partnerId : null,
        supplier: kind === "ISSUED" ? partnerId : null,
        treasury_account: accountId,
        // الحقلان يُرسلان دائمًا وبشكل صريح: خطة فواتير ⇒ توزيع بلا رصيد،
        // وبلا خطة ⇒ الشيك على حساب العميل (أو رصيد حر إن ألغى المستخدم
        // الخانة). إغفال الحقل كان يجعل الشيك الحر 400 بلا سبب مفهوم.
        allocations: planRows.length > 0 ? planRows : undefined,
        allocate_to_balance: planRows.length > 0 ? false : allocateToBalance,
        notes,
      });
      setNumber("");
      setBankName("");
      setAmount("");
      setPartnerId("");
      setPlan({});
      setAllocateToBalance(true);
      setInvoiceQuery("");
      setNotes("");
      const postingOff = created.post_dated_posting_enabled === false;
      setMsg(
        created.post_dated_posted
          ? "سُجّل الشيك ورُحّل قيده المؤجل عند التسجيل (مفتاح الشيكات المؤجلة مفعّل)."
          : postingOff
            ? "الشيك اتسجل، بس مش هيترحّل له قيد ولا هيأثر على ذمة الطرف ولا على الفاتورة — لأن «ترحيل الشيكات المؤجلة» مقفول في إعدادات الشركة. فعّله من إعدادات الشركة (بلا أثر رجعي على الشيكات المسجّلة قبل التفعيل)."
            : "سُجّل الشيك — بلا أي قيد محاسبي حتى تحصيله.",
      );
      setMsgNeedsSettings(postingOff && !created.post_dated_posted);
      reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/cheques");
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر تسجيل الشيك.");
    } finally {
      setBusy(false);
    }
  };

  const runAction = async (
    cheque: Cheque,
    actionName: "clear" | "bounce" | "cancel" | "reverse_clearance" | "revert_action",
    confirmText: string,
  ) => {
    if (!window.confirm(confirmText)) return;
    // الارتداد والإلغاء إجراءان يغيّران مصير ورقة الدفع: سبب مكتوب إلزامي
    // (الخادم يرفضهما بلا سبب، فلا يُرسَل طلب سيرفض).
    let reason = "";
    if (
      actionName === "bounce" ||
      actionName === "cancel" ||
      actionName === "reverse_clearance" ||
      actionName === "revert_action"
    ) {
      const entered = window.prompt(
        actionName === "bounce"
          ? "سبب ارتداد الشيك (مطلوب):"
          : actionName === "cancel"
            ? "سبب إلغاء الشيك (مطلوب):"
            : actionName === "revert_action"
              ? "سبب عكس الإجراء (مطلوب):"
              : "سبب عكس التحصيل (مطلوب — تصحيح خطأ، لا ارتداد):",
      );
      if (entered === null) return;
      reason = entered.trim();
      if (!reason) {
        setError("السبب مطلوب — لم يُنفَّذ الإجراء.");
        return;
      }
    }
    // fix3-3/4: تاريخ الإجراء يحكم قيد العكس — الشاشة كانت لا ترسله
    // أصلًا فيقع العكس بتاريخ الإدخال لا بتاريخ الحدث.
    let actionDate = "";
    if (actionName === "bounce" || actionName === "cancel" || actionName === "reverse_clearance" || actionName === "revert_action") {
      const enteredDate = window.prompt("تاريخ الإجراء (YYYY-MM-DD) — اتركه فارغًا لليوم:", today);
      if (enteredDate === null) return;
      actionDate = enteredDate.trim();
      if (actionDate && !/^\d{4}-\d{2}-\d{2}$/.test(actionDate)) {
        setError("تاريخ الإجراء غير صحيح — استخدم YYYY-MM-DD.");
        return;
      }
    }
    setBusy(true);
    setError(null);
    try {
      const updated =
        actionName === "clear"
          ? await clearChequeWithEarlyConfirm<Cheque>(cheque.id, {})
          : await apiPost<Cheque>(
              `/cheques/cheques/${cheque.id}/${actionName}/`,
              {
                ...(reason ? { reason } : {}),
                ...(actionDate && actionName === "bounce" ? { bounce_date: actionDate } : {}),
                ...(actionDate && actionName === "cancel" ? { cancel_date: actionDate } : {}),
                ...(actionDate && (actionName === "reverse_clearance" || actionName === "revert_action")
                  ? { action_date: actionDate }
                  : {}),
              },
            );
      // رفض المستخدم التحصيل المبكر: لا تغيير ولا رسالة خطأ.
      if (updated === null) return;
      setMsg(
        actionName === "clear"
          ? `تم تحصيل/صرف الشيك ${cheque.cheque_number} (قيد ${updated.journal_entry_number ?? ""}).`
          : actionName === "bounce"
            ? `ارتد الشيك ${cheque.cheque_number}.`
            : actionName === "reverse_clearance"
              ? `عُكس تحصيل الشيك ${cheque.cheque_number} وعاد للانتظار (بلا تسجيل ارتداد).`
              : actionName === "revert_action"
                ? `عُكس إجراء الشيك ${cheque.cheque_number} ورجع لحالته السابقة.`
                : `أُلغي الشيك ${cheque.cheque_number}.`,
      );
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر تنفيذ الإجراء.");
    } finally {
      setBusy(false);
    }
  };

  // بند ٤٩: إيقاف الصرف وإلغاؤه وتقديم الشيك بعده.
  const confirmStop = async () => {
    if (!stopping) return;
    if (!stopReason.trim()) {
      setError("سبب إيقاف الصرف مطلوب — يُسجَّل في سجل التدقيق.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await apiPost(`/cheques/cheques/${stopping.id}/stop/`, {
        reason: stopReason.trim(),
        stop_date: stopDate || undefined,
      });
      setMsg(`أُوقف صرف الشيك ${stopping.cheque_number} — الالتزام ما زال قائمًا على المورّد.`);
      setStopping(null);
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر إيقاف الصرف.");
    } finally {
      setBusy(false);
    }
  };
  const liftStop = async (cheque: Cheque) => {
    const entered = window.prompt("سبب إلغاء إيقاف الصرف (مطلوب):");
    if (entered === null) return;
    const reason = entered.trim();
    if (!reason) {
      setError("السبب مطلوب — لم يُنفَّذ الإجراء.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await apiPost(`/cheques/cheques/${cheque.id}/lift_stop/`, { reason });
      setMsg(`أُلغي إيقاف الشيك ${cheque.cheque_number} — رجع كما كان (بإعادة قيده المؤجل إن وُجد).`);
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر إلغاء الإيقاف.");
    } finally {
      setBusy(false);
    }
  };
  const presentAfterStop = async (cheque: Cheque) => {
    const paid = window.confirm(
      `الشيك ${cheque.cheque_number} قُدّم على البنك بعد الإيقاف وصُرف رغم الإيقاف؟ ` +
        "موافق = صُرف فعلًا (يُسجَّل صرفًا بتاريخ اليوم). إلغاء = رُدّ بلا صرف (تُسجَّل الواقعة فقط).",
    );
    setBusy(true);
    setError(null);
    try {
      await apiPost(`/cheques/cheques/${cheque.id}/stop_presented/`, { paid });
      setMsg(
        paid
          ? `سُجّل صرف الشيك ${cheque.cheque_number} رغم الإيقاف (بتاريخ اليوم).`
          : `سُجّل تقديم الشيك ${cheque.cheque_number} بعد الإيقاف ورُدّ — لا قيد.`,
      );
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر تسجيل التقديم.");
    } finally {
      setBusy(false);
    }
  };
  // fix3-4/6: رسوم ارتداد واستبدال وتعديل — كانت API فقط بلا أزرار.
  const chargeFee = async (cheque: Cheque) => {
    const entered = window.prompt(`رسوم ارتداد الشيك ${cheque.cheque_number} التي خصمها البنك:`);
    if (entered === null) return;
    const feeAmount = Number(entered);
    if (!feeAmount || feeAmount <= 0) { setError("مبلغ الرسوم غير صحيح."); return; }
    const toCustomer =
      cheque.kind === "RECEIVED" &&
      window.confirm("تحميل الرسوم على العميل (تعود مستحقة عليه)؟ إلغاء = مصروف بنكي على الشركة.");
    setBusy(true); setError(null);
    try {
      await apiPost(`/cheques/cheques/${cheque.id}/fee/`, { amount: feeAmount, charge_to_customer: toCustomer });
      setMsg(`سُجّلت رسوم ارتداد الشيك ${cheque.cheque_number}${toCustomer ? " على العميل" : " مصروفًا بنكيًا"}.`);
      reload();
    } catch (e) { setError(e instanceof Error ? e.message : "تعذّر تسجيل الرسوم."); }
    finally { setBusy(false); }
  };
  const replaceCheque = async (cheque: Cheque) => {
    const newNumber = window.prompt(`رقم الشيك البديل عن المرتد ${cheque.cheque_number}:`);
    if (!newNumber?.trim()) return;
    const newDue = window.prompt("تاريخ استحقاق البديل (YYYY-MM-DD) — فارغ = نفس استحقاق الأصل:", cheque.due_date);
    if (newDue === null) return;
    setBusy(true); setError(null);
    try {
      await apiPost(`/cheques/cheques/${cheque.id}/replace/`, {
        cheque_number: newNumber.trim(),
        ...(newDue.trim() ? { due_date: newDue.trim() } : {}),
      });
      setMsg(`سُجّل بديل للشيك ${cheque.cheque_number}.`);
      reload();
    } catch (e) { setError(e instanceof Error ? e.message : "تعذّر الاستبدال."); }
    finally { setBusy(false); }
  };
  if (cheques.loading || due.loading) return <Loading />;
  // فشل التحميل كان يُعرض كـ«لا توجد شيكات مطابقة للفلاتر» — فيظن المستخدم
  // أن لا شيكات له أصلًا. الخطأ الآن برسالة موحّدة وزر إعادة محاولة.
  const loadError = cheques.error ?? due.error;
  const retryLoad = () => {
    cheques.retry();
    due.retry();
  };
  const dueToday = due.data?.due_today ?? [];
  const overdue = due.data?.overdue ?? [];
  const depositedOverdue = due.data?.under_collection_overdue ?? [];
  const dueSoon = due.data?.due_soon ?? [];
  // المودع للتحصيل ولم يُصفَّ بعد: الشيك خرج من الدرج ولم يدخل النقد —
  // كان الخادم يرسله في مجموعة `under_collection` والشاشة تتجاهله تمامًا.
  const underCollection = due.data?.under_collection ?? [];
  // كل مجموعة مقسّمة على صفحات (١٠٠ صف)، فطول المصفوفة ليس العدد الحقيقي.
  const groupCount = (key: string, rows: Cheque[]) =>
    due.data?.counts?.[key] ?? rows.length;
  const anyTruncated = Object.values(due.data?.has_next ?? {}).some(Boolean);

  /** تواريخ الشيك وتفاصيله: كانت عمودًا في الجدول (8.5rem) يضغط بقية
   *  الأعمدة عند 1024 فيتجاوز الجدول الحاوية. نزلت صف تفاصيل تحت السجل
   *  حسب معيار الجداول: العمود الزايد ينزل تحت الصف، لا تمرير أفقي. */
  const renderChequeDates = (c: Cheque) => (
              <>
  <div>{fmtDateDMY(c.issue_date)}</div>
  <div className="text-muted" style={{ fontSize: "0.75rem" }}>
{fmtDateDMY(c.due_date)}
{c.is_overdue ? " — متأخر" : ""}
  </div>
  {c.deposit_date && (
<div className="text-muted" style={{ fontSize: "0.75rem" }}>
  إيداع {fmtDateDMY(c.deposit_date)}
  {c.first_deposit_date && c.first_deposit_date !== c.deposit_date
    ? ` (أول إيداع ${fmtDateDMY(c.first_deposit_date)})`
    : ""}
</div>
  )}
  {c.first_deposit_date && c.first_deposit_date !== c.deposit_date && (
<div className="text-muted" style={{ fontSize: "0.75rem" }}>
  أول إيداع {fmtDateDMY(c.first_deposit_date)}
</div>
  )}
  {c.cleared_date && (
<div className="text-muted" style={{ fontSize: "0.75rem" }}>
  تصفية {fmtDateDMY(c.cleared_date)}
</div>
  )}
  {c.bounced_date && (
<div style={{ fontSize: "0.75rem", color: "var(--danger)" }}>
  ارتداد {fmtDateDMY(c.bounced_date)}
</div>
  )}
  <ChequeAging
issueDate={c.issue_date}
dueDate={c.due_date}
status={c.status}
today={today}
  />
  {c.action_date && (
<div className="text-muted" style={{ fontSize: "0.75rem" }}>
  إجراء {fmtDateDMY(c.action_date)}
  {c.bounce_reason ? ` — ${c.bounce_reason}` : ""}
  {c.cancel_reason ? ` — ${c.cancel_reason}` : ""}
</div>
  )}
  {(c.replaces_number || (c.replaced_by ?? []).length > 0) && (
<div className="text-muted" style={{ fontSize: "0.75rem" }}>
  {c.replaces_number ? `بديل عن ${c.replaces_number}` : ""}
  {c.replaces_number && (c.replaced_by ?? []).length > 0 ? " · " : ""}
  {(c.replaced_by ?? []).length > 0
    ? `استُبدل بـ ${(c.replaced_by ?? [])
        .map((r) => r.cheque_number)
        .join("، ")}`
    : ""}
</div>
  )}
              </>
  );

  return (
    <div>
      <PageHeader
        title={isNew ? "تسجيل شيك جديد" : "الشيكات الآجلة"}
        subtitle={chequesSubtitle(isNew, postDatedEnabled)}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/cheques">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={error} />
      {msg && (
        <div className="success-box">
          {msg}
          {msgNeedsSettings && (
            <>
              {" "}
              <Link to="/core/companies">افتح إعدادات الشركة</Link>
            </>
          )}
        </div>
      )}

      {!isNew && (cheques.data ?? []).some((c) => Boolean(c.accounting_warning_ar)) && (
        <div className="notice-box">
          فيه شيكات مسجّلة <strong>بلا قيد محاسبي</strong> لأن «ترحيل الشيكات المؤجلة» موقوف في إعدادات
          الشركة — الشيك لا يمسّ ذمة الطرف ولا فاتورته حتى التحصيل/الصرف.{" "}
          <Link to="/core/companies">افتح إعدادات الشركة</Link> لتفعيله للشيكات الجديدة (بلا أثر رجعي).
        </div>
      )}
      {!isNew && (
        <>
      {(overdue.length > 0 || dueToday.length > 0 || depositedOverdue.length > 0 || dueSoon.length > 0 || underCollection.length > 0) && (
        <Card title="شيكات مستحقة">
          {overdue.length > 0 && (
            <p style={{ color: "var(--danger)" }}>
              متأخرة ({groupCount("overdue", overdue)}):{" "}
              {overdue.map((c, index) => (
                <span key={c.id}>
                  {index > 0 ? "، " : ""}
                  <Link to={chequeHref(c.id)}>{c.cheque_number}</Link> — {c.partner_name}
                </span>
              ))}
            </p>
          )}
          {depositedOverdue.length > 0 && (
            <p style={{ color: "var(--danger)" }}>
              منها مودعة للتحصيل وفات استحقاقها ({groupCount("under_collection_overdue", depositedOverdue)}):{" "}
              {depositedOverdue.map((c, index) => (
                <span key={c.id}>
                  {index > 0 ? "، " : ""}
                  <Link to={chequeHref(c.id)}>{c.cheque_number}</Link> — {c.partner_name}
                </span>
              ))}
            </p>
          )}
          {dueToday.length > 0 && (
            <p>
              تستحق اليوم ({groupCount("due_today", dueToday)}):{" "}
              {dueToday.map((c, index) => (
                <span key={c.id}>
                  {index > 0 ? "، " : ""}
                  <Link to={chequeHref(c.id)}>{c.cheque_number}</Link> — {c.partner_name}
                </span>
              ))}
            </p>
          )}
          {underCollection.length > 0 && (
            <p>
              مودعة للتحصيل ولم تُصفَّ بعد ({groupCount("under_collection", underCollection)}):{" "}
              {underCollection.map((c, index) => (
                <span key={c.id}>
                  {index > 0 ? "، " : ""}
                  <Link to={chequeHref(c.id)}>{c.cheque_number}</Link> — {c.partner_name}
                </span>
              ))}
            </p>
          )}
          {dueSoon.length > 0 && (
            <p className="muted">
              تستحق خلال 7 أيام ({groupCount("due_soon", dueSoon)}):{" "}
              {dueSoon.map((c, index) => (
                <span key={c.id}>
                  {index > 0 ? "، " : ""}
                  <Link to={chequeHref(c.id)}>{c.cheque_number}</Link> ({fmtDateDMY(c.due_date)})
                </span>
              ))}
            </p>
          )}
          {anyTruncated && (
            <p className="muted">
              تُعرض أول صفحة من كل مجموعة — باقي الشيكات في السجل أدناه.
            </p>
          )}
        </Card>
      )}
        </>
      )}

      {isNew && (
      <Card title="بيانات الشيك">
        <div className="form-grid">
          <label>
            النوع
            <select
              value={kind}
              onChange={(e) => {
                setKind(e.target.value as "RECEIVED" | "ISSUED");
                setPartnerId("");
              }}
            >
              <option value="RECEIVED">وارد (من عميل)</option>
              <option value="ISSUED">صادر (لمورّد)</option>
            </select>
          </label>
          <label>
            رقم الشيك
            <input value={number} onChange={(e) => setNumber(e.target.value)} />
          </label>
          <label>
            البنك المسحوب عليه
            <input value={bankName} onChange={(e) => setBankName(e.target.value)} />
          </label>
          <label>
            المبلغ
            <input
              type="number"
              step="0.01"
              min="0"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
            />
          </label>
          <label>
            تاريخ الإصدار
            <DateInput value={issueDate} onChange={setIssueDate} />
          </label>
          <label>
            تاريخ الاستحقاق
            <DateInput value={dueDate} onChange={setDueDate} />
          </label>
          <label>
            {kind === "RECEIVED" ? "العميل" : "المورّد"}
            <select
              value={partnerId}
              onChange={(e) =>
                setPartnerId(e.target.value ? Number(e.target.value) : "")
              }
            >
              <option value="">— اختر —</option>
              {partners.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            حساب البنك (للتحصيل/الصرف)
            <select
              value={accountId}
              onChange={(e) =>
                setAccountId(e.target.value ? Number(e.target.value) : "")
              }
            >
              <option value="">— اختر —</option>
              {bankAccounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </label>
          <div style={{ gridColumn: "1 / -1" }}>
            <label style={{ display: "block", marginBottom: "0.35rem" }}>
              <input
                type="checkbox"
                checked={planRows.length > 0 ? false : allocateToBalance}
                disabled={planRows.length > 0}
                onChange={(e) => setAllocateToBalance(e.target.checked)}
              />{" "}
              الشيك على حساب {kind === "RECEIVED" ? "العميل" : "المورّد"} (رصيد مفتوح)
            </label>
            <p className="muted" style={{ fontSize: "0.8rem", margin: "0 0 0.35rem" }}>
              {planRows.length > 0
                ? "موقوف: خطة الفواتير أدناه هي التي تحدد أين يقع المبلغ."
                : allocateToBalance
                  ? "المبلغ كله على حساب الطرف كدفعة مقدمة حتى التحصيل."
                  : "المبلغ رصيد حر بلا ربط بحساب الطرف — يحتاج مراجعة المحاسب."}
            </p>
            <div className="card-subtitle">توزيع الشيك على فواتير (اختياري)</div>
            <p className="muted" style={{ fontSize: "0.85rem", margin: "0.25rem 0" }}>
              اختر الفواتير التي يسددها هذا الشيك واكتب المبلغ أمام كل واحدة. المجموع لا يتجاوز مبلغ الشيك،
              والباقي غير الموزَّع يبقى على حساب الطرف (دفعة مقدمة) حتى التحصيل. الشيك لا يرحّل أي قيد
              في هذه الخطوة.
            </p>
            {!partnerId ? (
              <p className="muted">اختر {kind === "RECEIVED" ? "العميل" : "المورّد"} أولًا لعرض فواتيره المفتوحة.</p>
            ) : planInvoices.loading ? (
              <Loading />
            ) : (planInvoices.data ?? []).length === 0 ? (
              <p className="muted">لا توجد فواتير مفتوحة لهذا الطرف — يمكن تسجيل الشيك بلا توزيع.</p>
            ) : (
              <>
                <input
                  placeholder="ابحث برقم الفاتورة…"
                  value={invoiceQuery}
                  onChange={(e) => setInvoiceQuery(e.target.value)}
                  style={{ marginBottom: "0.5rem", maxWidth: "22rem" }}
                />
                <div className="table-wrap">
                  <table className="table table-dense">
                    <thead>
                      <tr>
                        <th>توزيع</th>
                        <th>الفاتورة</th>
                        <th>التاريخ</th>
                        <th className="num">المتبقي</th>
                        {/* حالة سداد الفاتورة محسوبة من التوزيع في الخادم —
                            تظهر هنا حتى يرى المستخدم أثر توزيعه قبل الحفظ. */}
                        <th>حالة السداد</th>
                        <th className="num">المبلغ الموزَّع</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(planInvoices.data ?? [])
                        .filter((inv) => !invoiceQuery.trim() || String(inv.number ?? "").includes(invoiceQuery.trim()))
                        .map((inv) => {
                          const remaining = Number(inv.remaining_amount ?? 0);
                          const value = Number(plan[inv.id] ?? 0);
                          return (
                            <tr key={inv.id}>
                              <td>
                                <input
                                  type="checkbox"
                                  checked={value > 0}
                                  disabled={remaining <= 0}
                                  onChange={(e) =>
                                    setPlan((prev) => ({
                                      ...prev,
                                      [inv.id]: e.target.checked ? remaining : 0,
                                    }))
                                  }
                                />
                              </td>
                              <td className="nowrap">{inv.number ?? `#${inv.id}`}</td>
                              <td className="nowrap">{fmtDateDMY(inv.invoice_date)}</td>
                              <td className="num">{fmtMoney(remaining)}</td>
                              <td className="nowrap">
                                <PaymentStatusBadge status={inv.payment_status} />
                              </td>
                              <td className="num">
                                <input
                                  type="number"
                                  min="0"
                                  step="0.01"
                                  value={value || ""}
                                  onChange={(e) =>
                                    setPlan((prev) => ({ ...prev, [inv.id]: Number(e.target.value) }))
                                  }
                                  style={{ width: "8.5rem" }}
                                />
                              </td>
                            </tr>
                          );
                        })}
                    </tbody>
                  </table>
                </div>
                <p>
                  مجموع التوزيع: <strong>{fmtMoney(planTotal)}</strong> من {fmtMoney(Number(amount || 0))}
                  {planOverAmount && (
                    <span style={{ color: "#b02a37" }}> — أكبر من مبلغ الشيك، قلّل التوزيع قبل الحفظ.</span>
                  )}
                </p>
              </>
            )}
          </div>
          <label>
            ملاحظات
            <input value={notes} onChange={(e) => setNotes(e.target.value)} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" disabled={busy || !canCreate} onClick={createCheque}>
              تسجيل الشيك
            </Button>
          </div>
        </div>
      </Card>
      )}

      {!isNew && (
        <>
      {editing && (
        <Card title={`تعديل الشيك ${editing.cheque_number}`}>
          <p className="muted">
            التعديل قبل التحصيل فقط (منتظر/مستحق/مودع). المرتد لا يُعدَّل — يُستبدل بشيك جديد.
          </p>
          <div className="form-grid">
            <label>
              رقم الشيك
              <input value={editForm.cheque_number} onChange={(e) => setEditForm({ ...editForm, cheque_number: e.target.value })} />
            </label>
            <label>
              البنك
              <input value={editForm.bank_name} onChange={(e) => setEditForm({ ...editForm, bank_name: e.target.value })} />
            </label>
            <label>
              المبلغ
              <input type="number" min="0.01" step="0.01" value={editForm.amount} onChange={(e) => setEditForm({ ...editForm, amount: e.target.value })} />
            </label>
            <label>
              تاريخ الاستحقاق
              <DateInput value={editForm.due_date} onChange={(v) => setEditForm({ ...editForm, due_date: v })} />
            </label>
            <label>
              ملاحظات
              <input value={editForm.notes} onChange={(e) => setEditForm({ ...editForm, notes: e.target.value })} />
            </label>
          </div>
          <div className="form-actions">
            <Button variant="primary" type="button" disabled={busy} onClick={() => void saveEdit()}>
              {busy ? "جارٍ الحفظ…" : "حفظ التعديل"}
            </Button>
            <Button variant="outline-secondary" type="button" onClick={() => setEditing(null)}>
              إلغاء
            </Button>
          </div>
        </Card>
      )}
      {stopping && (
        <Card title={`إيقاف صرف الشيك ${stopping.cheque_number} — ${fmtMoney(stopping.amount)}`}>
          <p className="muted">
            إيقاف الصرف تعليمة للمصرف، لا إلغاء ولا صرف: الالتزام على المورّد يبقى قائمًا،
            وقيد الإصدار المؤجل (إن وُجد) يُعكس فترجع ذمة المورّد عادية وتُعاد فاتورته مفتوحة.
            إلغاء الإيقاف يعيد الشيك كما كان.
          </p>
          <div className="form-grid">
            <label>
              سبب إيقاف الصرف
              <input value={stopReason} onChange={(e) => setStopReason(e.target.value)} />
            </label>
            <label>
              تاريخ التعليمة
              <DateInput value={stopDate} onChange={setStopDate} />
            </label>
          </div>
          <div className="form-actions">
            <Button variant="primary" type="button" disabled={busy || !canBounce} onClick={() => void confirmStop()}>
              {busy ? "جارٍ الإيقاف…" : "تأكيد إيقاف الصرف"}
            </Button>
            <Button variant="outline-secondary" type="button" onClick={() => setStopping(null)}>
              إلغاء
            </Button>
          </div>
        </Card>
      )}
      {depositing && (
        <Card title={`إيداع الشيك ${depositing.cheque_number} في البنك — ${fmtMoney(depositing.amount)}`}>
          <p className="muted">
            الإيداع نقل حالة فقط: الشيك يخرج من الدرج إلى البنك، ولا يُرحَّل أي قيد حتى
            التحصيل — ويظهر في مطابقة البنك ضمن المستندات بلا قيد محاسبي.
          </p>
          <div className="form-grid">
            <label>
              تاريخ الإيداع
              <DateInput value={depositDate} onChange={setDepositDate} />
            </label>
          </div>
          <div className="form-actions">
            <Button variant="primary" type="button" disabled={busy || !canEdit} onClick={() => void confirmDeposit()}>
              {busy ? "جارٍ الإيداع…" : "تأكيد الإيداع للتحصيل"}
            </Button>
            <Button variant="outline-secondary" type="button" onClick={() => setDepositing(null)}>
              إلغاء
            </Button>
          </div>
        </Card>
      )}
      {clearing && (
        <Card title={`تحصيل/صرف الشيك ${clearing.cheque_number} — ${fmtMoney(clearing.amount)}`}>
          <p className="muted">
            {clearing.kind === "RECEIVED" ? "الشريك: " : "المورّد: "}
            {clearing.partner_name ?? "—"} — خصّص المبلغ على فواتير مفتوحة، أو اتركها
            كلها بلا تخصيص ليُسجَّل المبلغ دفعة شريك عامة.
          </p>
          <div className="form-grid">
            <label>
              تاريخ التحصيل/الصرف الفعلي
              <DateInput value={clearDate} onChange={setClearDate} />
            </label>
            <label>
              المبلغ المحصَّل الآن
              <input
                type="number"
                min="0.01"
                step="0.01"
                placeholder={String(clearing.remaining_amount ?? clearing.amount)}
                value={clearAmount}
                onChange={(e) => setClearAmount(e.target.value)}
              />
            </label>
            {clearing.amount_fc && (
              <label>
                سعر صرف التحصيل
                <input
                  type="number"
                  step="0.000001"
                  min="0"
                  value={clearRate}
                  onChange={(e) => setClearRate(e.target.value)}
                />
              </label>
            )}
          </div>
          {clearing.amount_fc && (
            <p className="muted">
              الشيك بعملة أجنبية: {clearing.amount_fc} بعملة الشيك، سُجّل بسعر {clearing.exchange_rate ?? "—"}.
              القيمة الدفترية {fmtMoney(clearing.amount)}. الفرق بين سعر التحصيل وسعر التسجيل يُرحَّل على
              فروق العملة المحققة (4710/5710) لا على البنك.
            </p>
          )}
          <p className="muted">
            اترك «المبلغ المحصَّل الآن» فارغًا لتحصيل المتبقي كله. مبلغ أقل يعني تحصيلًا
            جزئيًا: يُرحَّل قيد الجزء ويبقى الباقي مستحقًا على الشيك بحالة «محصّل جزئيًا».
            التوزيع على الفواتير اختياري وباقيه يبقى على حساب الشريك.
          </p>
          {clearing.related_invoice_id &&
            !(clearInvoices.data ?? []).some((inv) => inv.id === clearing.related_invoice_id) && (
              <p className="muted">
                الفاتورة المربوطة بالشيك ({clearing.related_invoice_number ?? clearing.related_invoice_id}) غير
                مفتوحة الآن — التوزيع أدناه لا يشملها.
              </p>
            )}
          {clearInvoices.loading ? (
            <Loading />
          ) : (clearInvoices.data ?? []).length === 0 ? (
            <EmptyState title="لا توجد فواتير مفتوحة لهذا الشريك — سيُسجَّل التحصيل بلا تخصيص." />
          ) : (
            <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>تخصيص</th>
                  <th>الفاتورة</th>
                  <th className="num">المتبقي</th>
                  <th className="num">المبلغ المخصَّص</th>
                </tr>
              </thead>
              <tbody>
                {(clearInvoices.data ?? []).map((inv) => {
                  const remaining = Number(inv.remaining_amount ?? 0);
                  const alloc = clearAllocs[inv.id] ?? 0;
                  return (
                    <tr key={inv.id}>
                      <td>
                        <input
                          type="checkbox"
                          checked={alloc > 0}
                          onChange={(e) =>
                            setClearAllocs((prev) => ({
                              ...prev,
                              [inv.id]: e.target.checked ? remaining : 0,
                            }))
                          }
                        />
                      </td>
                      <td>{inv.number ?? inv.id}</td>
                      <td className="num">{fmtMoney(remaining)}</td>
                      <td>
                        <input
                          type="number"
                          min="0"
                          step="0.01"
                          max={remaining}
                          value={alloc || ""}
                          onChange={(e) =>
                            setClearAllocs((prev) => ({
                              ...prev,
                              [inv.id]: Number(e.target.value),
                            }))
                          }
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            </div>
          )}
          <p>
            مجموع التخصيصات:{" "}
            <strong>
              {fmtMoney(Object.values(clearAllocs).reduce((s, v) => s + Number(v || 0), 0))}
            </strong>{" "}
            من {fmtMoney(clearing.remaining_amount ?? clearing.amount)}
            {Number(clearing.collected_amount ?? 0) > 0 && (
              <span className="muted">
                {" "}
                (محصَّل سابقًا {fmtMoney(clearing.collected_amount)} من {fmtMoney(clearing.amount)})
              </span>
            )}
          </p>
          <div className="form-actions">
            <Button variant="primary" type="button" disabled={busy} onClick={() => void confirmClear()}>
              {busy ? "جارٍ التحصيل…" : "تأكيد التحصيل/الصرف"}
            </Button>
            <Button variant="outline-secondary" type="button" onClick={() => setClearing(null)}>
              إلغاء
            </Button>
          </div>
        </Card>
      )}

      <Card title="سجل الشيكات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/cheques/new">+ تسجيل شيك</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الشيك أو اسم البنك أو الشريك…"
          statusOptions={[
            { value: "PENDING", label: "بانتظار الاستحقاق" },
            { value: "UNDER_COLLECTION", label: "مودع للتحصيل" },
            { value: "DUE", label: "مستحق" },
            { value: "CLEARED", label: "مصفّى" },
            { value: "BOUNCED", label: "مرتد" },
            { value: "STOPPED", label: "إيقاف صرف" },
            { value: "PARTIAL", label: "محصّل جزئيًا" },
            { value: "CANCELLED", label: "ملغى" },
          ]}
          status={statusFilter}
          onStatusChange={setStatusFilter}
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(cheques.data ?? []).length}
          onClear={() => {
            setSearch("");
            setStatusFilter("");
            setKindFilter("");
            setDueFilter("");
            setDateFrom("");
            setDateTo("");
          }}
        />
        <div className="form-grid">
          <label>
            النوع
            <select value={kindFilter} onChange={(e) => setKindFilter(e.target.value)}>
              <option value="">الكل</option>
              <option value="RECEIVED">وارد</option>
              <option value="ISSUED">صادر</option>
            </select>
          </label>
          <label>
            الاستحقاق
            <select value={dueFilter} onChange={(e) => setDueFilter(e.target.value)}>
              <option value="">الكل</option>
              <option value="today">يستحق اليوم</option>
              <option value="overdue">متأخر</option>
              <option value="soon">تستحق خلال ٧ أيام</option>
            </select>
          </label>
        </div>
        {loadError ? (
          <LoadError error={loadError} onRetry={retryLoad} />
        ) : (cheques.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد شيكات مطابقة للفلاتر." />
        ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rows={cheques.data ?? []}
            rowKey={(c) => c.id}
            renderDetailRow={(c) => (
              <div className="cheque-detail">
                <div>
                  <span className="muted">البنك: </span>
                  {c.bank_name || "—"}
                </div>
                <div>
                  <span className="muted">النوع: </span>
                  {c.kind_display}
                  {c.related_shipment_number ? ` · شحنة ${c.related_shipment_number}` : ""}
                </div>
                <div>
                  <span className="muted">الفواتير: </span>
                  {(c.allocations ?? []).length === 0
                    ? c.related_invoice_id
                      ? `فاتورة #${c.related_invoice_id}`
                      : "بلا فواتير"
                    : (c.allocations ?? [])
                        .map(
                          (a) =>
                            `${a.invoice_number ?? a.id}: ${fmtMoney(Number(a.amount))}`,
                        )
                        .join("، ")}
                </div>
                {Number(c.collected_amount ?? 0) > 0 && (
                  <div className="text-muted" style={{ fontSize: "0.75rem" }}>
                    محصَّل {fmtMoney(c.collected_amount)} · الباقي {fmtMoney(c.remaining_amount ?? "0")}
                  </div>
                )}
                {c.journal_entry ? (
                  <div>
                    <JournalInlineLink
                      number={c.journal_entry_number}
                      onClick={() => setJournalFor(c.journal_entry ?? null)}
                    />
                  </div>
                ) : null}
                {c.reversal_entry_number ? (
                  <div>
                    <Link
                      to={`/accounting/journals?search=${encodeURIComponent(c.reversal_entry_number)}`}
                      title="القيد العكسي في شاشة القيود"
                    >
                      عكسي {c.reversal_entry_number}
                    </Link>
                  </div>
                ) : null}
                {c.stop_date && (
                  <div>
                    <span className="muted">إيقاف </span>
                    {fmtDateDMY(c.stop_date)}
                    {c.stop_presented_date ? ` · قُدّم ${fmtDateDMY(c.stop_presented_date)} ورُدّ` : ""}
                  </div>
                )}
                {Number(c.bounce_fees_total ?? 0) > 0 && (
                  <div className="text-muted" style={{ fontSize: "0.75rem" }}>
                    رسوم ارتداد {fmtMoney(c.bounce_fees_total)}
                  </div>
                )}
                <div className="cheque-detail__dates">{renderChequeDates(c)}</div>
                {c.accounting_warning_ar && <div className="notice-box">{c.accounting_warning_ar}</div>}
                {(c.journal_entries ?? []).length > 0 && (
                  <div className="cheque-detail__entries">
                    <span className="muted">قيود اليومية: </span>
                    {/* كل رقم قيد يفتح قيده بعينه (?open=) — البحث برقم الشيك
                        كان يلمّ أرقامًا متشابهة (CHQ-1 مع CHQ-10). */}
                    {(c.journal_entries ?? []).map((e, index) => (
                      <span key={e.id}>
                        {index > 0 && <span className="muted"> · </span>}
                        <Link to={`/accounting/journals?open=${e.id}`}>{e.number}</Link>
                      </span>
                    ))}
                    <span className="muted">
                      {" "}
                      ({(c.journal_entries ?? [])
                        .map((e) => journalSourceLabel(e.source_type))
                        .filter(Boolean)
                        .join(" · ")})
                    </span>
                  </div>
                )}
              </div>
            )}
            columns={[
              {
                key: "c0",
                header: "الرقم",
                width: "7rem",
                emphasis: "name",
                render: (c) => <Link to={chequeHref(c.id)}>{c.cheque_number}</Link>,
                // بند ٤١: رقم شحنة الاستيراد التي سدّدها الشيك (يُختم
                // تلقائيًا عند تطبيق الدفعة على الشحنة).
              },
              {
                key: "c2",
                header: "الشريك",
                emphasis: "name",
                width: "13rem",
                render: (c) => c.partner_name || "—",
              },
              {
                key: "c-due",
                header: "الاستحقاق",
                text: true,
                width: "6.5rem",
                render: (c) => fmtDateDMY(c.due_date),
              },
              {
                key: "c4",
                header: "المبلغ",
                numeric: true,
                render: (c) => <div>{fmtMoney(c.amount)}</div>,
              },
              {
                key: "c7",
                header: "الحالة",
                text: true,
                width: "8.5rem",
                render: (c) => <ChequeStatusBadge status={c.status} />,
              },
              {
                key: "actions",
                header: "إجراءات",
                width: "3.5rem",
                render: (c) => (
                  <>
  <RowActions
    compact
    primary={
      <>
        {/* الصف نضيف: ظاهر فيه تعديل · تحصيل/صرف فقط، وكل الباقي
            (إلغاء، إيداع، تحصيل جزئي، إيقاف صرف، ارتداد، سحب/عكس، طباعة،
            مرفقات) جوه «…» — وكل تفاصيل الشيك في صف التفاصيل. */}
        {(c.status === "PENDING" || c.status === "DUE" || c.status === "UNDER_COLLECTION") && (
          <Button variant="outline-secondary" size="sm" type="button" disabled={busy || !canEdit} onClick={() => openEdit(c)}>
            تعديل
          </Button>
        )}
        {(c.status === "PENDING" || c.status === "DUE" || c.status === "UNDER_COLLECTION" || c.status === "PARTIAL") && (
          <Button variant="outline-primary" size="sm" type="button" disabled={busy || !canClear} onClick={() => openClear(c)}
          >
            {c.status === "PARTIAL" ? "تحصيل الباقي" : "تحصيل/صرف"}
          </Button>
        )}
      </>
    }
  >
      {(c.status === "PENDING" || c.status === "DUE") && (
        <Button
          variant="outline-danger"
          size="sm"
          type="button"
          disabled={busy || !canBounce}
          onClick={() => runAction(c, "cancel", `إلغاء الشيك ${c.cheque_number}؟`)}
        >
          إلغاء
        </Button>
      )}
      {/* الإيداع يفتح بطاقة فيها تاريخ الإيداع (يبقى في «…» زي #966) — بلا
          قيد محاسبي هنا؛ القيد يقع عند التحصيل. */}
      {(c.status === "PENDING" || c.status === "DUE") && (
        <Button
          variant="outline-primary"
          size="sm"
          type="button"
          disabled={busy || !canEdit}
          onClick={() => {
            setDepositing(c);
            setDepositDate(today);
          }}
        >
          إيداع
        </Button>
      )}
      {c.status === "PENDING" && (
    <Button variant="outline-danger" size="sm" type="button" disabled={busy || !canEdit} onClick={() => void removeCheque(c)}>
      حذف
    </Button>
  )}
  {(c.status === "PENDING" || c.status === "DUE" || c.status === "UNDER_COLLECTION" || c.status === "PARTIAL") &&
        Number(c.remaining_amount ?? c.amount) > 0 && (
          <Button variant="outline-secondary" size="sm" type="button" disabled={busy || !canClear} onClick={() => openClear(c)}>
            تحصيل جزئي
          </Button>
        )}
      {c.kind === "ISSUED" && (c.status === "PENDING" || c.status === "DUE") && (
        <Button variant="outline-danger" size="sm" type="button" disabled={busy || !canBounce} onClick={() => { setStopping(c); setStopReason(""); setStopDate(today); }}>
          إيقاف صرف
        </Button>
      )}
  {/* الطباعة والمرفقات في «…» — نفس مكانها القديم، ومتاحة على الديسكتوب
      والموبايل (كانت في mobileActions فتختفي على الديسكتوب). */}
  <PrintDocumentButton docType="cheque" id={c.id} />
  <Button variant="secondary" size="sm" type="button" onClick={() => setAttachFor(attachFor?.id === c.id ? null : c)}>
    {attachFor?.id === c.id ? "إخفاء" : "مرفقات"}
  </Button>
  {/* «تعديل» ظاهر في الصف، ونموذج التعديل الكامل هو المصدر الوحيد:
      «تعديل سريع» كان ينادي دالة محذوفة (editCheque) فبقى زرارًا ميتًا. */}
  {(c.status === "PENDING" || c.status === "DUE") && (
    <>
      <Button variant="outline-danger" size="sm" type="button" disabled={busy || !canBounce} onClick={() =>
          runAction(
            c,
            "bounce",
            `ارتداد الشيك ${c.cheque_number}؟`,
          )
        }
      >
        ارتداد
      </Button>
    </>
  )}
  {c.status === "STOPPED" && (
    <>
      <Button variant="outline-secondary" size="sm" type="button" disabled={busy || !canBounce} onClick={() => void liftStop(c)}>
        إلغاء الإيقاف
      </Button>
      <Button variant="outline-secondary" size="sm" type="button" disabled={busy || !canClear} onClick={() => void presentAfterStop(c)}>
        تقديم بعد الإيقاف
      </Button>
    </>
  )}
  {c.status === "BOUNCED" && (
    <>
      <Button variant="outline-secondary" size="sm" type="button" disabled={busy || !canBounce} onClick={() => void chargeFee(c)}>
        رسوم ارتداد
      </Button>
      <Button variant="outline-secondary" size="sm" type="button" disabled={busy || !canCreate} onClick={() => void replaceCheque(c)}>
        استبدال
      </Button>
    </>
  )}
  {c.status === "UNDER_COLLECTION" && (
    <>
      <Button variant="outline-danger" size="sm" type="button" disabled={busy || !canBounce} onClick={() =>
          runAction(
            c,
            "bounce",
            `ارتداد الشيك المودع ${c.cheque_number}؟ لم يُرحَّل شيء بعد فلا قيد عكس.`,
          )
        }
      >
        ارتداد
      </Button>
      <Button variant="outline-secondary" size="sm" type="button" disabled={busy || !canCreate} onClick={() =>
          runAction(
            c,
            "cancel",
            `سحب/إلغاء الشيك المودع ${c.cheque_number} من البنك؟`,
          )
        }
      >
        سحب/إلغاء
      </Button>
    </>
  )}
  {(c.status === "UNDER_COLLECTION" ||
    c.status === "CANCELLED" ||
    // المرتد بعد تحصيل له قيد عكس: مساره عكس الارتداد لا عكس الإجراء.
    (c.status === "BOUNCED" && !c.reversal_entry_number)) && (
    <Button variant="outline-secondary" size="sm" type="button" disabled={busy || !canBounce} onClick={() =>
        runAction(
          c,
          "revert_action",
          `عكس إجراء الشيك ${c.cheque_number}؟ يرجّعه لحالته السابقة (انتظار الاستحقاق) بلا قيد محاسبي، بسبب مكتوب.`,
        )
      }
    >
      عكس الإجراء
    </Button>
  )}
  {c.status === "CLEARED" && (
    <>
    <Button variant="outline-danger" size="sm" type="button" disabled={busy || !canBounce} onClick={() =>
        runAction(
          c,
          "bounce",
          `ارتداد الشيك المحصَّل ${c.cheque_number}؟ سيُعكَس قيد التحصيل ويعود المستحق كما كان.`,
        )
      }
    >
      ارتداد
    </Button>
      <Button variant="outline-secondary" size="sm" type="button" disabled={busy || !canBounce} onClick={() =>
          runAction(
            c,
            "reverse_clearance",
            `عكس تحصيل الشيك ${c.cheque_number} لتصحيح خطأ؟ سيُعكَس القيد وتعود الذمة والأعمار كما كانت، والشيك لا يُسجَّل مرتدًا.`,
          )
        }
      >
        عكس التحصيل
      </Button>
    </>
  )}
  </RowActions>
                  </>
                ),
              },
            ]}
          />
        )}
      </Card>
      {journalFor && (
        <JournalEntryCard
          entryId={journalFor}
          title="قيد الشيك"
          onClose={() => setJournalFor(null)}
        />
      )}
      {attachFor && (
        <AttachmentsCard
          model="cheques.cheque"
          objectId={attachFor.id}
          title={`مرفقات الشيك ${attachFor.cheque_number}`}
        />
      )}
        </>
      )}
    </div>
  );
}
