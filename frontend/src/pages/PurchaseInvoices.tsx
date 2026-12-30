import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPut,
  companyIdOf,
  fmtMoney,
  type Product,
  type ProductUnit,
  type PurchaseInvoice,
  type PurchaseOrder,
  type TreasuryAccount,
  type WarehouseOption,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import {
  Card,
  CreatePermissionNotice,
  DataTable,
  DocumentStatusBadge,
  ErrorBox,
  Loading,
  PageHeader,
  PaymentStatusBadge,
  useLoad, CreateLink } from "../components/ui";
import { SearchSelect } from "../components/SearchSelect";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { AttachmentsCard } from "../components/Attachments";
import { PrintPreview, type PrintDocument } from "../components/PrintPreview";
import { ReportExport } from "../components/ReportExport";
import { ageDaysAr, daysSince, fmtDateDMY } from "../dates";
import { ShortcutsHelp } from "../components/ShortcutsHelp";
import { focusField, useInvoiceKeyboard } from "../invoiceKeyboard";
import {
  draftLineError,
  emptyPricedLine,
  PriceListSelect,
  PricedLinesEditor,
  formatQty,
  today,
  useDocAction,
  useLookups,
  type PricedLineDraft,
} from "./commercial";
import { DateInput } from "../components/DateInput";
import { InvoiceTotalsBar } from "../components/InvoiceTotalsBar";
import { InvoiceTabPanel, InvoiceTabs, type InvoiceTabKey } from "../components/InvoiceTabs";
import { JournalEntryCard } from "../components/JournalEntryCard";
import { DocumentChatter } from "../components/DocumentChatter";
import { Button } from "../components/Button";
import { RowActions } from "../components/RowActions";
import { rowLinkProps } from "../components/DocumentView";
import { EmptyState } from "../components/EmptyState";

// إذن استلام مرحّل يمكن ربط الفاتورة به (بلا استلام مخزون ثانٍ).
interface GoodsReceiptOption {
  id: number;
  number?: string;
  branch: number;
  supplier: number;
  purchase_order: number;
  purchase_order_number?: string;
  supplier_name?: string;
  status: string;
  lines: {
    id: number;
    purchase_order_line: number;
    product: number;
    product_name?: string;
    received_quantity: string;
    invoiced_quantity: string;
    uninvoiced_quantity: string;
    unit_cost: string;
    /** الوحدة الأساسية وتكلفتها — المتبقي (بالأساس) يُفوتر بها وبسعرها. */
    base_unit?: number | null;
    base_unit_name?: string;
    base_unit_cost?: string;
  }[];
}

const STATUS_OPTIONS = [
  { value: "DRAFT", label: "مسودة" },
  { value: "POSTED", label: "مرحّلة" },
  { value: "REVERSED", label: "معكوسة" },
];

export default function PurchaseInvoicesPage() {
  const [historyDoc, setHistoryDoc] = useState<{ id: number; number?: string | null; display_number?: string | null } | null>(null);
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("purchasing:create");
  const canPost = hasPerm("purchasing:post");
  const canReverse = hasPerm("purchasing:reverse");
  // تعديل مسودة فاتورة الشراء يحتاج purchasing:edit (لا create).
  const canEdit = hasPerm("purchasing:edit");
  const canDelete = hasPerm("purchasing:delete");
  const canView = hasPerm("purchasing:view");
  const showActions = canView || canCreate || canPost || canReverse || canDelete;
  const companyId = companyIdOf(user);
  // ثلاث شاشات: القائمة، فورم جديد، وتعديل مسودة — نفس الفورم بقيم المستند.
  const isNewRoute = Boolean(useMatch("/purchasing/invoices/new"));
  const editId = useMatch("/purchasing/invoices/:id/edit")?.params.id;
  const editing = Boolean(editId);
  const isNew = isNewRoute || editing;
  const navigate = useNavigate();
  const lookups = useLookups(companyId, { treasury: false });
  // وحدات الأصناف: عمود «الوحدة» في سطر فاتورة الشراء (كرتونة/قطعة).
  const productUnits = useLoad<ProductUnit[]>(
    () => apiGet<ProductUnit[]>(`/retail/product-units/?company=${companyId}`),
    [companyId],
  );

  const [formError, setFormError] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  // ورقة فاتورة الشراء تُبنى في الخادم مثل فاتورة البيع (ترويسة الفرع،
  // رمز QR، المبلغ بالحروف) — لا نسخة محلية ناقصة منها.
  const [printSheet, setPrintSheet] = useState<PrintDocument | null>(null);
  const [printError, setPrintError] = useState<string | null>(null);
  const openPrintSheet = async (inv: PurchaseInvoice) => {
    setPrintError(null);
    try {
      const query = companyId ? `?company=${companyId}` : "";
      setPrintSheet(
        await apiGet<PrintDocument>(
          `/printing/documents/purchase_invoice/${inv.id}/${query}`,
        ),
      );
    } catch (err) {
      setPrintError(
        err instanceof Error ? err.message : "تعذّر تجهيز ورقة المستند",
      );
    }
  };
  const [attachInvoice, setAttachInvoice] = useState<PurchaseInvoice | null>(
    null,
  );
  const [supplier, setSupplier] = useState("");
  const [branch, setBranch, defaultBranch] = useDefaultBranch();
  const [paymentMethod, setPaymentMethod] = useState<"CREDIT" | "CASH">("CREDIT");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const cashInvoice = paymentMethod === "CASH";
  const loadCashAccounts = isNew && (editing ? canEdit : canCreate) && cashInvoice && !!companyId && !!branch;
  const treasury = useLoad(async () => {
    if (!loadCashAccounts) return null;
    const accounts = await apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`, { branch });
    return { companyId, branch, accounts };
  }, [loadCashAccounts, companyId, branch]);
  const treasuryData = treasury.data;
  const cashAccountsReady = !treasury.loading && !treasury.error &&
    treasuryData !== null && treasuryData.companyId === companyId && treasuryData.branch === branch;
  const cashAccounts = cashAccountsReady
    ? treasuryData.accounts.filter((account) =>
        account.is_active !== false && (account.branch == null || String(account.branch) === branch),
      )
    : [];
  const cashAccountSelected = cashAccounts.some((account) => String(account.id) === treasuryAccount);
  const changeInvoiceBranch = (nextBranch: string) => {
    if (nextBranch !== branch) setTreasuryAccount("");
    setBranch(nextBranch);
  };
  // مخزن الاستلام (MH-007): فارغ = المخزن الافتراضي للفرع. بلا هذا الحقل
  // كانت الفاتورة المباشرة تستلم في الافتراضي دائمًا ولو للشركة مخزنان.
  const [warehouse, setWarehouse] = useState("");
  // تغيير الفرع يفرّغ مخزن الاستلام: قائمة المخازن تتبع الفرع، وقيمة
  // المستودع القديم كانت تبقى في الحالة وتُرسل مع الفاتورة وهي ليست من
  // مخازن الفرع الجديد (المنتقي يعرض فراغًا والحقل يُرسل رقمًا قديمًا).
  useEffect(() => {
    setWarehouse("");
  }, [branch]);
  // رقم فاتورة الشراء: خانة ظاهرة في الترويسة من أول لحظة (قرار ١٨/١٢).
  // فارغة = الرقم التلقائي عند الترحيل؛ مكتوبة = تُفحص عند الترحيل وترفض
  // لو مكررة. الكتابة اليدوية لمن يملك صلاحية الترحيل.
  const [manualNumber, setManualNumber] = useState("");
  const [invoiceDate, setInvoiceDate] = useState(today());
  // رقم فاتورة المورّد كما كتبه هو — عمود «رقم الفاتورة» في شيت مشتريات
  // إقرار القيمة المضافة. رقم البرنامج (PI-…) لا يعرفه المورّد ولا المصلحة.
  const [supplierInvoiceNumber, setSupplierInvoiceNumber] = useState("");
  // تاريخ الاستحقاق: فارغ = يحدده الخادم من شروط دفع المورد.
  const [dueDate, setDueDate] = useState("");
  const [purchaseOrder, setPurchaseOrder] = useState("");
  const [goodsReceipt, setGoodsReceipt] = useState("");
  const [grnLineToPoLine, setGrnLineToPoLine] = useState<
    Record<number, number>
  >({});
  const [currency, setCurrency] = useState("");
  const [whtRate, setWhtRate] = useState("");
  // قائمة أسعار شراء (الحزمة ب).
  const [priceList, setPriceList] = useState("");
  // ملاحظات حرة على الفاتورة — المسلسل يقبلها والشاشة كانت بلا خانة لها.
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<PricedLineDraft[]>([emptyPricedLine()]);
  // وضع التعديل: المسودة تُحمَّل في الفورم، والمرحّلة والمبنية على مستند آخر
  // لا تُفتح للتعديل (بنودها لقطات من ذلك المستند).
  const [editLoading, setEditLoading] = useState(false);
  useEffect(() => {
    if (!editId) return;
    let cancelled = false;
    setEditLoading(true);
    apiGet<PurchaseInvoice>(`/purchasing/invoices/${editId}/?company=${companyId}`)
      .then((doc) => {
        if (cancelled) return;
        if (doc.status && doc.status !== "DRAFT") {
          setFormError("الفاتورة ليست مسودة — لا تُعدَّل. تُعكس بقيد ثم تُنشأ غيرها.");
          return;
        }
        if (doc.purchase_order || doc.goods_receipt) {
          setFormError(
            "المسودة مبنية على أمر شراء أو إذن استلام — بنودها لقطات منه ولا تُعدَّل. احذفها وأنشئها من المستند.",
          );
          return;
        }
        setManualNumber(doc.number ?? "");
        setSupplierInvoiceNumber(doc.supplier_invoice_number ?? "");
        setInvoiceDate(doc.invoice_date);
        setDueDate(doc.due_date ?? "");
        setPaymentMethod(doc.payment_method ?? "CREDIT");
        setTreasuryAccount(doc.treasury_account == null ? "" : String(doc.treasury_account));
        setSupplier(doc.supplier ? String(doc.supplier) : "");
        setBranch(doc.branch ? String(doc.branch) : "");
        setWarehouse(doc.warehouse ? String(doc.warehouse) : "");
        setCurrency(doc.currency ? String(doc.currency) : "");
        setWhtRate(Number(doc.wht_rate ?? 0) ? String(Number(doc.wht_rate)) : "");
        setPriceList(doc.price_list ? String(doc.price_list) : "");
        setNotes(doc.notes ?? "");
        setLines(
          (doc.lines ?? []).map((line) => ({
            product: String(line.product),
            unit: line.unit ? String(line.unit) : "",
            quantity: Number(line.quantity),
            unit_price: Number(line.unit_cost ?? 0),
            tax_rate: Number(line.tax_rate ?? 0),
            discount_amount: 0,
            link: null,
            batch_number: line.batch_number ?? "",
            expiry_date: line.expiry_date ?? "",
            serial_numbers: (line.serial_numbers ?? []).join(" "),
            price_manual: true,
          })),
        );
      })
      .catch((err) =>
        setFormError(err instanceof Error ? err.message : "تعذّر تحميل المسودة للتعديل"),
      )
      .finally(() => {
        if (!cancelled) setEditLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editId, companyId]);
  // اختصارات الكيبورد والباركود — نفس سلوك شاشة فاتورة البيع.
  const formRef = useRef<HTMLFormElement | null>(null);
  const [helpOpen, setHelpOpen] = useState(false);
  // تاب شاشة الفاتورة: «البنود» مفتوح افتراضيًا، و«بيانات إضافية»
  // و«القيود المحاسبية» بيفتحهم المستخدم.
  const [tab, setTab] = useState<InvoiceTabKey>("lines");
  const postAfterSave = useRef(false);
  // Mirrors purchasing.services.compute_totals: round each line's net and tax
  // to cents before summing. Purchase invoices have no discount field, so the
  // requested discount row accurately stays at zero; withholding is separate.
  const purchaseTotalsPreview = useMemo(() => {
    const subtotalCents = lines.reduce((sum, line) => {
      if (!line.product || !Number.isFinite(line.quantity) || line.quantity <= 0 || !Number.isFinite(line.unit_price) || line.unit_price < 0) return sum;
      return sum + Math.floor(line.quantity * line.unit_price * 100 + 0.500000001);
    }, 0);
    const taxByRate = new Map<string, { rate: number; cents: number }>();
    lines.forEach((line) => {
      if (!line.product || !Number.isFinite(line.quantity) || line.quantity <= 0 || !Number.isFinite(line.unit_price) || line.unit_price < 0) return;
      const netCents = Math.floor(line.quantity * line.unit_price * 100 + 0.500000001);
      const rate = Number.isFinite(line.tax_rate) ? Math.max(0, line.tax_rate) : 0;
      const key = rate.toFixed(4);
      const taxCents = Math.floor((netCents * rate) / 100 + 0.500000001);
      const existing = taxByRate.get(key);
      taxByRate.set(key, { rate, cents: (existing?.cents ?? 0) + taxCents });
    });
    const taxes = [...taxByRate.values()].sort((a, b) => a.rate - b.rate);
    const taxCents = taxes.reduce((sum, tax) => sum + tax.cents, 0);
    // صافي ما قبل الضريبة: لا خصم على مستوى فاتورة الشراء، فهو إجمالي البنود.
    return {
      subtotal: subtotalCents / 100,
      discount: 0,
      beforeTax: subtotalCents / 100,
      taxes,
      taxTotal: taxCents / 100,
      total: (subtotalCents + taxCents) / 100,
    };
  }, [lines]);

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

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    if (dueFilter) q.set("due", dueFilter);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    return `/purchasing/invoices/?${q.toString()}`;
  };
  const invoices = useLoad<PurchaseInvoice[]>(
    () => apiGet<PurchaseInvoice[]>(listUrl()),
    [companyId, debouncedSearch, status, dueFilter, dateFrom, dateTo],
  );
  const orders = useLoad<PurchaseOrder[]>(
    () => apiGet<PurchaseOrder[]>(`/purchasing/orders/?company=${companyId}`),
    [companyId],
  );
  const goodsReceipts = useLoad<GoodsReceiptOption[]>(
    () =>
      apiGet<GoodsReceiptOption[]>(
        `/purchasing/goods-receipts/?company=${companyId}&status=POSTED`,
      ),
    [companyId],
  );
  const reload = async () => {
    invoices.setData(await apiGet<PurchaseInvoice[]>(listUrl()));
  };
  const actions = useDocAction("/purchasing/invoices", reload);
  const [copyingId, setCopyingId] = useState<number | null>(null);

  // Copy: مسودة جديدة بكل البنود والبيانات، برقم جديد وتاريخ الجهاز.
  const copyInvoice = async (inv: PurchaseInvoice) => {
    if (!canCreate) return;
    setCopyingId(inv.id);
    setFormError(null);
    try {
      const clone = await apiPost<PurchaseInvoice>(`/purchasing/invoices/${inv.id}/copy/`, {
        invoice_date: today(),
      });
      await reload();
      window.alert(`اتنسخت الفاتورة مسودة جديدة برقم ${clone.number ?? clone.id} وتاريخ اليوم.`);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر نسخ الفاتورة");
    } finally {
      setCopyingId(null);
    }
  };

  // حذف المسودة من الشاشة: المسودة بلا رقم ولا أثر محاسبي، وحذفها
  // يحرّر ما حُجز عليها. ما بعد الترحيل يُعكس لا يُحذف.
  const deleteDraft = async (inv: PurchaseInvoice) => {
    if (!canDelete) return;
    const label = inv.number ?? `#${inv.id}`;
    if (!window.confirm(`حذف مسودة فاتورة الشراء ${label} نهائيًا؟ لا يمكن التراجع.`)) return;
    setDeletingId(inv.id);
    setFormError(null);
    try {
      await apiDelete(`/purchasing/invoices/${inv.id}/?company=${companyId}`);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف المسودة");
    } finally {
      setDeletingId(null);
    }
  };

  // نسبة ضريبة بند أمر الشراء — إذن الاستلام لا يحملها، وتصفيرها كان
  // ينشئ فاتورة بضريبة أقل من الأمر.
  const poLineTax = (poLineId: number): number => {
    for (const po of orders.data ?? []) {
      const hit = (po.lines ?? []).find((l) => l.id === poLineId);
      if (hit) return Number(hit.tax_rate ?? 0);
    }
    return 0;
  };

  const pickOrder = (orderId: string) => {
    setPurchaseOrder(orderId);
    setGoodsReceipt("");
    setGrnLineToPoLine({});
    if (!orderId) return;
    const po = (orders.data ?? []).find((o) => String(o.id) === orderId);
    if (!po) return;
    setSupplier(String(po.supplier ?? ""));
    // فرع الفاتورة = فرع أمر الشراء (تفريغه كان يترك الفاتورة على فرع
    // المستخدم، وقد يختلف عن فرع الأمر).
    changeInvoiceBranch(po.branch ? String(po.branch) : defaultBranch);
    // بضاعة استُلمت بإذن مرحّل ولم تُفوتر: الفاتورة تُربط بالإذن، فالاستلام
    // تم فعلًا ولا يُستلم ثانيةً (الخدمة ترفض فاتورة مباشرة على مستلم بإذن).
    const coveringGrn = (goodsReceipts.data ?? []).find(
      (g) =>
        String(g.purchase_order) === orderId &&
        (g.lines ?? []).some((l) => Number(l.uninvoiced_quantity) > 0),
    );
    if (coveringGrn) {
      pickGoodsReceipt(String(coveringGrn.id));
      return;
    }
    setLines(
      (po.lines ?? [])
        .map((l) => ({
          l,
          // المتبقي للفوترة = كمية الأمر − المفوتر، لا − المستلم: بضاعة
          // استُلمت بإذن ولم تُفوتر بعد كان «كمية − مستلم» صفرًا فلا تُفوتر.
          remaining: Number(
            l.uninvoiced_quantity ?? Number(l.quantity) - Number(l.received_quantity ?? 0),
          ),
        }))
        // ما فوتر بالكامل لا يُفوتَر ثانية.
        .filter(({ remaining }) => remaining > 0)
        .map(({ l, remaining }) => ({
          product: String(l.product),
          // المتبقي بوحدة بند الأمر: يُفوتر بنفس الوحدة، وإلا صار ١٠ كراتين
          // ١٠ قطع في الفاتورة (المتبقي يُعرض ويُرسل بوحدة البند).
          unit: l.unit ? String(l.unit) : undefined,
          quantity: remaining,
          unit_price: Number(l.unit_cost),
          tax_rate: Number(l.tax_rate),
          discount_amount: 0,
          link: l.id ?? null,
          linkLabel: `متبقي للفوترة ${formatQty(remaining)} من ${formatQty(Number(l.quantity))}`,
        })),
    );
  };

  const pickGoodsReceipt = (grnId: string) => {
    setGoodsReceipt(grnId);
    if (!grnId) {
      setGrnLineToPoLine({});
      return;
    }
    const grn = (goodsReceipts.data ?? []).find((g) => String(g.id) === grnId);
    if (!grn) return;
    setPurchaseOrder(String(grn.purchase_order));
    setSupplier(String(grn.supplier));
    changeInvoiceBranch(String(grn.branch));
    const map: Record<number, number> = {};
    for (const l of grn.lines ?? []) map[l.id] = l.purchase_order_line;
    setGrnLineToPoLine(map);
    setLines(
      (grn.lines ?? [])
        .filter((l) => Number(l.uninvoiced_quantity) > 0)
        .map((l) => ({
          product: String(l.product),
          // المتبقي بالأساس (uninvoiced_quantity أساسية)، فيُفوتر بالوحدة
          // الأساسية وبسعرها — لا سعر وحدة الاستلام على كمية أساسية.
          unit: l.base_unit ? String(l.base_unit) : undefined,
          quantity: Number(l.uninvoiced_quantity),
          unit_price: Number(l.base_unit_cost ?? l.unit_cost),
          // ضريبة الإذن صفر لأن الإذن لا يحمل نسبة: تُؤخذ من بند أمر الشراء.
          tax_rate: poLineTax(Number(l.purchase_order_line)),
          discount_amount: 0,
          link: l.id,
          linkLabel: `مستلم ${l.received_quantity}، مفوتر ${l.invoiced_quantity}`,
        })),
    );
  };

  const warehouses = useLoad<WarehouseOption[]>(
    () =>
      apiGet<WarehouseOption[]>(
        `/warehouses/warehouses/?company=${companyId}${
          branch ? `&branch=${branch}` : ""
        }`,
      ),
    [companyId, branch],
  );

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
      let target = -1;
      setLines((prev) => {
        const emptyIndex = prev.findIndex((row) => !row.product);
        target = emptyIndex >= 0 ? emptyIndex : prev.length;
        const base = emptyIndex >= 0 ? prev : [...prev, emptyPricedLine()];
        return base.map((row, idx) =>
          idx === target
            ? {
                ...row,
                product: String(product.id),
                unit: product.base_unit ? String(product.base_unit) : "",
                quantity: 1,
                unit_price: Number(product.purchase_price ?? product.cost_price ?? 0),
                tax_rate: Number(product.tax_rate ?? 0),
                price_manual: false,
              }
            : row,
        );
      });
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
    onAddLine: () => setLines((prev) => [...prev, emptyPricedLine()]),
    onSave: () => {
      postAfterSave.current = true;
      formRef.current?.requestSubmit();
      // التحقق المدمج قد يمنع submit؛ لا يبقى طلب الترحيل للحفظ التالي.
      postAfterSave.current = false;
    },
    onClearLine: (index) =>
      setLines((prev) => prev.map((row, idx) => (idx === index ? emptyPricedLine() : row))),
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

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const shouldPostAfterSave = postAfterSave.current;
    if (!companyId) return;
    const lineError = draftLineError(lines, { price: true, tax: true });
    if (lineError) return setFormError(lineError);
    const valid = lines.filter((l) => l.product);
    if (!supplier) return setFormError("اختر المورد.");
    if (!branch) return setFormError("اختر الفرع.");
    if (cashInvoice && !cashAccountSelected) return setFormError("اختر حساب الخزينة أو البنك للشراء النقدي.");
    if (valid.length === 0)
      return setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
    setFormError(null);
    setSaving(true);
    try {
      const payload = {
        branch: branch ? Number(branch) : null,
        // فاتورة إذن استلام لا تستلم شيئًا: لا يُرسل مخزن معها.
        warehouse:
          !goodsReceipt && warehouse ? Number(warehouse) : null,
        supplier: supplier ? Number(supplier) : null,
        purchase_order: purchaseOrder ? Number(purchaseOrder) : null,
        goods_receipt: goodsReceipt ? Number(goodsReceipt) : null,
        invoice_date: invoiceDate,
        // رقم مكتوب بيد المستخدم؛ فراغه يعني الرقم التلقائي عند الترحيل.
        number: manualNumber.trim() || undefined,
        supplier_invoice_number: supplierInvoiceNumber.trim(),
        due_date: dueDate || null,
        payment_method: paymentMethod,
        treasury_account: cashInvoice ? Number(treasuryAccount) : null,
        currency: currency ? Number(currency) : null,
        wht_rate: whtRate ? Number(whtRate) : 0,
        price_list: priceList ? Number(priceList) : null,
        notes: notes.trim() || null,
        lines: valid.map((l) => ({
          product: Number(l.product),
          purchase_order_line: goodsReceipt
            ? l.link != null
              ? (grnLineToPoLine[l.link] ?? null)
              : null
            : (l.link ?? null),
          goods_receipt_line: goodsReceipt ? (l.link ?? null) : null,
          unit: l.unit ? Number(l.unit) : null,
          quantity: l.quantity,
          unit_cost: l.unit_price,
          tax_rate: l.tax_rate,
          batch_number: l.batch_number || undefined,
          expiry_date: l.expiry_date || undefined,
          serial_numbers: (l.serial_numbers ?? "")
            .split(/[\s,]+/)
            .map((s) => s.trim())
            .filter(Boolean),
        })),
      };
      // التعديل يمرّ بنفس الحقول على المسودة القائمة (PUT)، والإنشاء كما كان.
      const created = editing
        ? await apiPut<PurchaseInvoice>(`/purchasing/invoices/${editId}/`, payload)
        : await apiPost<PurchaseInvoice>("/purchasing/invoices/", {
            company: companyId,
            ...payload,
          });
      // F9 = حفظ وترحيل: المسودة محفوظة أولًا، وفشل الترحيل لا يضيّعها.
      if (shouldPostAfterSave) {
        if (canPost && created?.id) {
          try {
            await apiPost(`/purchasing/invoices/${created.id}/post/`, {});
          } catch (err) {
            setFormError(
              err instanceof Error
                ? `حُفظت مسودة، وتعذّر الترحيل: ${err.message}`
                : "حُفظت مسودة، وتعذّر الترحيل.",
            );
            await reload();
            navigate("/purchasing/invoices");
            return;
          }
        }
      }
      setLines([emptyPricedLine()]);
      setPurchaseOrder("");
      setGoodsReceipt("");
      setGrnLineToPoLine({});
      setCurrency("");
      setPaymentMethod("CREDIT");
      setTreasuryAccount("");
      setWhtRate("");
      setPriceList("");
      setManualNumber("");
      setNotes("");
      await reload();
      // بعد التعديل نرجع لصفحة عرض الفاتورة، وبعد الإنشاء للقائمة.
      navigate(editing ? `/purchasing/invoices/${editId}` : "/purchasing/invoices");
    } catch (err) {
      setFormError(
        err instanceof Error ? err.message : "تعذّر حفظ فاتورة الشراء",
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={editing ? "تعديل مسودة فاتورة شراء" : isNew ? "فاتورة شراء جديدة" : "فواتير الشراء"}
        subtitle={
          isNew
            ? (editing ? canEdit : canCreate)
              ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا بعد الحفظ"
              : undefined
            : "قائمة فواتير الموردين: اعتمد، رحّل، أو اعكس"
        }
      />
      {dueFilter && (
        <p className="muted">
          مفلتر: الفواتير المتأخرة (تجاوزت الاستحقاق وما زال عليها متبقٍّ) —{" "}
          <Button variant="secondary" type="button" onClick={() => setDueFilter("")}>
            إظهار الكل
          </Button>
        </p>
      )}

      {isNew && (editing ? canEdit : canCreate) && (
        <div className="invoice-create-header" aria-label="حالة الفاتورة">
          <div>
            <span className="invoice-create-caption">رقم المستند</span>
            <strong className="invoice-create-number">الرقم يتحدد عند الترحيل</strong>
          </div>
          <span className="invoice-create-status">مسودة</span>
        </div>
      )}
      {isNew && (editing ? canEdit : canCreate) && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/purchasing/invoices">
            ← رجوع للقائمة
          </Link>
        </div>
      )}
      <ShortcutsHelp open={helpOpen} onClose={() => setHelpOpen(false)} />
      {isNew && !(editing ? canEdit : canCreate) && (
        <CreatePermissionNotice
          subject="فاتورة شراء"
          permission={editing ? "purchasing:edit" : "purchasing:create"}
          returnTo="/purchasing/invoices"
        />
      )}
      {editing && editLoading && <Loading label="جارٍ تحميل المسودة…" />}
      {isNew && !editLoading && (editing ? canEdit : canCreate) && (
        <form className="form-col" onSubmit={submit} ref={formRef}>
          <Card title="بيانات الفاتورة">
            <div className="form-grid invoice-fields-grid invoice-fields-grid--six invoice-six-purchase">
              <label className="field invoice-field-number">
                <span>رقم الفاتورة</span>
                <input
                  type="text"
                  maxLength={32}
                  placeholder="اتركه فارغًا ليأخذ الرقم التالي عند الترحيل"
                  value={manualNumber}
                  onChange={(e) => setManualNumber(e.target.value)}
                  disabled={!canPost}
                  title={
                    canPost
                      ? "رقم تكتبه بنفسك — يُفحص عند الترحيل ويُرفض لو مستخدم"
                      : "كتابة الرقم يدويًا تحتاج صلاحية ترحيل فواتير الشراء"
                  }
                />
                <small className="muted">
                  {canPost
                    ? "بصيغة PI-00042، أو اتركه فارغًا ليأخذ الرقم التالي تلقائيًا عند الترحيل."
                    : "يُرقّم تلقائيًا عند الترحيل."}
                </small>
              </label>
              <label className="field">
                <span>رقم فاتورة المورّد</span>
                <input
                  type="text"
                  maxLength={64}
                  value={supplierInvoiceNumber}
                  onChange={(e) => setSupplierInvoiceNumber(e.target.value)}
                  title="الرقم المكتوب على فاتورة المورّد — يُصدَّر في شيت إقرار القيمة المضافة"
                />
              </label>
              <SearchSelect
                label="المورد"
                className="invoice-field-supplier"
                dataKbd="partner"
                required
                value={supplier}
                onChange={setSupplier}
                emptyLabel={null}
                placeholder="اكتب اسم المورد أو كوده"
                options={(lookups.suppliers.data ?? []).map((s) => ({
                  value: String(s.id),
                  label: s.name,
                  extra: [s.phone, s.tax_number].filter(Boolean).join(" "),
                }))}
              />
              <label className="field invoice-field-branch">
                <span>الفرع *</span>
                <select
                  value={branch}
                  onChange={(e) => changeInvoiceBranch(e.target.value)}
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
              <label className="field invoice-field-date">
                <span>التاريخ *</span>
                <DateInput value={invoiceDate} onChange={(v) => setInvoiceDate(v)} required />
              </label>
              <label className="field invoice-field-due">
                <span>تاريخ الاستحقاق</span>
                <DateInput value={dueDate} onChange={(v) => setDueDate(v)} />
                <small className="muted">فارغ = يُحسب من شروط الدفع المسجلة.</small>
              </label>
              <label className="field invoice-field-payment">
                <span>طريقة الدفع</span>
                <select
                  value={paymentMethod}
                  onChange={(e) => {
                    const method = e.target.value === "CASH" ? "CASH" : "CREDIT";
                    setPaymentMethod(method);
                    if (method === "CREDIT") setTreasuryAccount("");
                  }}
                >
                  <option value="CREDIT">آجل</option>
                  <option value="CASH">نقدي</option>
                </select>
              </label>
            </div>
          </Card>
          {/* شريط التابات تحت الترويسة مباشرة: البنود (مفتوح) · بيانات
              إضافية · القيود المحاسبية — زي أودو. */}
          <InvoiceTabs active={tab} onChange={setTab} idPrefix="purchase-invoice" />
          <InvoiceTabPanel tab="extra" active={tab === "extra"} idPrefix="purchase-invoice">
          <Card title="بيانات إضافية">
            <div className="form-grid invoice-fields-grid invoice-extra-grid purchase-invoice-extra">
              {!goodsReceipt && (
                <label className="field invoice-field-warehouse">
                  <span>مخزن الاستلام</span>
                  <select
                    value={warehouse}
                    onChange={(e) => setWarehouse(e.target.value)}
                  >
                    <option value="">— المخزن الافتراضي للفرع —</option>
                    {(warehouses.data ?? [])
                      .filter((w) => w.is_active !== false && !w.is_transit)
                      .map((w) => (
                        <option key={w.id} value={String(w.id)}>
                          {w.name}
                        </option>
                      ))}
                  </select>
                </label>
              )}
              {cashInvoice && (
                <label className="field invoice-field-treasury">
                  <span>حساب الخزينة / البنك *</span>
                  <select
                    value={cashAccountSelected ? treasuryAccount : ""}
                    onChange={(e) => setTreasuryAccount(e.target.value)}
                    required
                  >
                    <option value="">{!branch ? "اختر الفرع أولًا" : treasury.loading ? "جارٍ تحميل الحسابات…" : "اختر الحساب"}</option>
                    {cashAccounts.map((account) => (
                      <option key={account.id} value={String(account.id)}>{account.name}</option>
                    ))}
                  </select>
                  {branch && treasury.error && !treasury.loading && (
                    <small className="muted">تعذّر تحميل حسابات الخزينة: {treasury.error}</small>
                  )}
                  {cashAccountsReady && cashAccounts.length === 0 && (
                    <small className="muted">لا يوجد حساب خزينة أو بنك نشط متاح لهذا الفرع.</small>
                  )}
                </label>
              )}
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
              </label>
              <label className="field invoice-field-withholding">
                <span>خصم المنبع % (من الصافي قبل الضريبة)</span>
                <input
                  type="number"
                  min="0"
                  max="100"
                  step="0.01"
                  placeholder="0"
                  value={whtRate}
                  onChange={(e) => setWhtRate(e.target.value)}
                />
              </label>
              <label className="field invoice-field-price-list">
                <span>قائمة أسعار الشراء (اختياري)</span>
                <PriceListSelect
                  companyId={companyId}
                  kind="PURCHASE"
                  value={priceList}
                  onChange={setPriceList}
                />
              </label>
              <label className="field invoice-field-notes" style={{ gridColumn: "1 / -1" }}>
                <span>ملاحظات</span>
                <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
              </label>
            </div>
          </Card>
          </InvoiceTabPanel>
          <InvoiceTabPanel tab="lines" active={tab === "lines"} idPrefix="purchase-invoice">
          <Card title="البنود">
            {/* مصدر البنود (أمر الشراء/إذن الاستلام) فوق الجدول اللي يعبّيه:
                مش حقل ترويسة، ومكانه الطبيعي مع السطور. */}
            <div className="form-grid invoice-fields-grid purchase-source-grid">
              <label className="field invoice-field-order">
                <span>أمر الشراء (اختياري — يعبئ البنود)</span>
                <select
                  value={purchaseOrder}
                  onChange={(e) => pickOrder(e.target.value)}
                >
                  <option value="">— بدون أمر شراء —</option>
                  {(orders.data ?? [])
                    .filter(
                      (o) => o.status === "APPROVED" || o.status === "PARTIAL",
                    )
                    .map((o) => (
                      <option key={o.id} value={String(o.id)}>
                        {o.number ?? o.id} — {o.supplier_name ?? ""}
                      </option>
                    ))}
                </select>
              </label>
              <label className="field invoice-field-receipt">
                <span>إذن استلام بضاعة (اختياري — بلا استلام مخزون ثانٍ)</span>
                <select
                  value={goodsReceipt}
                  onChange={(e) => pickGoodsReceipt(e.target.value)}
                >
                  <option value="">— فاتورة مباشرة (تستلم المخزون) —</option>
                  {(goodsReceipts.data ?? []).map((g) => (
                    <option key={g.id} value={String(g.id)}>
                      {g.number ?? g.id} — أمر {g.purchase_order_number ?? ""} —{" "}
                      {g.supplier_name ?? ""}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {goodsReceipt && (
              <p className="muted small">
                فاتورة مرتبطة بإذن استلام: البضاعة في المخزون أصلًا، فالترحيل
                يُقفل حساب 2020 «بضاعة مستلمة لم تُفوتر» مقابل المورّد ولا يستلم
                مخزونًا ثانيةً، ويُرفض فوترة أكثر من المستلم غير المفوتر بالإذن.
                وبلا إذن تبقى الفاتورة مباشرة تستلم عند ترحيلها.
              </p>
            )}
            {currency && (
              <p className="muted small">
                التكاليف تُدخل بعملة الفاتورة؛ سعر الصرف يُؤخذ تلقائيًا من أسعار
                الصرف المسجلة في تاريخ الفاتورة — وإن لم يوجد سعر تُرفض الفاتورة.
              </p>
            )}
            <h3 className="sub-title">سطور الفاتورة</h3>
            <div className="purchase-invoice-lines">
              <PricedLinesEditor
                lines={lines}
                onChange={setLines}
                products={lookups.products.data ?? []}
                priceLabel="تكلفة الوحدة"
                saleMode={false}
                tracking
                priceList={priceList}
                partner={
                  supplier ? { id: supplier, kind: "supplier" } : undefined
                }
                onDate={invoiceDate}
                tableLayout
                barcodeEntry={{ companyId, onError: setFormError }}
                showTotal={false}
                units={productUnits.data ?? []}
              />
            </div>
            <InvoiceTotalsBar
              beforeTax={purchaseTotalsPreview.beforeTax}
              subtotal={purchaseTotalsPreview.subtotal}
              discount={purchaseTotalsPreview.discount}
              taxTotal={purchaseTotalsPreview.taxTotal}
              taxes={purchaseTotalsPreview.taxes.map((tax) => ({ rate: tax.rate, amount: tax.cents / 100 }))}
              total={purchaseTotalsPreview.total}
              ariaLabel="ملخص إجماليات فاتورة الشراء"
            />
          </Card>
          </InvoiceTabPanel>
          <InvoiceTabPanel tab="journal" active={tab === "journal"} idPrefix="purchase-invoice">
            <JournalEntryCard
              sourceType="purchase_invoice"
              sourceId={editId ?? null}
              title="القيود المحاسبية"
            />
          </InvoiceTabPanel>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <button
                type="button"
                className="btn btn-outline-secondary btn-sm"
                onClick={() => setHelpOpen(true)}
                title="اختصارات لوحة المفاتيح (F1)"
              >
                ⌨ الاختصارات
              </button>
              <Button variant="primary" type="submit" disabled={saving || editLoading}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ فاتورة الشراء"}
              </Button>
              <Link
                className="btn btn-outline-secondary"
                to="/purchasing/invoices"
              >
                رجوع للقائمة
              </Link>
            </div>
          </form>
      )}

      {!isNew && (
        <Card title="قائمة فواتير الشراء">
          <ErrorBox message={actions.error} />
          {canCreate && (
            <div style={{ marginBottom: "0.75rem", display: "flex", gap: "0.5rem" }}>
              <CreateLink className="btn btn-primary" to="/purchasing/invoices/new">
                + فاتورة شراء جديدة
              </CreateLink>
              <Link className="btn btn-outline-secondary" to="/import-export?entity=purchase_invoices">
                استيراد Excel
              </Link>
            </div>
          )}
          <ListFilters
            search={search}
            onSearchChange={setSearch}
            searchPlaceholder="ابحث برقم الفاتورة أو اسم المورد…"
            statusOptions={STATUS_OPTIONS}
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
              path="/purchasing/invoices/"
              query={listUrl().split("?")[1] ?? ""}
            />
          </div>
          {invoices.loading ? (
            <Loading />
          ) : invoices.error ? (
            <ErrorBox message={invoices.error} />
          ) : (invoices.data ?? []).length === 0 ? (
            <EmptyState title="لا توجد فواتير شراء بعد." />
          ) : (
              <DataTable<PurchaseInvoice>
                tableClassName="table--mobile-cards table-invoices-fixed"
                widthsFromCss
                rows={(invoices.data ?? []).filter((row) => !(hideReversed && isReversedRow(row.status)))}
                rowKey={(inv) => inv.id}
                searchable={false}
                rowProps={(inv) => rowLinkProps(`/purchasing/invoices/${inv.id}`, navigate)}
                columns={[
                  {
                    key: "number",
                    header: "الرقم",
                    className: "col-number nowrap",
                    render: (inv) => (
                      <Link to={`/purchasing/invoices/${inv.id}`}>{inv.number ?? inv.id}</Link>
                    ),
                  },
                  {
                    key: "invoice_date",
                    header: "التاريخ",
                    date: true,
                    className: "col-date",
                    // «من كام يوم» سطر صغير تحت التاريخ بدل عمود تاسع (نفس
                    // قرار قائمة المبيعات ٢٨/١٢): الجدول يدخل الكارت على ١٢٨٠.
                    render: (inv) => (
                      <span className="cell-stack">
                        <span>{fmtDateDMY(inv.invoice_date)}</span>
                        <span className="cell-stack__sub">{ageDaysAr(daysSince(inv.invoice_date))}</span>
                      </span>
                    ),
                  },
                  {
                    key: "supplier", className: "col-customer",
                    header: "المورد",
                    emphasis: "name",
                    render: (inv) => inv.supplier_name ?? "—",
                  },
                  {
                    key: "total", className: "col-total",
                    header: "الإجمالي",
                    numeric: true,
                    render: (inv) => (
                      <>
                        {fmtMoney(inv.total ?? 0)}
                        {inv.currency != null &&
                          inv.total_fc != null &&
                          Number(inv.exchange_rate ?? 1) !== 1 && (
                            <div className="muted" style={{ fontSize: "0.8rem" }}>
                              بعملة أجنبية: {fmtMoney(inv.total_fc)} (سعر {inv.exchange_rate})
                            </div>
                          )}
                        {inv.wht_amount != null && Number(inv.wht_amount) > 0 && (
                          <div className="muted" style={{ fontSize: "0.8rem" }}>
                            خصم منبع ({inv.wht_rate}%): {fmtMoney(inv.wht_amount)}
                          </div>
                        )}
                      </>
                    ),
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
                    // سطر واحد دائمًا: البادج ثم «· JV-00091» (نفس قرار قائمة
                    // المبيعات ٢٨/١٢) — العرض من المحتوى لا ثابت.
                    render: (inv) => (
                      <span className="status-inline">
                        <DocumentStatusBadge status={inv.status} />
                        {/* الفاتورة المعكوسة ما بتعرضش حالة السداد: البادج
                            «—» بين «معكوسة» ورقم القيد كان يلوّث السطر. */}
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
                          key: "actions", className: "col-actions",
                          header: "إجراءات",
                          render: (inv: PurchaseInvoice) => (
                            <RowActions
                              compact
                              primary={
                                <>
                                  {/* قرار أحمد ٢٨/١٢: زر أساسي واحد («تفاصيل») + «…»
                                      فيها الباقي (تعديل · حذف المسودة · ترحيل…) — الصف سطر واحد. */}
                                  {canView && (
                                    <Button variant="outline-primary" size="sm" type="button" onClick={() => navigate(`/purchasing/invoices/${inv.id}`)}>
                                      تفاصيل
                                    </Button>
                                  )}
                                </>
                              }
                            >
                              {canEdit && inv.status === "DRAFT" && (
                                <Button variant="outline-secondary" size="sm" type="button" onClick={() => navigate(`/purchasing/invoices/${inv.id}/edit`)}>
                                  تعديل
                                </Button>
                              )}
                              {canDelete && inv.status === "DRAFT" && (
                                <Button variant="outline-danger" size="sm" type="button" disabled={deletingId === inv.id} onClick={() => void deleteDraft(inv)}>
                                  {deletingId === inv.id ? "جارٍ…" : "حذف المسودة"}
                                </Button>
                              )}
                              {canReverse && inv.status === "POSTED" && (
                                <Button variant="outline-danger" size="sm" type="button" disabled={actions.busy(inv.id)} onClick={() => void actions.act(inv.id, "reverse", inv.number)}>
                                  عكس
                                </Button>
                              )}
                              {canPost && inv.status === "DRAFT" && (
                                <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(inv.id)} onClick={() => void actions.act(inv.id, "post", inv.number)}>
                                  ترحيل
                                </Button>
                              )}
                              {canCreate && (
                                <Button variant="outline-secondary" size="sm" type="button" disabled={copyingId === inv.id} onClick={() => void copyInvoice(inv)} title="نسخ كل البنود والبيانات إلى مسودة جديدة برقم جديد وتاريخ اليوم">
                                  {copyingId === inv.id ? "جارٍ النسخ…" : "نسخ Copy"}
                                </Button>
                              )}
                              {canView && (
                                <>
                                  <Button variant="outline-secondary" size="sm" type="button" onClick={() => void openPrintSheet(inv)}>
                                    طباعة
                                  </Button>
                                  <Button variant="outline-secondary" size="sm" type="button" onClick={() => setAttachInvoice(attachInvoice?.id === inv.id ? null : inv)}>
                                    مرفقات
                                  </Button>
                                </>
                              )}
                              <Button variant="outline-secondary" size="sm" type="button" onClick={() => setHistoryDoc(historyDoc?.id === inv.id ? null : inv)}>
                                سجل
                              </Button>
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
      {attachInvoice && (
        <Card
          title={`مرفقات فاتورة الشراء ${attachInvoice.number ?? attachInvoice.id}`}
        >
          <AttachmentsCard
            model="purchasing.purchaseinvoice"
            objectId={attachInvoice.id}
          />
          <div className="form-actions">
            <Button variant="outline-secondary" type="button" onClick={() => setAttachInvoice(null)}
            >
              إغلاق
            </Button>
          </div>
        </Card>
      )}
      {historyDoc && (
        <Card title={`سجل فاتورة الشراء رقم ${historyDoc.number ?? historyDoc.id}`}>
          <DocumentChatter endpoint={`/purchasing/invoices/${historyDoc.id}/history/`} title="" />
          <div className="form-actions">
            <Button variant="outline-secondary" type="button" onClick={() => setHistoryDoc(null)}>
              إغلاق
            </Button>
          </div>
        </Card>
      )}
      <ErrorBox message={printError} />
      {printSheet && (
        <PrintPreview
          docType="purchase_invoice"
          document={printSheet}
          title={printSheet.title}
          onClose={() => setPrintSheet(null)}
        />
      )}
    </div>
  );
}
