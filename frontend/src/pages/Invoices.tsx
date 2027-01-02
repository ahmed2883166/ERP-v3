import { Fragment, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { DocumentChatter } from "../components/DocumentChatter";
import { availableByProduct, stockWarning } from "../invoiceStock";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPostNoBody,
  apiPut,
  companyIdOf,
  costCentersApi,
  fmtMoney,
  resolveLinePricing,
  type Branch,
  type CostCenter,
  type Invoice,
  type InvoiceLine,
  type Partner,
  type PaymentTerm,
  type PriceList,
  type ResolvedLinePricing,
  type Product,
  type ProductBatch,
  type ProductUnit,
  type TreasuryAccount,
  type WarehouseOption,
} from "../api";
import { useCompanyModule } from "../hooks/useCompanyModule";
import { useAuth } from "../auth";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { usePermissions } from "../permissions";
import { AttachmentsCard } from "../components/Attachments";
import {
  Card,
  DataTable,
  ErrorBox,
  Loading,
  Notice,
  PageHeader,
  PaymentStatusBadge,
  useLoad, CreateLink } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { PrintPreview, type PrintDocument } from "../components/PrintPreview";
import { ReportExport } from "../components/ReportExport";
import {
  AdjustmentItemsCard,
  AdjustmentSelection,
  useAdjustmentSelection,
} from "../components/InvoiceAdjustments";
import { ageDaysAr, daysSince, fmtDateDMY, fmtDateTimeDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { today } from "./commercial";
import { PAYMENT_METHOD_AR, labelOf } from "../labels";
import { Button, IconButton } from "../components/Button";
import { RowActions } from "../components/RowActions";
import { EmptyState } from "../components/EmptyState";
import { DocumentTable } from "../components/DocumentTable";
import { rowLinkProps } from "../components/DocumentView";
import { previewSalesInvoiceTotals } from "../invoiceTotals";
import { InvoiceTabPanel, InvoiceTabs, type InvoiceTabKey } from "../components/InvoiceTabs";
import { JournalEntryCard } from "../components/JournalEntryCard";
import { InvoiceTotalsBar } from "../components/InvoiceTotalsBar";
import { ProductCardLink, ProductThumb } from "../components/ProductCard";
import { BarcodeLineInput } from "../components/BarcodeLineInput";
import { SearchSelect } from "../components/SearchSelect";
import { ShortcutsHelp } from "../components/ShortcutsHelp";
import { focusField, useInvoiceKeyboard } from "../invoiceKeyboard";

interface DraftLine {
  product: string;
  /** الوحدة التي أُدخل بها السطر (id) — فارغة = الوحدة الأساسية للصنف. */
  unit: string;
  quantity: number;
  price: number;
  /** خصم السطر من قائمة الأسعار (خصم البند + شريحة الكمية) — يقلّل الإيراد وأساس الضريبة. */
  discount_amount?: number;
  batch: string;
  serial_numbers: string;
  /** السعر عدّله المستخدم بيده — لا يُعاد حلّه من الكتالوج عند تغيير العميل. */
  price_manual?: boolean;
  /** سعر قائمة الأسعار المحلول لهذا السطر — أساس فرق السعر اليدوي (LM-001). */
  list_price?: number;
}

const PAYMENT_METHODS = [
  { value: "CASH", label: "نقدي" },
  { value: "BANK", label: "تحويل بنكي" },
  { value: "CREDIT", label: "آجل" },
];

const STATUS_LABELS: Record<string, string> = {
  DRAFT: "مسودة",
  PENDING_APPROVAL: "بانتظار الاعتماد",
  APPROVED: "معتمدة",
  REJECTED: "مرفوضة",
  POSTED: "مرحّلة",
  REVERSED: "معكوسة",
};

const STATUS_BADGE: Record<string, { background: string; color: string; border?: string }> = {
  DRAFT: { background: "var(--surface-muted)", color: "var(--muted)" },
  PENDING_APPROVAL: {
    background: "var(--warning-soft)",
    color: "var(--warning)",
  },
  APPROVED: { background: "var(--success-soft)", color: "var(--success)" },
  REJECTED: { background: "var(--danger-soft)", color: "var(--danger)" },
  POSTED: { background: "var(--accent-soft)", color: "var(--accent-strong)" },
  // أحمر فاتح بحدود متقطّعة: متميّز عن «مسودة» (رمادي) وعن «مرفوضة» (أحمر
  // مصمت) — الفاتورة المعكوسة كانت تُقرأ مسودة فتبان كأنها اختفت.
  REVERSED: { background: "var(--danger-soft)", color: "var(--danger)", border: "1px dashed var(--danger)" },
};

/**
 * سطر الفاتورة على شاشة ضيقة (≤١٢٠٠px): خانة «باركود / كود» ما بتسعش جنب قائمة
 * الصنف داخل خلية واحدة — كانت تاخد عرض الخلية فيفضل الاختيار نحو ٤٠px ويبان
 * «ص» بس. فتنزل صف تفاصيل تحت السطر (نفس معيار الجداول: الأعمدة الزايدة تنزل
 * سطر تفاصيل بدل ضغط أو تمرير أفقي)، والصنف ياخد عرض الخلية كامل.
 * بلا matchMedia (jsdom في التستات) القيمة false = الوضع الواسع زي ما هو.
 */
function useNarrowLines(): boolean {
  const query = "(max-width: 1200px)";
  const [narrow, setNarrow] = useState(
    () => typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia(query).matches
      : false,
  );
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia(query);
    const onChange = () => setNarrow(mq.matches);
    onChange();
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, []);
  return narrow;
}

export default function InvoicesPage() {
  const narrowLines = useNarrowLines();
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canEdit = hasPerm("retail:edit");
  const canApprove = hasPerm("retail:approve");
  const canPost = hasPerm("retail:post");
  const canReverse = hasPerm("retail:reverse");
  const canDelete = hasPerm("retail:delete");
  const canView = hasPerm("retail:view");
  const showActions = canView || canCreate || canPost || canReverse || canEdit || canApprove || canDelete;
  const companyId = companyIdOf(user);
  // ثلاث شاشات: /retail/invoices القائمة، /retail/invoices/new الفورم،
  // و/retail/invoices/:id/edit تعديل مسودة — نفس الفورم بقيم المستند المحمّلة.
  const isNewRoute = Boolean(useMatch("/retail/invoices/new"));
  const editId = useMatch("/retail/invoices/:id/edit")?.params.id;
  const editing = Boolean(editId);
  const isNew = isNewRoute || editing;
  const navigate = useNavigate();
  const [formError, setFormError] = useState<string | null>(null);
  // بلوك «بنود إضافات وخصومات» يبدأ مطويًا: حسابات الدليل كلها كانت
  // تظهر تحت الفاتورة مباشرة وتشتت عن بنود البيع.
  const [showAdjustments, setShowAdjustments] = useState(false);
  const [rowError, setRowError] = useState<string | null>(null);
  const [selfApprovalBlocked, setSelfApprovalBlocked] = useState(false);
  // أقدم تاريخ مسموح لفاتورة البيع: آخر فاتورة مُرقَّمة — تنبيه تحت خانة التاريخ قبل الحفظ.
  const lastInvoice = useLoad<{ last_date: string | null }>(
    () => apiGet<{ last_date: string | null }>("/core/last-numbered-date/?kind=sales_invoice"),
    [companyId],
  );
  const minInvoiceDate = lastInvoice.data?.last_date ?? "";
  // تحذير من الخادم: تم الإجراء لكن حجز أمر البيع لم يُحرَّر (مصدر الكمية غير مثبت).
  const [reservationWarning, setReservationWarning] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // اختصارات الكيبورد: النموذج نفسه هو جذر التركيز، والمساعدة نافذة فوقه.
  const formRef = useRef<HTMLFormElement | null>(null);
  const [helpOpen, setHelpOpen] = useState(false);
  // تاب شاشة الفاتورة: «البنود» مفتوح افتراضيًا (نفس الشكل الحالي)،
  // و«بيانات إضافية» و«القيود المحاسبية» بيفتحهم المستخدم.
  const [tab, setTab] = useState<InvoiceTabKey>("lines");
  // F9 يحفظ ويرحّل: الترحيل يجري بعد نجاح الحفظ فقط، وفشله يُبقي المسودة.
  const postAfterSave = useRef(false);
  // حذف مسودة الفاتورة من القائمة (المسودة وحدها؛ ما بعدها يُعكس).
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  // «إخفاء المعكوس» افتراضيًا (طلب أحمد ٢٨/١٢): القوايم تبقى نضيفة،
  // والمستخدم يظهر المعكوس لما يحتاجه بدل ما يلاقيه مخلوطًا بالشغّال.
  const [hideReversed, setHideReversed] = useState(true);
  const isReversedRow = (value?: string | null) => String(value ?? "").toUpperCase() === "REVERSED";
  // بطاقة «فواتير متأخرة» في لوحة التحكم تفتح القائمة على المتأخر وحده.
  const [dueFilter, setDueFilter] = useState(
    () => new URLSearchParams(window.location.search).get("due") || "",
  );
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [pendingRequested, setPendingOnly] = useState(false);
  const pendingOnly = canApprove && pendingRequested;
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [rejectReason, setRejectReason] = useState("");
  // ورقة الفاتورة تُبنى في الخادم (ترويسة + بنود + إجماليات + المبلغ
  // بالحروف + رمز QR للفاتورة الإلكترونية) — لا نسخة محلية من البيانات.
  const [printSheet, setPrintSheet] = useState<PrintDocument | null>(null);

  const openPrintSheet = async (inv: Invoice) => {
    setPrintError(null);
    try {
      const query = companyId ? `?company=${companyId}` : "";
      setPrintSheet(
        await apiGet<PrintDocument>(
          `/printing/documents/sales_invoice/${inv.id}/${query}`,
        ),
      );
    } catch (err) {
      setPrintError(
        err instanceof Error ? err.message : "تعذّر تجهيز ورقة الفاتورة",
      );
    }
  };
  const [printError, setPrintError] = useState<string | null>(null);
  // فاتورة رفض ترحيلها لتجاوز حد الائتمان — يظهر زر التجاوز الصريح.
  const [overLimitId, setOverLimitId] = useState<number | null>(null);
  // ترحيل من مخزن محدد: نافذة اختيار المخزن بدل الصرف من الافتراضي حتمًا.
  const [postFor, setPostFor] = useState<Invoice | null>(null);
  const [postWarehouse, setPostWarehouse] = useState("");
  const [posting, setPosting] = useState(false);
  const warehouses = useLoad<WarehouseOption[]>(
    () => apiGet<WarehouseOption[]>(`/warehouses/warehouses/?company=${companyId}`),
    [companyId],
  );

  // رقم الفاتورة: خانة ظاهرة في الترويسة من أول لحظة (قرار ١٨/١٢).
  // فارغة = الرقم التلقائي عند الترحيل؛ مكتوبة = تُفحص عند الترحيل وترفض
  // لو مكررة. الكتابة اليدوية لمن يملك صلاحية الترحيل.
  const [manualNumber, setManualNumber] = useState("");
  // تاريخ الفاتورة: ظاهر بقيمة اليوم وقابل للتعديل (كان غير موجود
  // والشاشة تُرفض لأن الخادم يطلب invoice_date).
  const [invoiceDate, setInvoiceDate] = useState(today());
  // تاريخ الاستحقاق: فارغ = يحدده الخادم من شروط دفع العميل.
  const [dueDate, setDueDate] = useState("");
  const [customer, setCustomer] = useState("");
  // خصم واحد للفاتورة: نسبة أو مبلغ، في سطر داخل جدول البنود (قرار ٢٦/١٢).
  // يُخصم من الإجمالي قبل الضريبة بنفس معادلة previewSalesInvoiceTotals
  // والخادم، ومش بند مخزون (لا كمية ولا تكلفة).
  const [discountMode, setDiscountMode] = useState<"PERCENT" | "AMOUNT">("PERCENT");
  const [discountValue, setDiscountValue] = useState("0");
  const [discountEdited, setDiscountEdited] = useState(false);
  // ملاحظات حرة على المستند — الخادم يقبلها، والشاشة كانت بلا خانة لها.
  const [notes, setNotes] = useState("");
  // شروط مكتوبة للعميل + مرجع أمر شرائه (PO) + البائع المسؤول —
  // إضافات شكل الدفعة الرابعة المقبولة، تُحفظ على المستند نفسه.
  const [terms, setTerms] = useState("");
  const [poReference, setPoReference] = useState("");
  const [salesman, setSalesman] = useState("");
  // نسبة عمولة المندوب: فارغة = تُؤخذ النسبة المضبوطة للمندوب من إعداداته،
  // وصفر = بلا عمولة على هذه الفاتورة.
  const [commissionRate, setCommissionRate] = useState("");
  // تاريخ الاستحقاق عدّله المستخدم بيده — لا يُعاد حسابه من شرط العميل.
  const [dueEdited, setDueEdited] = useState(false);
  // شاشة الإنشاء تبدأ بالفرع النشط من الترويسة (كانت «— اختر الفرع —»
  // فالمستخدم يختار فرعًا كل مرة، وقد يحفظ على غير الفرع الذي يعمل عليه).
  const [branch, setBranch] = useDefaultBranch();
  // الافتراضي آجل: فاتورة بلا اختيار صريح ليست تحصيلًا نقديًا. «نقدي»
  // افتراضًا كان يحوّل كل مسودة تُرحَّل إلى فاتورة مسددة بدفعة كاملة.
  const [paymentMethod, setPaymentMethod] = useState("CREDIT");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [currency, setCurrency] = useState("");
  const [whtRate, setWhtRate] = useState("");
  // قائمة أسعار (الحزمة ب): السعر يُحلّ منها عند اختيار المنتج.
  const [priceList, setPriceList] = useState("");
  // مركز التكلفة (بند ٨٧): اختياري في الفاتورة، والخادم يفرضه إذا كانت
  // الشركة تعمل بمراكز تكلفة إلزامية — فالحقل لازم يكون في الشاشة.
  const [costCenter, setCostCenter] = useState("");
  // مخزن الصرف: اختياري — بلا اختيار يُصرف من المخزن الافتراضي للفرع.
  const [warehouse, setWarehouse] = useState("");
  const [lines, setLines] = useState<DraftLine[]>([
    { product: "", unit: "", quantity: 1, price: 0, batch: "", serial_numbers: "" },
  ]);
  // وضع التعديل: المسودة تُحمَّل في الفورم نفسه، وغير المسودة لا تُفتح للتعديل.
  const [editLoading, setEditLoading] = useState(false);
  useEffect(() => {
    if (!editId) return;
    let cancelled = false;
    setEditLoading(true);
    apiGet<Invoice>(`/retail/invoices/${editId}/?company=${companyId}`)
      .then((doc) => {
        if (cancelled) return;
        if (doc.status && !["DRAFT", "REJECTED"].includes(doc.status)) {
          setFormError(
            "هذه الفاتورة ليست مسودة — لا تُعدَّل. تصحيحها بعكس بقيد ثم فاتورة جديدة.",
          );
          return;
        }
        setManualNumber(doc.number ?? "");
        setInvoiceDate(doc.invoice_date);
        setDueDate(doc.due_date ?? "");
        // تاريخ الاستحقاق المحفوظ لا يُعاد حسابه من شرط العميل.
        setDueEdited(true);
        discountFromDocument.current = true;
        setCustomer(doc.customer ? String(doc.customer) : "");
        setBranch(doc.branch ? String(doc.branch) : "");
        setPaymentMethod(doc.payment_method ?? "CREDIT");
        setTreasuryAccount(doc.treasury_account ? String(doc.treasury_account) : "");
        setCurrency(doc.currency ? String(doc.currency) : "");
        setWhtRate(Number(doc.wht_rate ?? 0) ? String(Number(doc.wht_rate)) : "");
        setPriceList(doc.price_list ? String(doc.price_list) : "");
        setWarehouse(doc.warehouse ? String(doc.warehouse) : "");
        setSalesman(doc.salesman ? String(doc.salesman) : "");
        setNotes(doc.notes ?? "");
        setTerms(doc.terms ?? "");
        setPoReference(doc.po_reference ?? "");
        setCommissionRate(Number(doc.commission_rate ?? 0) ? String(Number(doc.commission_rate)) : "");
        // المستند المحفوظ يحمل مبلغ الخصم وحده (لا نوعه): يُعرض كمبلغ.
        const savedDiscount = Number(doc.discount_total ?? 0);
        setDiscountMode("AMOUNT");
        setDiscountValue(String(savedDiscount));
        setDiscountEdited(savedDiscount > 0);
        setLines(
          (doc.lines ?? []).map((line) => ({
            product: String(line.product),
            unit: line.unit ? String(line.unit) : "",
            quantity: Number(line.quantity),
            price: Number(line.unit_price ?? 0),
            discount_amount: Number(line.discount_amount ?? 0),
            batch: line.batch ? String(line.batch) : "",
            serial_numbers: (line.serial_numbers ?? []).join(" "),
            price_manual: true,
          })),
        );
      })
      .catch((err) =>
        setFormError(err instanceof Error ? err.message : "تعذّر تحميل الفاتورة للتعديل"),
      )
      .finally(() => {
        if (!cancelled) setEditLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // يُحمَّل مرة واحدة لكل فاتورة/شركة.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editId, companyId]);

  // رابط القائمة مع فلاتر البحث/الحالة/التاريخ — في وضع «بانتظار اعتمادي» لا يُرسَل ?status=.
  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (!pendingOnly && status) q.set("status", status);
    if (dueFilter) q.set("due", dueFilter);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    return pendingOnly
      ? `/retail/invoices/pending-approval/?${q.toString()}`
      : `/retail/invoices/?${q.toString()}`;
  };
  const invoices = useLoad<Invoice[]>(
    () => apiGet<Invoice[]>(listUrl()),
    [companyId, pendingOnly, debouncedSearch, status, dueFilter, dateFrom, dateTo],
  );
  const customers = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/customers/?company=${companyId}`),
    [companyId],
  );
  const products = useLoad<Product[]>(
    () => apiGet<Product[]>(`/retail/products/?company=${companyId}`),
    [companyId],
  );
  // وحدات الأصناف: الوحدة الأساسية تُختار تلقائيًا أول ما يُختار الصنف،
  // والبديلة (كرتونة…) تُظهر سعرها وتُحوَّل كميتها للأساس في المخزون.
  const productUnits = useLoad<ProductUnit[]>(
    () => apiGet<ProductUnit[]>(`/retail/product-units/?company=${companyId}`),
    [companyId],
  );
  // أرصدة الفرع لكل صنف — تحذير فوري وقت كتابة السطر بدل انتظار
  // رفض الترحيل بعد إدخال الفاتورة كلها. التحذير لا يمنع الحفظ.
  // إعداد الشركة: هل فاتورة البيع تحتاج إرسال/اعتماد قبل الترحيل؟
  // الافتراضي في الخادم: لا (مسودة ← ترحيل)، والشركة تفتح الرقابة بإعدادها.
  const companySettings = useLoad<{ sales_invoice_approval_required?: boolean }>(
    () => apiGet(`/core/companies/${companyId}/`),
    [companyId],
  );
  const approvalRequired = companySettings.data?.sales_invoice_approval_required === true;
  const stockRows = useLoad<{ product: number; quantity: string | number; warehouse?: number | null }[]>(
    () =>
      apiGet<{ product: number; quantity: string | number; warehouse?: number | null }[]>(
        `/retail/stock/?company=${companyId}`,
      ),
    [companyId],
  );
  // المتاح لكل سطر: رصيد مخزن الصرف المختار وحده إن حُدّد، وإلا
  // مجموع مخازن الفرع — الرقم الذي سيُصرف منه فعليًا عند الترحيل.
  const stockAvailable = useMemo(
    () =>
      availableByProduct(
        (stockRows.data ?? []).filter(
          (row) => !warehouse || String(row.warehouse ?? "") === warehouse,
        ),
      ),
    [stockRows.data, warehouse],
  );
  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  // بند ٧/٤: الخادم يرفض الفرع لغير حامل core:branch_all (يبقى على فرعه)،
  // فالقائمة لا تعرض فرعًا ممنوعًا يُرفض عند الحفظ.
  const branchAll = hasPerm("core:branch_all");
  const allowedBranches = useMemo(() => {
    const list = branches.data ?? [];
    if (branchAll) return list;
    const own = user?.branch;
    if (own == null) return list;
    return list.filter((b) => String(b.id) === String(own));
  }, [branches.data, branchAll, user?.branch]);
  const treasury = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );
  const currencies = useLoad<{
    base_currency: { id: number; code: string; name_ar: string };
    currencies: { id: number; code: string; name_ar: string }[];
  }>(
    () =>
      apiGet<{
        base_currency: { id: number; code: string; name_ar: string };
        currencies: { id: number; code: string; name_ar: string }[];
      }>(`/currency/list/?company=${companyId}`),
    [companyId],
  );
  const exchangeRates = useLoad<{
    id: number;
    currency: number;
    rate_date: string;
    rate: string;
  }[]>(
    () => apiGet(`/currency/rates/?company=${companyId}`),
    [companyId],
  );
  const paymentTerms = useLoad<PaymentTerm[]>(
    () =>
      apiGet<PaymentTerm[]>(`/partners/payment-terms/?company=${companyId}`),
    [companyId],
  );
  const priceListsActive = useCompanyModule(companyId, "price_lists");
  const priceLists = useLoad<PriceList[]>(
    () =>
      priceListsActive ? apiGet<PriceList[]>(
        `/price_lists/price-lists/?company=${companyId}&kind=SALE`,
      ) : Promise.resolve([]),
    [priceListsActive, companyId],
  );
  const costCenters = useLoad<CostCenter[]>(
    () => costCentersApi.list(companyId ?? 0),
    [companyId],
  );
  const batches = useLoad<ProductBatch[]>(
    () => apiGet<ProductBatch[]>(`/retail/batches/?company=${companyId}`),
    [companyId],
  );
  const salesmen = useLoad<{ id: number; name: string }[]>(
    () => apiGet<{ id: number; name: string }[]>(`/retail/invoices/salesmen/?company=${companyId}`),
    [companyId],
  );
  // الرقم التالي المتوقع للعرض في الترويسة من أول لحظة — لا يُحجز:
  // الرقم الفعلي يُمنح عند الترحيل (المسودة بلا رقم بقرار المالك).
  const nextNumber = useLoad<{ next_number: string }>(
    () => apiGet<{ next_number: string }>(`/retail/invoices/next-number/?company=${companyId}`),
    [companyId],
  );
  const adjustmentSelection = useAdjustmentSelection(
    "/retail/invoice-adjustment-items/",
    companyId,
    "customer",
    customer,
  );
  const selectedCustomer = (customers.data ?? []).find(
    (c) => String(c.id) === customer,
  );
  const selectedTerm = (paymentTerms.data ?? []).find(
    (t) => t.id === selectedCustomer?.payment_term,
  );
  // في وضع التعديل يأتي الخصم من المستند نفسه لا من بيانات العميل.
  const discountFromDocument = useRef(false);
  useEffect(() => {
    if (discountFromDocument.current) {
      discountFromDocument.current = false;
      return;
    }
    // خصم العميل الافتراضي يملأ الخانة الوحيدة: النسبة أولًا وإلا المبلغ.
    const defaultPercent = Number(selectedCustomer?.discount_percent ?? 0);
    const defaultFixed = Number(selectedCustomer?.discount_fixed ?? 0);
    setDiscountMode(defaultPercent > 0 ? "PERCENT" : "AMOUNT");
    setDiscountValue(String(defaultPercent > 0 ? defaultPercent : defaultFixed));
    setDiscountEdited(false);
  }, [selectedCustomer?.id]);
  // هيدر افتراضياته ممتلئة لا فارغة: المخزن الافتراضي للفرع، أول حساب
  // خزينة يناسب طريقة الدفع، قائمة الأسعار الافتراضية، والبائع هو
  // المستخدم الحالي — كلها قابلة للتغيير ولا تُفرض على اختيار صريح.
  useEffect(() => {
    if (!warehouse && warehouses.data?.length) {
      const fallback =
        warehouses.data.find((w) => w.is_default && (!branch || String(w.branch ?? "") === branch)) ??
        warehouses.data.find((w) => w.is_default) ??
        warehouses.data[0];
      if (fallback) setWarehouse(String(fallback.id));
    }
  }, [warehouses.data, warehouse, branch]);
  useEffect(() => {
    if (!priceList && priceLists.data?.length) {
      const fallback = priceLists.data.find((pl) => pl.is_default);
      if (fallback) setPriceList(String(fallback.id));
    }
  }, [priceLists.data, priceList]);
  useEffect(() => {
    if (!salesman && salesmen.data?.length && user?.id) {
      if (salesmen.data.some((row) => row.id === user.id)) setSalesman(String(user.id));
    }
  }, [salesmen.data, salesman, user?.id]);
  useEffect(() => {
    if (dueEdited) return;
    if (selectedTerm && invoiceDate) {
      const due = new Date(`${invoiceDate}T00:00:00`);
      due.setDate(due.getDate() + Number(selectedTerm.days || 0));
      setDueDate(due.toISOString().slice(0, 10));
    } else if (!selectedCustomer) {
      setDueDate("");
    }
    // يُحسب عند اختيار العميل/تغيّر التاريخ فقط ما لم يعدّله المستخدم.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedCustomer?.id, selectedTerm?.days, invoiceDate, dueEdited]);

  // الخصم الواحد يُترجم إلى حقلي المعاينة نفسيهما (نسبة أو مبلغ) حتى تبقى
  // المعادلة واحدة: دالة previewSalesInvoiceTotals نفسها.
  const discountPreviewCustomer = useMemo(
    () => ({
      discount_percent: discountMode === "PERCENT" ? discountValue : 0,
      discount_fixed: discountMode === "AMOUNT" ? discountValue : 0,
    }),
    [discountMode, discountValue],
  );

  const invoiceExchangeRate = useMemo(() => {
    if (!currency) return 1;
    const targetCurrency = Number(currency);
    const rate = (exchangeRates.data ?? [])
      .filter((row) => row.currency === targetCurrency && row.rate_date <= invoiceDate)
      .sort((a, b) => b.rate_date.localeCompare(a.rate_date) || b.id - a.id)[0];
    const value = Number(rate?.rate);
    return Number.isFinite(value) && value > 0 ? value : null;
  }, [currency, exchangeRates.data, invoiceDate]);
  const totalsPreview = useMemo(
    () =>
      previewSalesInvoiceTotals({
        lines,
        products: products.data ?? [],
        customer: discountPreviewCustomer,
        adjustments: adjustmentSelection.items,
        selectedAdjustments: adjustmentSelection.selected,
        exchangeRate: invoiceExchangeRate,
      }),
    [
      lines,
      products.data,
      discountPreviewCustomer,
      adjustmentSelection.items,
      adjustmentSelection.selected,
      invoiceExchangeRate,
    ],
  );

  // — اختصارات لوحة المفاتيح والباركود —
  const addEmptyLine = () =>
    setLines((prev) => [
      ...prev,
      { product: "", unit: "", quantity: 1, price: 0, batch: "", serial_numbers: "" },
    ]);

  const pickScannedProduct = async (code: string) => {
    if (!companyId) return;
    try {
      const byBarcode = await apiGet<Product[]>(
        `/retail/products/?company=${companyId}&barcode=${encodeURIComponent(code)}`,
      );
      let product = (byBarcode ?? [])[0];
      if (!product) {
        const bySearch = await apiGet<Product[]>(
          `/retail/products/?company=${companyId}&search=${encodeURIComponent(code)}`,
        );
        product = (bySearch ?? [])[0];
      }
      if (!product) {
        setFormError(`لا يوجد صنف بالباركود أو الكود «${code}».`);
        return;
      }
      setFormError(null);
      // أول سطر فارغ إن وُجد، وإلا سطر جديد — الباركود يضيف سطرًا فورًا.
      let target = -1;
      setLines((prev) => {
        const emptyIndex = prev.findIndex((row) => !row.product);
        target = emptyIndex >= 0 ? emptyIndex : prev.length;
        const base =
          emptyIndex >= 0
            ? prev
            : [...prev, { product: "", unit: "", quantity: 1, price: 0, batch: "", serial_numbers: "" }];
        return base.map((row, idx) =>
          idx === target
            ? {
                product: String(product.id),
                unit: product.base_unit ? String(product.base_unit) : "",
                quantity: 1,
                price: Number(product.sale_price ?? 0),
                batch: "",
                serial_numbers: "",
                price_manual: false,
              }
            : row,
        );
      });
      if (product.base_unit || customer || priceList) {
        const pricing = await resolveLinePrice(String(product.id), 1);
        setLine(target, pricingPatch(pricing, Number(product.sale_price ?? 0)));
      }
      window.requestAnimationFrame(() => {
        focusField("barcode", target + 1) || focusField("product", target + 1);
      });
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر قراءة الباركود");
    }
  };

  useInvoiceKeyboard({
    lineCount: lines.length,
    suspended: helpOpen,
    onHelp: () => setHelpOpen(true),
    onAddLine: addEmptyLine,
    onSave: () => {
      postAfterSave.current = true;
      formRef.current?.requestSubmit();
    },
    onClearLine: (index) =>
      setLines((prev) =>
        prev.map((row, idx) =>
          idx === index
            ? { product: "", unit: "", quantity: 1, price: 0, batch: "", serial_numbers: "" }
            : row,
        ),
      ),
    onDeleteLine: (index) =>
      setLines((prev) => (prev.length === 1 ? prev : prev.filter((_, idx) => idx !== index))),
    onQuantityStep: (index, delta) =>
      setLines((prev) =>
        prev.map((row, idx) =>
          idx === index
            ? { ...row, quantity: Math.max(0, Number(row.quantity || 0) + delta) }
            : row,
        ),
      ),
    onBarcode: (code) => void pickScannedProduct(code),
  });

  const setLine = (i: number, patch: Partial<DraftLine>) =>
    setLines((prev) =>
      prev.map((l, idx) => (idx === i ? { ...l, ...patch } : l)),
    );

  // سعر البند من الخادم بنفس قاعدة الترحيل (قائمة صريحة ← قائمة العميل ←
  // الافتراضية ← سعر المنتج). الواجهة لا تخمّن السعر من سعر المنتج وحده،
  // وإلا اختلف المعروض عن السعر الخاص بالعميل (INV-01).
  const resolveLinePrice = async (
    productId: string,
    quantity?: number,
  ): Promise<ResolvedLinePricing | null> => {
    try {
      return await resolveLinePricing(
        "SALE",
        productId,
        priceList,
        customer ? { id: customer, kind: "customer" } : undefined,
        quantity,
        // تاريخ الفاتورة: فاتورة بتاريخ سابق تأخذ قائمة/شريحة تاريخها.
        invoiceDate,
      );
    } catch {
      return null;
    }
  };

  // السعر والخصم معًا من القائمة: الخصم جزء من سعر القائمة لا قرار يدوي.
  const pricingPatch = (pricing: ResolvedLinePricing | null, fallbackPrice: number) => ({
    price: pricing?.price ?? fallbackPrice,
    discount_amount: pricing?.discount_amount ?? 0,
    // سعر القائمة يُحفظ مع السعر: فرق التعديل اليدوي يحتاج سببًا إلزاميًا.
    list_price: pricing?.price ?? fallbackPrice,
  });

  const catalogPrice = (productId: string): number => {
    const p = (products.data ?? []).find((x) => String(x.id) === productId);
    return p ? Number(p.sale_price) : 0;
  };

  // وحدات الصنف المعروضة في السطر: الأساسية ثم البديلة.
  const unitOptionsFor = (productId: string) => {
    const product = (products.data ?? []).find((p) => String(p.id) === productId);
    if (!product) return [] as { id: number; name: string; factor: number }[];
    const options: { id: number; name: string; factor: number }[] = [];
    if (product.base_unit) {
      options.push({ id: product.base_unit, name: product.base_unit_name ?? product.unit ?? "", factor: 1 });
    }
    for (const row of (productUnits.data ?? []).filter((r) => r.product === product.id && r.is_active !== false)) {
      options.push({ id: row.unit, name: row.unit_name ?? String(row.unit), factor: Number(row.factor) });
    }
    return options;
  };

  // سعر الوحدة: سعرها الخاص إن حُدِّد، وإلا سعر الأساس × المعامل.
  const priceForUnit = (productId: string, unitId: string): number | null => {
    if (!unitId) return null;
    const product = (products.data ?? []).find((p) => String(p.id) === productId);
    if (!product) return null;
    const row = (productUnits.data ?? []).find((r) => r.product === product.id && r.unit === Number(unitId));
    if (!row) return Number(product.sale_price ?? 0);
    if (row.sale_price != null && row.sale_price !== "") return Number(row.sale_price);
    return Number(((Number(product.sale_price ?? 0) * Number(row.factor)) || 0).toFixed(2));
  };

  const pickProduct = async (i: number, productId: string) => {
    const base = catalogPrice(productId);
    const pricing = productId ? await resolveLinePrice(productId, lines[i]?.quantity) : null;
    // الوحدة الأساسية تُملأ أوتوماتيك مع السعر — والبديلة يغيّرها المستخدم.
    const baseUnit = (products.data ?? []).find((p) => String(p.id) === productId)?.base_unit;
    setLine(i, {
      product: productId,
      unit: baseUnit ? String(baseUnit) : "",
      ...pricingPatch(pricing, base),
      batch: "",
      serial_numbers: "",
      price_manual: false,
    });
  };

  // تغيير العميل أو قائمة الأسعار يغيّر السعر المحلول: تُحلّ البنود غير
  // المعدّلة يدويًا من جديد، ويبقى ما كتبه المستخدم بيده كما هو.
  useEffect(() => {
    const targets = lines
      .map((l, i) => ({ l, i }))
      .filter(({ l }) => l.product && !l.price_manual);
    if (targets.length === 0) return;
    let cancelled = false;
    void (async () => {
      // الشريحة تخص (منتج، كمية): تُحلّ لكل سطر بكميته. خريطة واحدة لكل
      // منتج كانت تعطي سطرين لنفس المنتج سعر شريحة آخر سطر معًا.
      const prices = await Promise.all(
        targets.map(async ({ l, i }) => ({
          i,
          patch: pricingPatch(await resolveLinePrice(l.product, l.quantity), catalogPrice(l.product)),
        })),
      );
      if (cancelled) return;
      const byIndex = new Map(prices.map((x) => [x.i, x.patch]));
      setLines((prev) =>
        prev.map((l, idx) => {
          const patch = byIndex.get(idx);
          return patch ? { ...l, ...patch } : l;
        }),
      );
    })();
    return () => {
      cancelled = true;
    };
    // يُعاد الحلّ عند تغيير العميل/قائمة الأسعار/التاريخ فقط — لا كل سطر.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [customer, priceList, invoiceDate]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    // نقدي/بنكي بلا حساب خزينة: رسالة واضحة هنا بدل اختيار صامت لحساب
    // أول في القائمة أو رفض متأخر عند الترحيل.
    if (paymentMethod !== "CREDIT" && paymentMethod !== "MIXED" && !treasuryAccount) {
      setFormError("اختر حساب الخزينة أو البنك الذي دخلت عليه نقود هذه الفاتورة.");
      return;
    }
    // السطر الناقص يُسمّى برقمه بدل إسقاطه صامتًا (FE-07): بند كتب فيه
    // المستخدم منتجًا بكمية صفر أو سعر سالب لا يُحفظ ولا يختفي بلا سبب.
    const validLines: DraftLine[] = [];
    for (let i = 0; i < lines.length; i += 1) {
      const l = lines[i];
      if (!l.product) {
        if (l.quantity !== 1 || l.price !== 0) {
          setFormError(`السطر ${i + 1}: اختر المنتج أولًا.`);
          return;
        }
        continue;
      }
      // الكميات الكسرية مقبولة (الخادم Decimal بثلاث خانات): 0.5 كجم تُباع.
      if (!Number.isFinite(l.quantity) || l.quantity <= 0) {
        setFormError(`السطر ${i + 1}: الكمية يجب أن تكون أكبر من صفر.`);
        return;
      }
      if (!Number.isFinite(l.price) || l.price < 0) {
        setFormError(`السطر ${i + 1}: السعر غير صحيح.`);
        return;
      }
      validLines.push(l);
    }
    if (validLines.length === 0) {
      setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
      return;
    }
    const discountInputValue = Number(discountValue || 0);
    if (!Number.isFinite(discountInputValue) || discountInputValue < 0) {
      setFormError("قيمة الخصم لا تكون سالبة.");
      return;
    }
    if (discountMode === "PERCENT" && discountInputValue > 100) {
      setFormError("نسبة الخصم بين 0 و100.");
      return;
    }
    // فرق السعر اليدوي عن قائمة الأسعار: سبب إلزامي يُسجَّل في التدقيق
    // (نفس قاعدة نقطة البيع). السبب هنا للتجربة، والخادم هو من يتحقق منه.
    const askManualReason = (gap: number): string | null => {
      const typed = window.prompt(
        `فرق السعر عن قائمة الأسعار ${fmtMoney(gap)} — اكتب سبب التخفيض (إلزامي، ٥ أحرف على الأقل):`,
        "",
      );
      return typed && typed.trim() ? typed.trim() : null;
    };
    const manualGap = validLines.reduce((sum, l) => {
      const list = l.list_price;
      if (list == null || !Number.isFinite(list) || list <= l.price) return sum;
      return sum + (list - l.price) * l.quantity;
    }, 0);
    let manualReason = "";
    if (manualGap > 0) {
      const typed = askManualReason(manualGap);
      if (typed == null) {
        setFormError("فرق السعر عن قائمة الأسعار يحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق.");
        return;
      }
      manualReason = typed;
    }
    setFormError(null);
    setSaving(true);
    try {
      const payload = {
        invoice_date: invoiceDate,
        // رقم مكتوب بيد المستخدم؛ فراغه يعني الرقم التلقائي عند الترحيل.
        number: manualNumber.trim() || undefined,
        due_date: dueDate || null,
        branch: branch ? Number(branch) : null,
        customer: customer ? Number(customer) : null,
        // خصم مكتوب في الشاشة يُرسل صريحًا؛ وإن لم يُلمس يحسب الخادم خصم
        // قائمة الأسعار أو خصم العميل الافتراضي كما كان.
        ...(discountEdited ? { discount_total: totalsPreview.discount } : {}),
        // سبب فرق السعر اليدوي — يظهر هنا صريحًا لأن حارس شاشات الإنشاء
        // يقرأ حقول المسلسل من جسم الطلب، ويُرسل فقط حين كتب المستخدم سببًا.
        manual_price_discount_reason: manualReason || undefined,
        payment_method: paymentMethod,
        treasury_account: treasuryAccount ? Number(treasuryAccount) : null,
        currency: currency ? Number(currency) : null,
        // الخادم يرفض خصم المنبع على النقدي/البنكي؛ لا نرسله أصلًا.
        wht_rate: paymentMethod === "CREDIT" && whtRate ? Number(whtRate) : 0,
        price_list: priceList ? Number(priceList) : null,
        cost_center: costCenter ? Number(costCenter) : null,
        warehouse: warehouse ? Number(warehouse) : null,
        notes: notes.trim() || null,
        terms: terms.trim(),
        po_reference: poReference.trim(),
        salesman: salesman ? Number(salesman) : null,
        commission_rate: salesman && commissionRate ? Number(commissionRate) : 0,
        adjustments: adjustmentSelection.payload,
        lines: validLines.map((l) => ({
          product: Number(l.product),
          unit: l.unit ? Number(l.unit) : null,
          quantity: l.quantity,
          price: l.price,
          // خصم السطر من قائمة الأسعار: يُرسل صريحًا حتى يبقى ما رآه
          // المستخدم هو ما يُحفظ، ويُرفض أي خصم يدوي فوق الحد بلا اعتماد.
          discount_amount: l.discount_amount ?? 0,
          batch: l.batch ? Number(l.batch) : null,
          serial_numbers: l.serial_numbers
            .split(/[\s,]+/)
            .map((s) => s.trim())
            .filter(Boolean),
        })),
      };
      // التعديل يمرّ بنفس الفحص والحقول: PUT على المسودة القائمة، والإنشاء
      // كما كان. الخادم نفسه يرفض تعديل غير المسودة.
      const sendInvoice = async (reason: string) => {
        const body = { ...payload, ...(reason ? { manual_price_discount_reason: reason } : {}) };
        return editing
          ? await apiPut<Invoice>(`/retail/invoices/${editId}/`, body)
          : await apiPost<Invoice>("/retail/invoices/", { company: companyId, ...body });
      };
      let created: Invoice;
      try {
        created = await sendInvoice(manualReason);
      } catch (err) {
        const message = err instanceof Error ? err.message : "";
        // الخادم حسب فرقًا لم تعرفه الشاشة (تعديل مسودة قائمة مثلًا):
        // نسأل مرة واحدة ونعيد الإرسال بالسبب.
        if (!manualReason && message.includes("قائمة الأسعار")) {
          const typed = askManualReason(0);
          if (typed == null) throw err;
          created = await sendInvoice(typed);
        } else {
          throw err;
        }
      }
      // F9 = حفظ وترحيل: المسودة محفوظة أولًا، ثم الترحيل. فشل الترحيل
      // (حد ائتمان/مخزون) لا يضيّع الفاتورة: تبقى مسودة والرسالة تشرح.
      if (postAfterSave.current) {
        postAfterSave.current = false;
        if (canPost && created?.id) {
          try {
            await apiPost(`/retail/invoices/${created.id}/post/`, { warehouse: null });
          } catch (err) {
            setFormError(
              err instanceof Error
                ? `حُفظت مسودة، وتعذّر الترحيل: ${err.message}`
                : "حُفظت مسودة، وتعذّر الترحيل.",
            );
            await refresh();
            navigate("/retail/invoices");
            return;
          }
        }
      }
      setLines([
        { product: "", unit: "", quantity: 1, price: 0, batch: "", serial_numbers: "" },
      ]);
      setCurrency("");
      setWhtRate("");
      setDiscountMode("PERCENT");
      setDiscountValue("0");
      setDiscountEdited(false);
      setManualNumber("");
      setInvoiceDate(today());
      setNotes("");
      setTerms("");
      setPoReference("");
      setDueEdited(false);
      await refresh();
      // بعد التعديل نرجع لصفحة عرض الفاتورة نفسها، وبعد الإنشاء للقائمة.
      navigate(editing ? `/retail/invoices/${editId}` : "/retail/invoices");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الفاتورة");
    } finally {
      setSaving(false);
    }
  };

  const deleteDraft = async (inv: Invoice) => {
    if (!canDelete) return;
    const label = inv.number ?? `#${inv.id}`;
    if (!window.confirm(`حذف مسودة الفاتورة ${label} نهائيًا؟ لا يمكن التراجع.`)) return;
    setDeletingId(inv.id);
    setFormError(null);
    setReservationWarning(null);
    try {
      const result = await apiDelete<{ order_reservation_warning?: string } | undefined>(
        `/retail/invoices/${inv.id}/?company=${companyId}`,
      );
      setReservationWarning(result?.order_reservation_warning ?? null);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف المسودة");
    } finally {
      setDeletingId(null);
    }
  };

  const refresh = async () => {
    const fresh = await apiGet<Invoice[]>(listUrl());
    invoices.setData(fresh);
  };

  // Copy: مسودة جديدة بكل البنود والبيانات، برقم جديد وتاريخ الجهاز.
  const copyInvoice = async (inv: Invoice) => {
    if (!canCreate) return;
    setBusyId(inv.id);
    setRowError(null);
    try {
      const clone = await apiPost<Invoice>(`/retail/invoices/${inv.id}/copy/`, {
        invoice_date: today(),
      });
      await refresh();
      window.alert(`اتنسخت الفاتورة مسودة جديدة برقم ${clone.number ?? clone.id} وتاريخ اليوم.`);
    } catch (err) {
      setRowError(err instanceof Error ? err.message : "تعذّر نسخ الفاتورة");
    } finally {
      setBusyId(null);
    }
  };

  // العكس كان يمرّ بضغطة واحدة بلا سبب: قرار خطير يمسّ القيود والمخزون.
  const reverseWithReason = async (inv: Invoice) => {
    const reason = window.prompt(
      `سبب عكس الفاتورة ${inv.number ?? inv.id}؟ يُسجَّل في سجل التدقيق.`,
      "",
    );
    if (reason === null) return;
    if (!reason.trim()) {
      setRowError("عكس الفاتورة يحتاج سببًا مكتوبًا.");
      return;
    }
    const ok = window.confirm(
      `عكس الفاتورة ${inv.number ?? inv.id} بمبلغ ${fmtMoney(inv.total)}؟ ` +
        "سيُعكس القيد ويُعاد المخزون، ولا يمكن التراجع.",
    );
    if (!ok) return;
    setBusyId(inv.id);
    setRowError(null);
    setReservationWarning(null);
    try {
      const result = await apiPost<{ order_reservation_warning?: string }>(
        `/retail/invoices/${inv.id}/reverse/`,
        { reason: reason.trim() },
      );
      setReservationWarning(result?.order_reservation_warning ?? null);
      await refresh();
    } catch (err) {
      setRowError(err instanceof Error ? err.message : "تعذّر عكس الفاتورة");
    } finally {
      setBusyId(null);
    }
  };

  // إرجاع فاتورة معتمدة إلى مسودة: يلزمه سبب مكتوب (يسجَّل في سجل التدقيق)
  // ويُلغى الاعتماد. متاح للمعتمِد فقط، وللفواتير المعتمدة غير المرحّلة.
  const returnToDraft = async (inv: Invoice) => {
    const reason = window.prompt(
      `سبب إرجاع الفاتورة ${inv.number ?? inv.id} إلى مسودة؟ ` +
        "سيُلغى اعتمادها وتعود قابلة للتعديل.",
    );
    if (reason === null) return;
    if (!reason.trim()) {
      setRowError("اكتب سبب الإرجاع أولًا.");
      return;
    }
    setBusyId(inv.id);
    setRowError(null);
    try {
      await apiPost(`/retail/invoices/${inv.id}/return-to-draft/`, {
        reason: reason.trim(),
      });
      await refresh();
    } catch (err) {
      setRowError(err instanceof Error ? err.message : "تعذّر إرجاع الفاتورة");
    } finally {
      setBusyId(null);
    }
  };

  // عكس مرتبط: يعكس مرتجعات الفاتورة المرحّلة أولًا ثم الفاتورة نفسها،
  // فلا تبقى قيود المرتجعات معلّقة على فاتورة معكوسة.
  const reverseWithReturns = async (inv: Invoice) => {
    const ok = window.confirm(
      `عكس الفاتورة ${inv.number ?? inv.id} مع كل مرتجعاتها المرحّلة ` +
        `(مرتجع بمبلغ ${fmtMoney(inv.returned_amount ?? 0)})؟ ` +
        "سيُعكس كل مرتجع مرحّل ثم تُعكس الفاتورة، ويُعاد المخزون والقيود، ولا يمكن التراجع.",
    );
    if (!ok) return;
    setBusyId(inv.id);
    setRowError(null);
    setReservationWarning(null);
    try {
      const result = await apiPostNoBody<{ order_reservation_warning?: string }>(
        `/retail/invoices/${inv.id}/reverse-with-returns/`,
      );
      setReservationWarning(result?.order_reservation_warning ?? null);
      await refresh();
    } catch (err) {
      setRowError(
        err instanceof Error ? err.message : "تعذّر عكس الفاتورة مع مرتجعاتها",
      );
    } finally {
      setBusyId(null);
    }
  };

  const act = async (
    inv: Invoice,
    action: "post" | "reverse" | "submit" | "approve",
  ) => {
    setBusyId(inv.id);
    setRowError(null);
    setSelfApprovalBlocked(false);
    setOverLimitId(null);
    try {
      await apiPostNoBody(`/retail/invoices/${inv.id}/${action}/`);
      await refresh();
    } catch (err) {
      let msg = err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء";
      // منع الاعتماد الذاتي: رسالة واضحة + رابط مباشر لإنشاء مستخدم ثانٍ يعتمد.
      if (action === "approve" && msg.includes("يعتمد منشئ")) {
        setSelfApprovalBlocked(true);
        msg = "مينفعش تعتمد فاتورتك — لازم مستخدم تاني يعتمدها.";
      }
      setRowError(msg);
      // الرفض بسبب حد الائتمان: أظهر زر التجاوز الصريح (للمعتمِد فقط).
      if (action === "post" && msg.includes("حد الائتمان")) {
        setOverLimitId(inv.id);
      }
    } finally {
      setBusyId(null);
    }
  };

  const openPostFrom = (inv: Invoice) => {
    setPostFor(inv);
    setPostWarehouse("");
    setRowError(null);
  };

  const submitPostFrom = async (e: FormEvent) => {
    e.preventDefault();
    if (!postFor) return;
    setPosting(true);
    setRowError(null);
    try {
      await apiPost(`/retail/invoices/${postFor.id}/post/`, {
        warehouse: postWarehouse ? Number(postWarehouse) : null,
      });
      setPostFor(null);
      await refresh();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "تعذّر الترحيل";
      setRowError(msg);
      if (msg.includes("حد الائتمان")) setOverLimitId(postFor.id);
      setPostFor(null);
    } finally {
      setPosting(false);
    }
  };

  const actOverrideLimit = async (inv: Invoice) => {
    if (!canPost || !canApprove) return;
    if (
      !window.confirm(
        `تجاوز حد ائتمان العميل وترحيل الفاتورة ${inv.number ?? inv.id}` +
          (inv.customer_name ? ` للعميل ${inv.customer_name}` : "") +
          ` بمبلغ ${fmtMoney(inv.total)}؟ سيُرحَّل القيد رغم تجاوز الحد، ويُسجَّل التجاوز في سجل التدقيق.`,
      )
    )
      return;
    setBusyId(inv.id);
    setRowError(null);
    try {
      await apiPost(`/retail/invoices/${inv.id}/post/`, {
        allow_over_limit: true,
      });
      setOverLimitId(null);
      await refresh();
    } catch (err) {
      setRowError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setBusyId(null);
    }
  };

  const rejectInvoice = async (inv: Invoice) => {
    if (!rejectReason.trim()) {
      setRowError("اكتب سبب الرفض أولًا.");
      return;
    }
    setBusyId(inv.id);
    setRowError(null);
    try {
      await apiPost(`/retail/invoices/${inv.id}/reject/`, {
        reason: rejectReason.trim(),
      });
      setRejectReason("");
      await refresh();
    } catch (err) {
      setRowError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setBusyId(null);
    }
  };

  const toggleExpand = (inv: Invoice) => {
    if (expandedId === inv.id) {
      setExpandedId(null);
      return;
    }
    setExpandedId(inv.id);
    setRejectReason("");
  };

  return (
    <div>
      <div className="invoice-page-head">
        <PageHeader
          title={editing ? "تعديل مسودة فاتورة بيع" : isNew ? "فاتورة بيع جديدة" : "فواتير البيع"}
          subtitle={
            editing
              ? "عدّل بيانات المسودة وبنودها — الحفظ يرجع لصفحة عرض الفاتورة"
              : isNew
                ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا بعد الحفظ"
                : "قائمة الفواتير: ابحث، اعتمد، رحّل، أو اضغط على الصف لفتح الفاتورة"
          }
        />
        {isNew && (
          <div className="invoice-topbar">
            <span className="invoice-create-status">مسودة</span>
            <button
              type="button"
              className="btn btn-outline-secondary btn-sm"
              onClick={() => setHelpOpen(true)}
              title="اختصارات لوحة المفاتيح (F1)"
            >
              ⌨ الاختصارات
            </button>
            <Link className="btn btn-outline-secondary btn-sm" to="/retail/invoices">
              ← رجوع للقائمة
            </Link>
          </div>
        )}
      </div>
      {dueFilter && (
        <p className="muted">
          مفلتر: الفواتير المتأخرة (تجاوزت الاستحقاق وما زال عليها متبقٍّ) —{" "}
          <Button variant="secondary" type="button" onClick={() => setDueFilter("")}>
            إظهار الكل
          </Button>
        </p>
      )}

      {editing && editLoading && <Loading label="جارٍ تحميل المسودة…" />}
      {isNew && !editLoading && (editing ? canEdit : canCreate) && (
        <form className="form-col invoice-form" onSubmit={submit} ref={formRef}>
          <div className="invoice-doc-layout">
            <div className="invoice-doc-main">
              <Card title="بيانات الفاتورة">
              {selectedCustomer && (
                <div className="invoice-customer-strip" aria-label="بيانات العميل">
                  <strong>{selectedCustomer.name}</strong>
                  {Number(selectedCustomer.discount_percent ?? 0) > 0 && (
                    <span className="doc-chip">خصم العميل {Number(selectedCustomer.discount_percent)}%</span>
                  )}
                  {selectedTerm && (
                    <span className="doc-chip">
                      شرط السداد {selectedTerm.name} ({selectedTerm.days} يوم)
                    </span>
                  )}
                  {selectedCustomer.credit_limit != null && Number(selectedCustomer.credit_limit) > 0 && (
                    <>
                      <span className="doc-chip">حد الائتمان {fmtMoney(selectedCustomer.credit_limit)}</span>
                      <span className="doc-chip">المستحق الحالي {fmtMoney(selectedCustomer.outstanding ?? 0)}</span>
                    </>
                  )}
                </div>
              )}
            <div className="form-grid invoice-fields-grid invoice-fields-grid--six">
              {/* رقم الفاتورة أول حقل في الشبكة بدل كارت ترويسة كامل:
                  فراغه يعني الرقم التلقائي عند الترحيل. */}
              <label className="field invoice-field-number">
                <span>رقم الفاتورة</span>
                <input
                  type="text"
                  maxLength={32}
                  className="invoice-create-number"
                  placeholder="اتركه فارغًا ليأخذ الرقم التالي عند الترحيل"
                  value={manualNumber}
                  onChange={(e) => setManualNumber(e.target.value)}
                  disabled={!canPost}
                  title={
                    canPost
                      ? "رقم تكتبه بنفسك — يُفحص عند الترحيل ويرفض لو مستخدم"
                      : "كتابة الرقم يدويًا تحتاج صلاحية ترحيل فواتير البيع"
                  }
                />
                <small className="muted">
                  {editing
                    ? "يُثبَّت عند الترحيل."
                    : manualNumber.trim()
                      ? "يُفحص عند الترحيل."
                      : `فارغ = التالي ${nextNumber.data?.next_number ?? "INV-…"}`}
                </small>
              </label>
              <label className="field invoice-field-date">
                <span>تاريخ الفاتورة</span>
                <DateInput value={invoiceDate} onChange={(v) => setInvoiceDate(v)} required />
                {minInvoiceDate && invoiceDate && invoiceDate < minInvoiceDate && (
                  <p className="form-warning" style={{ color: "#b02a37", margin: "0.25rem 0 0" }}>
                    التاريخ أقدم من آخر فاتورة بيع مُرقَّمة ({fmtDateDMY(minInvoiceDate)}) — أقدم تاريخ مسموح {fmtDateDMY(minInvoiceDate)}.
                  </p>
                )}
              </label>
              <label className="field invoice-field-due">
                <span>تاريخ الاستحقاق</span>
                <DateInput
                  value={dueDate}
                  onChange={(v) => {
                    setDueDate(v);
                    setDueEdited(true);
                  }}
                />
                <small className="muted">يُحسب من شرط السداد.</small>
              </label>
              <SearchSelect
                label="العميل"
                className="invoice-field-customer"
                dataKbd="partner"
                value={customer}
                onChange={setCustomer}
                emptyLabel="— بدون عميل (بيع نقدي) —"
                placeholder="اكتب اسم العميل أو كوده"
                options={(customers.data ?? []).map((c) => ({
                  value: String(c.id),
                  label: c.name,
                  extra: [c.phone, c.tax_number].filter(Boolean).join(" "),
                }))}
              />
              <label className="field invoice-field-branch">
                <span>الفرع</span>
                <select
                  value={branch}
                  onChange={(e) => setBranch(e.target.value)}
                >
                  <option value="">— اختر الفرع —</option>
                  {allowedBranches.map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field invoice-field-payment">
                <span>طريقة الدفع</span>
                <select
                  value={paymentMethod}
                  onChange={(e) => {
                    setPaymentMethod(e.target.value);
                    if (e.target.value !== "CREDIT") setWhtRate("");
                  }}
                >
                  {PAYMENT_METHODS.map((m) => (
                    <option key={m.value} value={m.value}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </Card>
          {/* شريط التابات تحت الترويسة مباشرة: البنود (مفتوح) · بيانات
              إضافية · القيود المحاسبية — زي أودو. */}
          <InvoiceTabs active={tab} onChange={setTab} idPrefix="sales-invoice" />
          <InvoiceTabPanel tab="extra" active={tab === "extra"} idPrefix="sales-invoice">
          <Card title="بيانات إضافية">
            <div className="form-grid invoice-fields-grid invoice-extra-grid">
              <label className="field invoice-field-currency">
                <span>العملة</span>
                <select
                  value={currency}
                  onChange={(e) => setCurrency(e.target.value)}
                >
                  <option value="">
                    — عملة الشركة ({currencies.data?.base_currency?.code ?? "…"})
                    —
                  </option>
                  {(currencies.data?.currencies ?? [])
                    .filter((c) => c.id !== currencies.data?.base_currency?.id)
                    .map((c) => (
                      <option key={c.id} value={String(c.id)}>
                        {c.code} — {c.name_ar}
                      </option>
                    ))}
                </select>
                {/* فشل تحميل العملات كان صامتًا فتظهر القائمة ناقصة بلا سبب. */}
                {currencies.error && (
                  <small className="muted">
                    تعذّر تحميل قائمة العملات لحسابك — الفاتورة تُحفظ بعملة الشركة.
                  </small>
                )}
              </label>
              <label className="field invoice-field-withholding">
                <span>خصم المنبع يخصمه العميل % (آجل فقط)</span>
                <input
                  type="number"
                  min="0"
                  max="100"
                  step="0.01"
                  placeholder="0"
                  value={whtRate}
                  onChange={(e) => setWhtRate(e.target.value)}
                  disabled={paymentMethod !== "CREDIT"}
                  title={
                    paymentMethod !== "CREDIT"
                      ? "خصم المنبع يُطبَّق على فواتير الآجل فقط"
                      : undefined
                  }
                />
              </label>
              {currency && (
                <div className="muted small" style={{ gridColumn: "1 / -1" }}>
                  الأسعار تُدخل بعملة الفاتورة؛ سعر الصرف يُؤخذ تلقائيًا من أسعار
                  الصرف المسجلة في تاريخ الفاتورة — وإن لم يوجد سعر تُرفض
                  الفاتورة.
                </div>
              )}
              {selectedCustomer && (
                <div className="muted small invoice-field-customer-meta">
                  شرط السداد: {selectedTerm
                    ? `${selectedTerm.name} (${selectedTerm.days} يوم)`
                    : "نقدي"}
                  {selectedCustomer.credit_limit != null &&
                    Number(selectedCustomer.credit_limit) > 0 && (
                      <>
                        {" — "}حد الائتمان: {fmtMoney(selectedCustomer.credit_limit)}
                        {" — "}المستحق الحالي: {fmtMoney(selectedCustomer.outstanding ?? 0)}
                      </>
                    )}
                </div>
              )}
              <label className="field invoice-field-cost-center">
                <span>مركز التكلفة</span>
                <select
                  value={costCenter}
                  onChange={(e) => setCostCenter(e.target.value)}
                >
                  <option value="">— بدون مركز —</option>
                  {(costCenters.data ?? [])
                    .filter((c) => c.is_active)
                    .map((c) => (
                      <option key={c.id} value={String(c.id)}>
                        {c.code} — {c.name}
                      </option>
                    ))}
                </select>
              </label>
              <label className="field invoice-field-warehouse">
                <span>مخزن الصرف</span>
                <select value={warehouse} onChange={(e) => setWarehouse(e.target.value)}>
                  <option value="">— المخزن الافتراضي للفرع —</option>
                  {(warehouses.data ?? []).map((w) => (
                    <option key={w.id} value={String(w.id)}>{w.name}</option>
                  ))}
                </select>
              </label>
              <label className="field invoice-field-salesman">
                <span>البائع</span>
                <select value={salesman} onChange={(e) => setSalesman(e.target.value)}>
                  <option value="">— بدون بائع محدد —</option>
                  {(salesmen.data ?? []).map((row) => (
                    <option key={row.id} value={String(row.id)}>
                      {row.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field invoice-field-commission">
                <span>نسبة عمولة المندوب %</span>
                <input
                  type="number"
                  min="0"
                  max="100"
                  step="0.01"
                  value={commissionRate}
                  onChange={(e) => setCommissionRate(e.target.value)}
                  placeholder="نسبة المندوب المضبوطة"
                  disabled={!salesman}
                />
              </label>
              <label className="field invoice-field-treasury">
                <span>
                  حساب الخزينة / البنك
                  {paymentMethod !== "CREDIT" && paymentMethod !== "MIXED" ? " *" : ""}
                </span>
                <select
                  value={treasuryAccount}
                  onChange={(e) => setTreasuryAccount(e.target.value)}
                >
                  <option value="">— اختر الحساب —</option>
                  {(treasury.data ?? []).map((t) => (
                    <option key={t.id} value={String(t.id)}>
                      {t.name} ({t.kind})
                    </option>
                  ))}
                </select>
                {treasury.data && treasury.data.length === 0 && (
                  <small className="muted">
                    لا يوجد حساب خزينة أو بنك لهذه الشركة بعد، فقائمة النقدي
                    فارغة ولا يمكن ترحيل الفاتورة بلا حساب.{" "}
                    <Link to="/treasury/accounts/new">أنشئ حساب خزينة أولًا</Link>.
                  </small>
                )}
              </label>
            </div>
            {/* الحقول اللي مش محاسبية ولا بتتطلب على كل فاتورة: مطوية
                افتراضيًا عشان الصفحة تقصر، وكلها لسه موجودة وتتحفظ زي ما
                هي (مش متشالة). */}
            <details className="invoice-optional">
              <summary>بيانات اختيارية — مرجع أمر الشراء{priceListsActive ? " · قائمة الأسعار" : ""} · ملاحظات · الشروط</summary>
              <div className="invoice-optional-grid">
                <label className="field invoice-field-po">
                  <span>مرجع أمر شراء العميل (PO)</span>
                  <input
                    type="text"
                    maxLength={64}
                    placeholder="مثال: PO-8841"
                    value={poReference}
                    onChange={(e) => setPoReference(e.target.value)}
                  />
                </label>
                {priceListsActive && <label className="field invoice-field-price-list">
                  <span>قائمة الأسعار (اختياري)</span>
                  <select
                    value={priceList}
                    onChange={(e) => setPriceList(e.target.value)}
                  >
                    <option value="">— سعر المنتج الافتراضي —</option>
                    {(priceLists.data ?? []).map((pl) => (
                      <option key={pl.id} value={String(pl.id)}>
                        {pl.name}
                        {pl.is_default ? " (افتراضية)" : ""}
                        {pl.target_display ? ` — ${pl.target_display}` : ""}
                      </option>
                    ))}
                  </select>
                </label>}
                <label className="field">
                  <span>ملاحظات (اختياري)</span>
                  <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
                </label>
                <label className="field">
                  <span>الشروط (اختياري)</span>
                  <textarea
                    value={terms}
                    onChange={(e) => setTerms(e.target.value)}
                    rows={2}
                    placeholder="مثال: السداد خلال 14 يوم من الاستلام"
                  />
                </label>
              </div>
            </details>
          </Card>
          </InvoiceTabPanel>
          <InvoiceTabPanel tab="journal" active={tab === "journal"} idPrefix="sales-invoice">
            <JournalEntryCard
              sourceType="sales_invoice"
              sourceId={editId ?? null}
              title="القيود المحاسبية"
            />
          </InvoiceTabPanel>
              <InvoiceTabPanel tab="lines" active={tab === "lines"} idPrefix="sales-invoice">
              <Card
              title={
                /* الزر فوق الجدول في متناول اليد، والإجمالي في فوتره. */
                <span className="invoice-lines-head">
                  <span>بنود الفاتورة</span>
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    onClick={() =>
                      setLines((prev) => [
                        ...prev,
                        { product: "", unit: "", quantity: 1, price: 0, batch: "", serial_numbers: "" },
                      ])
                    }
                  >
                    + إضافة سطر
                  </Button>
                </span>
              }
            >
            <DocumentTable
              className="invoice-lines-table"
              label="بنود فاتورة البيع"
              footer={
                <tr className="invoice-qty-row">
                  <td colSpan={9} className="invoice-qty-label">
                    إجمالي الكمية
                    <strong>
                      {lines
                        .filter((l) => l.product)
                        .reduce((sum, l) => sum + (Number.isFinite(l.quantity) ? l.quantity : 0), 0)
                        .toLocaleString("en-US", { maximumFractionDigits: 3 })}
                    </strong>
                  </td>
                </tr>
              }
              columns={[
                { key: "product", label: "الصنف" },
                { key: "stock", label: "المخزون المتاح" },
                { key: "unit", label: "الوحدة" },
                { key: "quantity", label: "الكمية" },
                { key: "price", label: "السعر" },
                { key: "discount", label: "الخصم" },
                { key: "tax", label: "الضريبة" },
                { key: "total", label: "إجمالي السطر" },
                { key: "action", label: "حذف" },
              ]}
            >
                  {lines.map((l, i) => {
                    const product = (products.data ?? []).find(
                      (p) => String(p.id) === l.product,
                    );
                    const available = product && !product.is_service
                      ? stockAvailable.get(product.id) ?? 0
                      : null;
                    const warning = available == null
                      ? null
                      : stockWarning(available, l.quantity);
                    return (
                      <Fragment key={i}>
                      <tr>
                        <td className="invoice-product-cell erp-table-product-cell">
                          <div className="invoice-product-control">
                            {product && (
                              <ProductThumb
                                productId={product.id}
                                name={product.name}
                                hasImage={product.has_image}
                              />
                            )}
                            <SearchSelect
                              bare
                              overlay="fixed"
                              inputClassName="erp-table-product-name"
                              dataKbd="product"
                              dataLine={i}
                              ariaLabel="المنتج"
                              title={warning ?? undefined}
                              value={l.product}
                              onChange={(v) => pickProduct(i, v)}
                              emptyLabel="— اختر المنتج —"
                              placeholder="اسم الصنف أو كوده"
                              options={(products.data ?? []).map((p) => ({
                                value: String(p.id),
                                label: p.name,
                                code: p.sku,
                                extra: fmtMoney(p.sale_price),
                              }))}
                            />
                            {warning && (
                              <span
                                className="invoice-stock-warning"
                                role="img"
                                aria-label={warning}
                                title={warning}
                              >
                                !
                              </span>
                            )}
                          </div>
                          {/* على الشاشة الواسعة خانة «باركود / كود» تحت الاختيار
                              جوه نفس الخلية: جنبه كانت بتسرق عرضه (٩٠px للصنف). */}
                          {!narrowLines && (
                            <div className="invoice-product-barcode">
                              <BarcodeLineInput
                                companyId={companyId}
                                lineIndex={i}
                                onPick={(picked) => pickProduct(i, String(picked.id))}
                                onError={setFormError}
                              />
                            </div>
                          )}
                          {product && (
                            <div className="invoice-product-meta">
                              {/* على شاشة ضيقة الاختيار بيعرض جزء من الاسم بـ…
                                  (سلوك select أصلي) — فالاسم الكامل يظهر سطر
                                  تحته بدل ما يتقص. */}
                              {narrowLines && (
                                <span className="invoice-product-meta-name">{product.name}</span>
                              )}
                              {product.sku ? `كود ${product.sku} • ` : ""}
                              <ProductCardLink productId={product.id} name="كارت الصنف" />
                            </div>
                          )}
                          {product?.tracking_mode === "BATCH" && (
                            <details className="invoice-tracking-details erp-table-tracking-details">
                              <summary>التشغيلة</summary>
                              <select
                                aria-label="التشغيلة"
                                value={l.batch}
                                onChange={(e) => setLine(i, { batch: e.target.value })}
                              >
                                <option value="">— اختر التشغيلة —</option>
                                {(batches.data ?? [])
                                  .filter(
                                    (b) =>
                                      String(b.product) === l.product &&
                                      Number(b.quantity) > 0 &&
                                      !b.is_expired,
                                  )
                                  .map((b) => (
                                    <option key={b.id} value={String(b.id)}>
                                      {b.batch_number} — {b.quantity} (تنتهي{" "}
                                      {fmtDateDMY(b.expiry_date)})
                                    </option>
                                  ))}
                              </select>
                            </details>
                          )}
                          {product?.tracking_mode === "SERIAL" && (
                            <details className="invoice-tracking-details erp-table-tracking-details">
                              <summary>أرقام السيريال</summary>
                              <input
                                aria-label="أرقام السيريال مفصولة بفاصلة"
                                placeholder="أرقام مفصولة بفاصلة"
                                value={l.serial_numbers}
                                onChange={(e) =>
                                  setLine(i, { serial_numbers: e.target.value })
                                }
                              />
                            </details>
                          )}
                        </td>
                        <td className="invoice-stock-cell">
                          {available == null ? (
                            <span className="muted">—</span>
                          ) : (
                            <span
                              className={`invoice-stock-pill${available <= 0 ? " is-out" : warning ? " is-low" : ""}`}
                              title={warning ?? "المخزون المتاح في مخزن الصرف"}
                            >
                              متاح {available.toLocaleString("en-US", { maximumFractionDigits: 3 })}
                            </span>
                          )}
                        </td>
                        <td className="invoice-unit-cell erp-table-unit-cell">
                          <select
                            className="erp-table-unit"
                            data-kbd="unit"
                            data-line={i}
                            aria-label="الوحدة"
                            value={l.unit}
                            disabled={!l.product || unitOptionsFor(l.product).length <= 1}
                            title={
                              unitOptionsFor(l.product).length <= 1
                                ? "الصنف بوحدة واحدة — عرّف وحدات بديلة من شاشة الصنف."
                                : "الوحدة تُملأ أوتوماتيك من الصنف؛ تغييرها يغيّر السعر ويحوّل الكمية للمخزون."
                            }
                            onChange={(e) => {
                              const nextUnit = e.target.value;
                              const unitPrice = priceForUnit(l.product, nextUnit);
                              setLine(i, {
                                unit: nextUnit,
                                price: unitPrice != null ? unitPrice : l.price,
                                price_manual: false,
                                // سعر الوحدة البديلة ليس سعر قائمة الأساس:
                                // لا فرق يدوي يُحسب عليها (الخادم يتجاهلها كذلك).
                                list_price: undefined,
                              });
                            }}
                          >
                            {l.product && unitOptionsFor(l.product).length === 0 && <option value="">—</option>}
                            {unitOptionsFor(l.product).map((u) => (
                              <option key={u.id} value={String(u.id)}>
                                {u.name}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td className="invoice-number-cell erp-table-number-cell">
                          <input
                            className="erp-table-numeric"
                            data-kbd="qty"
                            data-line={i}
                            type="number"
                            min="0"
                            step="0.001"
                            aria-label="الكمية"
                            value={l.quantity}
                            onChange={(e) => {
                              const qty = Number(e.target.value);
                              setLine(i, { quantity: qty });
                              if (l.product && !l.price_manual) {
                                void resolveLinePrice(l.product, qty).then((pricing) => {
                                  setLine(i, pricingPatch(pricing, l.price));
                                });
                              }
                            }}
                          />
                        </td>
                        <td className="invoice-number-cell erp-table-number-cell">
                          <input
                            className="erp-table-numeric"
                            data-kbd="price"
                            data-line={i}
                            type="number"
                            min="0"
                            step="0.01"
                            aria-label="السعر"
                            value={l.price}
                            disabled={!canApprove}
                            title={
                              canApprove
                                ? undefined
                                : "السعر يُحلّ من الكتالوج — تعديله يحتاج صلاحية اعتماد المبيعات (retail:approve)."
                            }
                            onChange={(e) => {
                              const next = Number(e.target.value);
                              setLine(i, {
                                price: Number.isFinite(next) && next >= 0 ? next : 0,
                                price_manual: true,
                              });
                            }}
                          />
                        </td>
                        <td className="invoice-discount-cell erp-table-numeric">
                          {(l.discount_amount ?? 0) > 0
                            ? `− ${fmtMoney(l.discount_amount ?? 0)}`
                            : "—"}
                        </td>
                        <td className="invoice-tax-cell erp-table-numeric">
                          {product ? `${Number(product.tax_rate ?? 0)}%` : "—"}
                        </td>
                        <td className="invoice-line-total-cell erp-table-total-value erp-table-numeric">
                          {fmtMoney(l.quantity * l.price - (l.discount_amount ?? 0))}
                        </td>
                        <td className="invoice-line-action-cell erp-table-action-cell">
                          <IconButton
                            label="حذف السطر"
                            size="sm"
                            className="invoice-line-delete erp-table-delete"
                            onClick={() =>
                              setLines((prev) => prev.filter((_, idx) => idx !== i))
                            }
                            disabled={lines.length === 1}
                          >
                            <svg viewBox="0 0 16 16" aria-hidden="true">
                              <path
                                d="M5.5 2.5h5m-7 2h9m-8 0 .55 8h4.9l.55-8M6.5 6.5v4m3-4v4"
                                fill="none"
                                stroke="currentColor"
                                strokeLinecap="round"
                                strokeLinejoin="round"
                                strokeWidth="1.3"
                              />
                            </svg>
                          </IconButton>
                        </td>
                      </tr>
                      {narrowLines && (
                        <tr className="invoice-line-detail-row">
                          <td colSpan={9}>
                            <BarcodeLineInput
                              companyId={companyId}
                              lineIndex={i}
                              onPick={(picked) => pickProduct(i, String(picked.id))}
                              onError={setFormError}
                            />
                          </td>
                        </tr>
                      )}
                      </Fragment>
                    );
                  })}
              {/* خصم واحد للفاتورة في سطر داخل جدول البنود: نسبة أو مبلغ،
                  يُخصم من الإجمالي قبل الضريبة. ليس بندًا: بلا كمية ولا
                  تكلفة، فلا يمسّ المخزون — والخادم يخصمه من الوعاء الضريبي
                  بنفس معادلة خصم الفاتورة القائمة. */}
              <tr className="invoice-discount-row">
                <td colSpan={5} className="invoice-discount-label-cell">
                  <div className="invoice-discount-label">
                  <span className="invoice-discount-text">
                    <strong>خصم الفاتورة</strong>
                    <span className="muted small">قبل الضريبة · مش بند مخزون</span>
                  </span>
                  <span className="invoice-discount-control">
                    <select
                      aria-label="نوع الخصم"
                      value={discountMode}
                      onChange={(e) => {
                        setDiscountMode(e.target.value as "PERCENT" | "AMOUNT");
                        setDiscountEdited(true);
                      }}
                    >
                      <option value="PERCENT">%</option>
                      <option value="AMOUNT">مبلغ</option>
                    </select>
                    <input
                      className="erp-table-numeric"
                      aria-label="قيمة الخصم"
                      type="number"
                      min="0"
                      max={discountMode === "PERCENT" ? 100 : undefined}
                      step="0.01"
                      value={discountValue}
                      onChange={(e) => {
                        setDiscountValue(e.target.value);
                        setDiscountEdited(true);
                      }}
                    />
                  </span>
                  </div>
                </td>
                <td
                  className="invoice-discount-cell invoice-discount-amount erp-table-numeric"
                  data-card-label="الخصم"
                >
                  {totalsPreview.discount > 0 ? `− ${fmtMoney(totalsPreview.discount)}` : "—"}
                </td>
                <td className="invoice-tax-cell" />
                <td className="invoice-line-total-cell" />
                <td className="invoice-line-action-cell erp-table-action-cell" />
              </tr>
            </DocumentTable>
            <AdjustmentSelection
              items={adjustmentSelection.items}
              selected={adjustmentSelection.selected}
              setSelected={adjustmentSelection.setSelected}
            />
            <InvoiceTotalsBar
              beforeTax={totalsPreview.beforeTax}
              subtotal={totalsPreview.subtotal}
              discount={totalsPreview.discount}
              additions={totalsPreview.additions}
              deductions={totalsPreview.deductions}
              taxTotal={totalsPreview.taxTotal}
              taxes={totalsPreview.taxes}
              total={totalsPreview.total}
              exchangeRateMissing={totalsPreview.exchangeRateMissing}
            />
              </Card>
              </InvoiceTabPanel>
            <div className="invoice-footer">
            <div className="invoice-action-bar">
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving || editLoading}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ الفاتورة"}
              </Button>
              {!editing && (
                <Button variant="outline-secondary" type="submit" disabled={saving}>
                  حفظ مسودة
                </Button>
              )}
            </div>
            <p className="muted small">
              الحفظ يُنشئ مسودة — الترحيل من قائمة الفواتير بعد المراجعة.
            </p>
            </div>

            </div>
            </div>
            </div>
        </form>
      )}

      <ShortcutsHelp open={helpOpen} onClose={() => setHelpOpen(false)} />
      {isNew && !(editing ? canEdit : canCreate) && (
        <Card title={editing ? "لا يمكن تعديل الفاتورة" : "لا يمكن إنشاء فاتورة"}>
          <p className="muted" style={{ marginBottom: "0.75rem" }}>
            صلاحيتك الحالية تسمح بعرض الفواتير فقط (retail:view)، ولا تسمح
            بإنشاء فاتورة بيع. اطلب من مدير الشركة صلاحية إنشاء المبيعات
            (retail:create) إن كنت تحتاجها.
          </p>
          <Link className="btn btn-primary" to="/retail/invoices">
            العودة إلى قائمة الفواتير
          </Link>
        </Card>
      )}
      {isNew && (editing ? canEdit : canCreate) && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Button variant="outline-secondary" type="button" aria-expanded={showAdjustments} onClick={() => setShowAdjustments((v) => !v)}
          >
            {showAdjustments
              ? "إخفاء بنود الإضافات والخصومات"
              : "+ بنود إضافات وخصومات (اختياري)"}
          </Button>
        </div>
      )}
      {/* البطاقة تبقى مركّبة ومخفية بدل إزالتها: الطي كان يفقد ما اختاره
          المستخدم لو طوى ثم حفظ. */}
      {isNew && (
        <div style={{ display: showAdjustments ? undefined : "none" }}>
        <AdjustmentItemsCard
          endpoint="/retail/invoice-adjustment-items/"
          companyId={companyId}
          ownerField="customer"
          ownerLabel="العميل"
          owners={customers.data ?? []}
          title="بنود إضافات وخصومات كل عميل (بيع وخدمات)"
          showReturnPolicy
        />
        </div>
      )}
      {!isNew && (
        <>
          <Card title="قائمة الفواتير">
            <ErrorBox message={rowError} />
            {selfApprovalBlocked && (
              <div className="erp-notice" style={{ marginBottom: "0.75rem", display: "flex", gap: "0.5rem", alignItems: "center" }}>
                <Link className="btn btn-outline-primary" to="/users">
                  إنشاء مستخدم للاعتماد
                </Link>
                <span>أنشئ مستخدمًا ثانيًا بصلاحية اعتماد الفواتير، ثم اعتمد الفاتورة منه.</span>
              </div>
            )}
            {canCreate && (
              <div style={{ marginBottom: "0.75rem", display: "flex", gap: "0.5rem" }}>
                <CreateLink className="btn btn-primary" to="/retail/invoices/new">
                  + فاتورة جديدة
                </CreateLink>
                <Link className="btn btn-outline-secondary" to="/import-export?entity=sales_invoices">
                  استيراد Excel
                </Link>
              </div>
            )}
            <ListFilters
              search={search}
              onSearchChange={setSearch}
              searchPlaceholder="ابحث برقم الفاتورة أو اسم العميل…"
              statusOptions={
                pendingOnly
                  ? undefined
                  : Object.entries(STATUS_LABELS).map(([value, label]) => ({
                      value,
                      label,
                    }))
              }
              status={status}
              onStatusChange={setStatus}
              primaryStatuses={["POSTED", "REVERSED"]}
              hideReversed={hideReversed}
              onHideReversedChange={setHideReversed}
              showDates
              dateFrom={dateFrom}
              dateTo={dateTo}
              onDateFromChange={setDateFrom}
              onDateToChange={setDateTo}
              count={(invoices.data ?? []).length}
              extra={
                canApprove ? (
                  <>
  <button
                    type="button"
                    className={
                      pendingOnly
                        ? "btn btn-sm btn-primary"
                        : "btn btn-sm btn-outline-secondary"
                    }
                    onClick={() => setPendingOnly((v) => !v)}
                  >
                    بانتظار اعتمادي
                  </button>
                  </>
                ) : undefined
              }
              onClear={() => {
                setSearch("");
                setStatus("");
                setDateFrom("");
                setDateTo("");
              }}
            />

            {/* تصدير القائمة بنفس الفلاتر (من الخادم: أرقام حقيقية وملف عربي). */}
          <div className="row-actions no-print" style={{ marginBottom: "0.5rem" }}>
            <ReportExport
              path="/retail/invoices/"
              query={listUrl().split("?")[1] ?? ""}
              disabled={pendingOnly}
            />
          </div>
          {reservationWarning && <Notice>{reservationWarning}</Notice>}
          {invoices.loading ? (
              <Loading />
            ) : invoices.error ? (
              <ErrorBox message={invoices.error} />
            ) : (invoices.data ?? []).length === 0 ? (
              <EmptyState title="لا توجد فواتير مطابقة." />
            ) : (
              <DataTable
                tableClassName={`table--mobile-cards table-invoices-fixed${showActions ? " sticky-actions table-dense" : ""}`}
                widthsFromCss
                wrapClassName={expandedId ? "table-wrap--expanded" : undefined}
                rowKey={(inv) => inv.id}
                rows={(invoices.data ?? []).filter((row) => !(hideReversed && isReversedRow(row.status)))}
                rowProps={(inv) => rowLinkProps(`/retail/invoices/${inv.id}`, navigate)}
                emptyMessage="لا توجد فواتير بعد."
                columns={[
                  {
                    key: "number",
                    header: "الرقم",
                    className: "col-number",
                    render: (inv) => <Link to={`/retail/invoices/${inv.id}`}>{inv.number ?? inv.id}</Link>,
                  },
                  {
                    key: "date",
                    header: "التاريخ",
                    className: "col-date",
                    // «من كام يوم» بقت سطرًا صغيرًا تحت التاريخ بدل عمود تاسع:
                    // ٩ أعمدة كانت تطلب ١١٢٨px والكارت ١٠٢٥ → الأعمدة تفيض
                    // خارج حدود الكارت على ١٢٨٠. المعيار: الأعمدة الزايدة تنزل
                    // سطرًا ثانويًا لا تمريرًا أفقيًا.
                    render: (inv) => (
                      <span className="cell-stack">
                        <span>{fmtDateDMY(inv.invoice_date)}</span>
                        <span className="cell-stack__sub">{ageDaysAr(daysSince(inv.invoice_date))}</span>
                      </span>
                    ),
                  },
                  // العميل هو العمود المرن (emphasis="name") فيبقى الاسم مقروءًا،
                  // والإجمالي emphasis="total" — الرقم أكبر من الاسم كما في قاعدة
                  // الجداول، والصف يفضل سطرًا واحدًا.
                  { key: "customer", className: "col-customer", header: "العميل", emphasis: "name", render: (inv) => inv.customer_name ?? "—" },
                  {
                    key: "total",
                    className: "col-total",
                    header: "الإجمالي",
                    align: "end",
                    emphasis: "total",
                    render: (inv) => fmtMoney(inv.total),
                  },
                  {
                    key: "paid",
                    header: "المدفوع",
                    align: "end",
                    className: "col-paid",
                    render: (inv) => <span className="text-muted">{fmtMoney(inv.paid_amount ?? 0)}</span>,
                  },
                  {
                    key: "remaining",
                    header: "المتبقي",
                    align: "end",
                    className: "col-remaining",
                    render: (inv) => {
                      const remaining = Number(inv.remaining_amount ?? 0);
                      return remaining > 0 ? fmtMoney(remaining) : "—";
                    },
                  },
                  {
                    key: "status", className: "col-status",
                    header: "الحالة",
                    // سطر واحد دائمًا (قرار أحمد ٢٨/١٢): البادج ثم «· JV-00077».
                    // كان الرقم ينزل سطرًا تحت البادج فيطول الصف؛ العرض من
                    // المحتوى لا ثابت، وnowrap يمنع اللف من غير فايض أفقي.
                    render: (inv) => (
                      <span className="status-inline">
                        <span className="badge" style={STATUS_BADGE[inv.status ?? ""] ?? undefined}>
                          {STATUS_LABELS[inv.status ?? ""] ?? inv.status ?? "—"}
                        </span>
                        {inv.status !== "REVERSED" && <PaymentStatusBadge status={inv.payment_status} />}
                        {inv.reversal_entry_number && (
                          <>
                            <span className="status-inline__sep" aria-hidden="true">·</span>
                            <Link
                              className="status-inline__ref"
                              to={`/accounting/journals?search=${encodeURIComponent(inv.reversal_entry_number)}`}
                              title="القيد العكسي في شاشة القيود"
                            >
                              {inv.reversal_entry_number}
                            </Link>
                          </>
                        )}
                      </span>
                    ),
                  },
                  ...(showActions
                    ? [
                        {
                          key: "actions",
                          header: "إجراءات",
                          /* زر «ترحيل» + «⋯» فقط بعد ما انتقلت بقية الإجراءات
                             للقائمة؛ ١٢rem كانت من عهد الأزرار المفرودة، وكانت
                             تاخد عرض اسم العميل على الشاشات الضيقة. */
                          className: "col-actions",
                          render: (inv: NonNullable<typeof invoices.data>[number]) => (
                                            <RowActions
                                              compact
                                              primary={
                                                <>
                                                  {/* قرار أحمد ٢٨/١٢: الصف زر أساسي واحد («التفاصيل»)
                                                      + «…» فيها الباقي (تعديل · حذف المسودة · ترحيل…)
                                                      — نفس نمط الشيكات، والصف سطر واحد. */}
                                                  <Button variant="outline-primary" size="sm" type="button" onClick={() => void toggleExpand(inv)}
                                                  >
                                                    {expandedId === inv.id ? "إخفاء التفاصيل" : "التفاصيل"}
                                                  </Button>
                                                </>
                                              }
                                            >
                                            {inv.status === "DRAFT" && canEdit && (
                                              <Button variant="outline-secondary" size="sm" type="button" onClick={() => navigate(`/retail/invoices/${inv.id}/edit`)}
                                              >
                                                تعديل
                                              </Button>
                                            )}
                                            {inv.status === "DRAFT" && canDelete && (
                                              <Button variant="outline-danger" size="sm" type="button" disabled={deletingId === inv.id} onClick={() => void deleteDraft(inv)}
                                              >
                                                {deletingId === inv.id ? "جارٍ…" : "حذف المسودة"}
                                              </Button>
                                            )}
                                            {(inv.status === "APPROVED" ||
                                              (inv.status === "DRAFT" && !approvalRequired)) &&
                                              canPost && (
                                                <Button variant="outline-secondary" size="sm" type="button" disabled={busyId === inv.id} onClick={() => void act(inv, "post")}
                                                >
                                                  ترحيل
                                                </Button>
                                              )}
                                            {approvalRequired &&
                                              (inv.status === "DRAFT" || inv.status === "REJECTED") &&
                                              canEdit && (
                                                <Button variant="outline-secondary" size="sm" type="button" disabled={busyId === inv.id} onClick={() => void act(inv, "submit")}
                                                >
                                                  إرسال للاعتماد
                                                </Button>
                                              )}
                                            {approvalRequired &&
                                              inv.status === "PENDING_APPROVAL" &&
                                              canApprove && (
                                                <Button variant="outline-secondary" size="sm" type="button" disabled={busyId === inv.id} onClick={() => void act(inv, "approve")}
                                                >
                                                  اعتماد
                                                </Button>
                                              )}
                                            {inv.status === "APPROVED" && canApprove && (
                                              <Button variant="outline-secondary" size="sm" type="button" disabled={busyId === inv.id} onClick={() => void returnToDraft(inv)}
                                                title="إلغاء الاعتماد وإعادة الفاتورة مسودة للتعديل — يلزم سبب مكتوب"
                                              >
                                                إرجاع لمسودة
                                              </Button>
                                            )}
                                            {inv.status === "POSTED" && canReverse && (
                                              <Button variant="outline-danger" size="sm" type="button" disabled={busyId === inv.id} onClick={() => void reverseWithReason(inv)}
                                              >
                                                عكس
                                              </Button>
                                            )}
                                            {inv.status === "POSTED" &&
                                              canReverse &&
                                              Number(inv.returned_amount ?? 0) > 0 && (
                                                <Button variant="outline-danger" size="sm" type="button" disabled={busyId === inv.id} onClick={() => void reverseWithReturns(inv)}
                                                  title="يعكس المرتجعات المرحّلة أولًا ثم الفاتورة — مرتجع المسودة يبقى كما هو"
                                                >
                                                  عكس مع المرتجعات
                                                </Button>
                                              )}
                                            {canCreate && (
                                              <Button variant="outline-secondary" size="sm" type="button" disabled={busyId === inv.id} onClick={() => void copyInvoice(inv)}
                                                title="نسخ كل البنود والبيانات إلى مسودة جديدة برقم جديد وتاريخ اليوم"
                                              >
                                                {busyId === inv.id ? "جارٍ النسخ…" : "نسخ Copy"}
                                              </Button>
                                            )}
                                            {canView && (
                                            <Button variant="outline-secondary" size="sm" type="button" onClick={() => void openPrintSheet(inv)}
                                            >
                                              طباعة
                                            </Button>
                                            )}
                                            {overLimitId === inv.id && canPost && canApprove && (
                                              <Button variant="outline-danger" size="sm" type="button" disabled={busyId === inv.id} onClick={() => void actOverrideLimit(inv)}
                                                title="تجاوز حد الائتمان صراحةً — يُسجَّل في سجل التدقيق"
                                              >
                                                تجاوز الحد والترحيل
                                              </Button>
                                            )}
                                            {canPost &&
                                              (inv.status === "APPROVED" ||
                                                (inv.status === "DRAFT" && !approvalRequired)) && (
                                                <Button variant="outline-secondary" size="sm" type="button" disabled={busyId === inv.id} onClick={() => openPostFrom(inv)}
                                                  title="صرف المخزون من مخزن غير الافتراضي"
                                                >
                                                  ترحيل من مخزن…
                                                </Button>
                                              )}
                                            </RowActions>
                          ),
                        },
                      ]
                    : []),
                ]}
                renderDetailRow={(inv) =>
                  expandedId === inv.id ? (
                                                  <div className="invoice-detail">
                                                    <p className="muted">
                                                      أنشأها: {inv.created_by_name ?? "—"}
                                                      {inv.approved_by_name
                                                        ? ` — اعتمدها: ${inv.approved_by_name}${
                                                            inv.approved_at
                                                              ? ` (${fmtDateTimeDMY(inv.approved_at)})`
                                                              : ""
                                                          }`
                                                        : ""}
                                                      {inv.due_date
                                                        ? ` — تاريخ الاستحقاق: ${fmtDateDMY(inv.due_date)}`
                                                        : ""}
                                                      {` — طريقة الدفع: ${labelOf(PAYMENT_METHOD_AR, inv.payment_method)}`}
                                                      {inv.payment_status === "partial" &&
                                                      inv.remaining_amount != null
                                                        ? ` — المتبقي: ${fmtMoney(inv.remaining_amount)}`
                                                        : ""}
                                                      {inv.einvoice_status
                                                        ? ` — الفاتورة الإلكترونية: ${
                                                            {
                                                              not_submitted: "لم تُرسل",
                                                              pending: "بانتظار الإرسال",
                                                              accepted: "مقبولة",
                                                              rejected: "مرفوضة",
                                                            }[inv.einvoice_status] ??
                                                            inv.einvoice_status
                                                          }`
                                                        : ""}
                                                      {inv.discount_total != null &&
                                                      Number(inv.discount_total) > 0
                                                        ? ` — الخصم: ${fmtMoney(inv.discount_total)}`
                                                        : ""}
                                                      {inv.currency != null && inv.total_fc != null
                                                        ? ` — بعملة أجنبية: ${fmtMoney(inv.total_fc)} (سعر الصرف ${inv.exchange_rate})`
                                                        : ""}
                                                      {inv.wht_amount != null &&
                                                      Number(inv.wht_amount) > 0
                                                        ? ` — خصم المنبع (${inv.wht_rate}%): ${fmtMoney(inv.wht_amount)}`
                                                        : ""}
                                                    </p>
                                                    {inv.status === "REJECTED" &&
                                                      inv.rejection_reason && (
                                                        <p className="text-danger">
                                                          سبب الرفض: {inv.rejection_reason}
                                                        </p>
                                                      )}
                                                    <DataTable<InvoiceLine>
                                                      rows={inv.lines ?? []}
                                                      searchable={false}
                                                      rowKey={(line, i) => line.id ?? i}
                                                      columns={[
                                                        {
                                                          key: "product",
                                                          header: "المنتج",
                                                          emphasis: "name",
                                                          render: (line) => line.product_name ?? line.product ?? "—",
                                                        },
                                                        {
                                                          key: "quantity",
                                                          header: "الكمية",
                                                          numeric: true,
                                                          render: (line) => line.quantity,
                                                        },
                                                        {
                                                          key: "unit_price",
                                                          header: "السعر",
                                                          numeric: true,
                                                          render: (line) => fmtMoney(line.unit_price ?? 0),
                                                        },
                                                        {
                                                          key: "line_total",
                                                          header: "الإجمالي",
                                                          numeric: true,
                                                          render: (line) =>
                                                            fmtMoney(line.quantity * (line.unit_price ?? 0)),
                                                        },
                                                      ]}
                                                    />
                                                    {inv.status === "PENDING_APPROVAL" &&
                                                      canApprove && (
                                                        <div
                                                          style={{
                                                            display: "flex",
                                                            gap: "0.5rem",
                                                            marginTop: "0.5rem",
                                                          }}
                                                        >
                                                          <input
                                                            type="text"
                                                            placeholder="سبب الرفض (إلزامي)"
                                                            value={rejectReason}
                                                            onChange={(e) =>
                                                              setRejectReason(e.target.value)
                                                            }
                                                            style={{ flex: 1 }}
                                                          />
                                                          <Button variant="outline-danger" size="sm" type="button" disabled={busyId === inv.id} onClick={() => void rejectInvoice(inv)}
                                                          >
                                                            رفض
                                                          </Button>
                                                        </div>
                                                      )}
                                                    {(Number(inv.returned_amount ?? 0) > 0 || Number(inv.discount_amount ?? 0) > 0) && (
                                                      <div className="table-wrap">
                                                      <table className="table" style={{ maxWidth: "22rem" }}>
                                                        <tbody>
                                                          <tr>
                                                            <td>إجمالي الفاتورة</td>
                                                            <td className="num">{fmtMoney(inv.total)}</td>
                                                          </tr>
                                                          {Number(inv.returned_amount ?? 0) > 0 && (
                                                            <tr>
                                                              <td>مرتجع من الفاتورة</td>
                                                              <td className="text-danger num">{fmtMoney(inv.returned_amount ?? 0)}</td>
                                                            </tr>
                                                          )}
                                                          <tr>
                                                            <td>المدفوع على الفاتورة</td>
                                                            <td className="num">{fmtMoney(inv.paid_amount ?? 0)}</td>
                                                          </tr>
                                                          {Number(inv.discount_amount ?? 0) > 0 && (
                                                            <tr>
                                                              <td>مخصوم بمقاصة مطالبة (غير نقدي)</td>
                                                              <td className="num">{fmtMoney(inv.discount_amount ?? 0)}</td>
                                                            </tr>
                                                          )}
                                                          <tr>
                                                            <td>
                                                              <strong>المستحق الصافي</strong>
                                                            </td>
                                                            <td className="num">
                                                              <strong>{fmtMoney(inv.remaining_amount ?? 0)}</strong>
                                                            </td>
                                                          </tr>
                                                          {Number(inv.excess_amount ?? 0) > 0 && (
                                                            <tr>
                                                              <td>رصيد دائن للعميل (دُفع فوق المستحق بعد المرتجع)</td>
                                                              <td className="num">{fmtMoney(inv.excess_amount ?? 0)}</td>
                                                            </tr>
                                                          )}
                                                        </tbody>
                                                      </table>
                                                      </div>
                                                    )}
                                                    <DocumentChatter
                                                      endpoint={`/retail/invoices/${inv.id}/history/`}
                                                      title="سجل الفاتورة"
                                                    />
                                                    <AttachmentsCard
                                                      model="retail.salesinvoice"
                                                      objectId={inv.id}
                                                    />
                                                  </div>
                  ) : null
                }
              />
            )}
          </Card>
        </>
      )}
      {printError && <ErrorBox message={printError} />}
      {postFor && (
        <div className="erp-modal-backdrop" onClick={() => !posting && setPostFor(null)}>
          <div
            className="erp-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="post-invoice-title"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="erp-modal-head">
              <div>
                <h2 id="post-invoice-title">ترحيل الفاتورة {postFor.number ?? postFor.id}</h2>
                <p className="muted small">
                  اختر مخزن الصرف — الأرصدة تُخصم منه، وليس من المخزن الافتراضي للفرع.
                </p>
              </div>
            </div>
            <form className="form-col" onSubmit={submitPostFrom}>
              <label className="field">
                <span>مخزن الصرف</span>
                <select value={postWarehouse} onChange={(e) => setPostWarehouse(e.target.value)}>
                  <option value="">المخزن الافتراضي للفرع</option>
                  {(warehouses.data ?? [])
                    .filter(
                      (w) =>
                        w.is_active !== false &&
                        !w.is_transit &&
                        String(w.branch) === String(postFor.branch),
                    )
                    .map((w) => (
                      <option key={w.id} value={String(w.id)}>
                        {w.name}
                        {w.is_default ? " (افتراضي)" : ""}
                      </option>
                    ))}
                </select>
              </label>
              <ErrorBox message={rowError} />
              <div className="erp-modal-actions">
                <Button variant="primary" type="submit" disabled={posting}>
                  {posting ? "جارٍ الترحيل…" : "ترحيل"}
                </Button>
                <Button variant="primary" type="button" disabled={posting} onClick={() => setPostFor(null)}>
                  إلغاء
                </Button>
              </div>
        </form>
          </div>
        </div>
      )}
      {printSheet && (
        <PrintPreview
          docType="sales_invoice"
          document={printSheet}
          title={printSheet.title}
          onClose={() => setPrintSheet(null)}
        />
      )}
    </div>
  );
}
