import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  apiGet,
  apiPost,
  companyIdOf,
  getActiveBranch,
  fmtMoney,
  type PosSession,
  type Product,
  type ProductBatch,
  type ProductSerial,
  type SalesInvoice,
  type WarehouseOption,
  type ZReport,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { statusAr, today, useLookups } from "./commercial";
import {
  buildPosItems,
  buildPosPreviewItems,
  linesMissingTracking,
  buildPriceOverrides,
  normalizeInvoiceDiscount,
  normalizeLineDiscount,
  normalizeQuantity,
  type PosCartLine,
} from "./posCart";
import { ReportExport } from "../components/ReportExport";
import { PosTrackingPicker, type TrackingChoice } from "../components/PosTrackingPicker";
import { DateInput } from "../components/DateInput";

import { fmtDateDMY } from "../dates";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { SearchSelect } from "../components/SearchSelect";

type CartLine = PosCartLine & { product: Product };

interface PosPreview {
  lines: {
    product: number;
    name: string;
    quantity: string;
    unit_price: string;
    tax_rate: string;
    discount_amount: string;
    line_total: string;
  }[];
  subtotal: string;
  discount_total: string;
  tax_total: string;
  total: string;
}

export default function PosPage() {
  const { user } = useAuth();
  const { hasPerm, loading: permLoading } = usePermissions();
  const canSell = hasPerm("retail:post");
  const canCreateSession = hasPerm("retail:create");
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [barcode, setBarcode] = useState("");
  const [search, setSearch] = useState("");
  const [cart, setCart] = useState<CartLine[]>([]);
  const [invoiceDiscount, setInvoiceDiscount] = useState(0);
  // سبب تعديل السعر/الخصم: إلزامي على الخادم لأي تعديل ويُسجَّل في التدقيق (LM-001).
  const [overrideReason, setOverrideReason] = useState("");
  const [paymentMethod, setPaymentMethod] = useState("CASH");
  // خطأ سطر الدفع يظهر تحت حقول الدفع نفسها، لا في صندوق الخطأ العام أعلى
  // الصفحة: المستخدم يقرأ سبب الرفض بجوار الطريقة والحساب الذين سبّباه.
  const [paymentError, setPaymentError] = useState("");
  const [customer, setCustomer] = useState("");
  const [bankAccount, setBankAccount] = useState("");
  const [cashAmount, setCashAmount] = useState("");
  const [bankAmount, setBankAmount] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<SalesInvoice | null>(null);
  const [busy, setBusy] = useState(false);
  // نافذة اختيار التشغيلة/السيريالات: تُفتح عند إضافة صنف متتبع أو «تغيير».
  const [trackingFor, setTrackingFor] = useState<{
    product: Product;
    mode: "BATCH" | "SERIAL";
    batches: ProductBatch[];
    serials: ProductSerial[];
    loading: boolean;
    error: string | null;
    initialBatch?: number;
    initialSerials?: string[];
    initialQuantity: number;
  } | null>(null);

  // Session — الفرع يبدأ بالفرع النشط في الترويسة (كان فاضيًا في كل مرة)
  const [sessBranch, setSessBranch] = useState(() => {
    const active = getActiveBranch();
    if (active && active !== "all") return active;
    return user?.branch ? String(user.branch) : "";
  });
  const [sessTreasury, setSessTreasury] = useState("");
  const [openingBalance, setOpeningBalance] = useState("0");
  const [sessError, setSessError] = useState<string | null>(null);
  const [countedCash, setCountedCash] = useState("");
  const [closedInfo, setClosedInfo] = useState<PosSession | null>(null);

  // Z-report
  const [zBranch, setZBranch] = useState("");
  const [zDate, setZDate] = useState(today());
  const [zReport, setZReport] = useState<ZReport | null>(null);
  const [zError, setZError] = useState<string | null>(null);
  const [zLoading, setZLoading] = useState(false);

  const barcodeRef = useRef<HTMLInputElement>(null);

  const activeBranch = getActiveBranch();
  const sessionsUrl = `/retail/pos-sessions/?company=${companyId}`;
  const loadSessions = () => apiGet<PosSession[]>(sessionsUrl, { branch: activeBranch ?? undefined });
  const sessions = useLoad<PosSession[]>(loadSessions, [companyId, activeBranch]);
  const openSessions = useMemo(
    () => (sessions.data ?? []).filter((session) =>
      session.status === "OPEN" && (!activeBranch || activeBranch === "all" || String(session.branch) === activeBranch),
    ),
    [sessions.data, activeBranch],
  );
  // نفس نطاق الفرع في المنتقي وفي الجلسة المستخدمة للبيع والإغلاق.
  // في وضع كل الفروع، أكثر من جلسة مفتوحة يتطلب اختيارًا صريحًا.
  const [pickedSessionId, setPickedSessionId] = useState("");
  const pickedSession = openSessions.find((session) => String(session.id) === pickedSessionId);
  const openSession = pickedSession ?? (openSessions.length === 1 ? openSessions[0] : null);

  // مخزن الصرف: الافتراضي للفرع، أو مخزن آخر لنفس الفرع. بلا اختيار
  // يرحّل الخادم من الافتراضي — ووجود أرصدة في مخزن ثانٍ يجعل البيع منه ضروريًا.
  const [warehouseId, setWarehouseId] = useState("");
  const warehouses = useLoad<WarehouseOption[]>(
    () => apiGet<WarehouseOption[]>(`/warehouses/warehouses/?company=${companyId}`),
    [companyId],
  );
  const branchWarehouses = useMemo(
    () =>
      (warehouses.data ?? []).filter(
        (w) =>
          w.is_active !== false &&
          !w.is_transit &&
          (!openSession || String(w.branch) === String(openSession.branch)),
      ),
    [warehouses.data, openSession],
  );

  const products = lookups.products.data ?? [];
  const searchResults = useMemo(() => {
    const q = search.trim();
    if (!q) return [];
    return products
      .filter(
        (p) =>
          p.name.includes(q) ||
          (p.barcode ?? "").includes(q) ||
          (p.sku ?? "").includes(q),
      )
      .slice(0, 8);
  }, [search, products]);

  // الإجماليات من السيرفر (FE-04): نفس معادلة الترحيل، لا نسخة محلية منها.
  const [preview, setPreview] = useState<PosPreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  // «قديمة»: تغيّرت السلة ولم يصل رد الخادم بعد. البيع بها كان يرسل دفعات
  // بمبلغ المعاينة القديم مع بنود جديدة.
  const [previewStale, setPreviewStale] = useState(false);
  const canOverridePrice = hasPerm("retail:approve");
  // أي تعديل سعر/ضريبة أو خصم بند أو خصم فاتورة يحتاج سببًا مكتوبًا.
  const needsOverrideReason =
    cart.some((l) => l.override_price !== undefined || Number(l.discount_amount) > 0) || invoiceDiscount > 0;

  useEffect(() => {
    if (!companyId || cart.length === 0) {
      setPreview(null);
      setPreviewError(null);
      return;
    }
    let cancelled = false;
    setPreviewStale(true);
    const timer = window.setTimeout(() => {
      apiPost<PosPreview>("/retail/pos-preview/", {
        company: companyId,
        customer: customer ? Number(customer) : null,
        items: buildPosPreviewItems(cart),
        price_overrides: buildPriceOverrides(cart),
        invoice_discount: invoiceDiscount || 0,
        warehouse: warehouseId ? Number(warehouseId) : null,
      })
        .then((data) => {
          if (cancelled) return;
          setPreview(data);
          setPreviewError(null);
          setPreviewStale(false);
        })
        .catch((err: unknown) => {
          if (cancelled) return;
          setPreview(null);
          setPreviewError(err instanceof Error ? err.message : "تعذّر حساب الإجماليات");
        });
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [cart, customer, invoiceDiscount, companyId]);

  const subtotal = preview ? Number(preview.subtotal) : 0;
  const discountTotal = preview ? Number(preview.discount_total) : 0;
  const taxTotal = preview ? Number(preview.tax_total) : 0;
  const total = preview ? Number(preview.total) : 0;
  const lineTotals = (preview?.lines ?? []).map((line) => Number(line.line_total));

  const openTracking = async (product: Product, existing?: CartLine) => {
    const mode = product.tracking_mode === "SERIAL" ? "SERIAL" : "BATCH";
    setTrackingFor({
      product,
      mode,
      batches: [],
      serials: [],
      loading: true,
      error: null,
      initialBatch: existing?.batch,
      initialSerials: existing?.serial_numbers,
      initialQuantity: existing?.quantity ?? 1,
    });
    try {
      const qs = `company=${companyId}&product=${product.id}`;
      if (mode === "BATCH") {
        const batches = await apiGet<ProductBatch[]>(`/retail/batches/?${qs}`);
        setTrackingFor((prev) => (prev && prev.product.id === product.id ? { ...prev, batches, loading: false } : prev));
      } else {
        const serials = await apiGet<ProductSerial[]>(`/retail/serials/?${qs}&status=AVAILABLE`);
        setTrackingFor((prev) => (prev && prev.product.id === product.id ? { ...prev, serials, loading: false } : prev));
      }
    } catch (err) {
      setTrackingFor((prev) =>
        prev && prev.product.id === product.id
          ? { ...prev, loading: false, error: err instanceof Error ? err.message : "تعذّر تحميل الاختيارات" }
          : prev,
      );
    }
  };

  const confirmTracking = (choice: TrackingChoice) => {
    if (!trackingFor) return;
    const { product } = trackingFor;
    setCart((prev) => {
      const others = prev.filter((l) => l.product.id !== product.id);
      const patch: Partial<CartLine> = {
        quantity: choice.quantity,
        batch: choice.batch,
        batch_label: trackingFor.batches.find((b) => b.id === choice.batch)?.batch_number,
        serial_numbers: choice.serialNumbers,
      };
      const existing = prev.find((l) => l.product.id === product.id);
      if (existing) {
        return prev.map((l) => (l.product.id === product.id ? { ...l, ...patch } : l));
      }
      return [...others, { product, quantity: choice.quantity, discount_amount: 0, ...patch }];
    });
    setTrackingFor(null);
  };

  const addProduct = (p: Product, qty = 1) => {
    if (p.tracking_mode === "BATCH" || p.tracking_mode === "SERIAL") {
      const existing = cart.find((l) => l.product.id === p.id);
      void openTracking(p, existing);
      return;
    }
    setCart((prev) => {
      const hit = prev.find((l) => l.product.id === p.id);
      if (hit) {
        return prev.map((l) =>
          l.product.id === p.id ? { ...l, quantity: l.quantity + qty } : l,
        );
      }
      return [
        ...prev,
        {
          product: p,
          quantity: normalizeQuantity(qty),
          discount_amount: 0,
        },
      ];
    });
  };

  const setCartLine = (id: number, patch: Partial<CartLine>) =>
    setCart((prev) => prev.map((l) => (l.product.id === id ? { ...l, ...patch } : l)));

  // تغيير كمية بند متتبع يُصفّر اختياره: التشغيلة/السيريالات تُختار
  // للكمية التي ستُباع، فلا يبقى اختيار قديم على كمية جديدة.
  const changeQuantity = (line: CartLine, quantity: number) => {
    const tracked = line.product.tracking_mode === "BATCH" || line.product.tracking_mode === "SERIAL";
    setCartLine(line.product.id, tracked ? { quantity, batch: undefined, serial_numbers: [] } : { quantity });
  };

  const removeLine = (id: number) =>
    setCart((prev) => prev.filter((l) => l.product.id !== id));

  const focusBarcode = () => barcodeRef.current?.focus();

  const submitBarcode = async (e: FormEvent) => {
    e.preventDefault();
    const code = barcode.trim();
    if (!code || !companyId) return;
    setError(null);
    try {
      const found = await apiGet<Product[]>(
        `/retail/products/?company=${companyId}&barcode=${encodeURIComponent(code)}`,
      );
      if (found.length === 0) {
        setError(`لا يوجد منتج بالباركود ${code}.`);
      } else {
        addProduct(found[0]);
        setBarcode("");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر البحث بالباركود");
    } finally {
      focusBarcode();
    }
  };

  const submitSearch = async (e: FormEvent) => {
    e.preventDefault();
    const q = search.trim();
    if (!q || !companyId) return;
    setError(null);
    try {
      const found = await apiGet<Product[]>(
        `/retail/products/?company=${companyId}&search=${encodeURIComponent(q)}`,
      );
      if (found.length === 0) {
        setError(`لا توجد منتجات مطابقة لـ «${q}».`);
      } else {
        addProduct(found[0]);
        setSearch("");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر البحث");
    } finally {
      focusBarcode();
    }
  };

  const openSessionSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!sessBranch) return setSessError("اختر الفرع.");
    if (!sessTreasury) return setSessError("اختر حساب الخزينة.");
    setSessError(null);
    try {
      await apiPost<PosSession>("/retail/pos-sessions/", {
        company: companyId,
        branch: sessBranch ? Number(sessBranch) : null,
        treasury_account: sessTreasury ? Number(sessTreasury) : null,
        opening_balance: Number(openingBalance) || 0,
      });
      sessions.setData(await loadSessions());
    } catch (err) {
      setSessError(err instanceof Error ? err.message : "تعذّر فتح الجلسة");
    }
  };

  const closeSession = async () => {
    if (!openSession || !companyId) return;
    if (countedCash === "") return setSessError("أدخل النقدية المعدودة.");
    if (Number(countedCash) < 0) return setSessError("النقدية المعدودة لا تكون سالبة.");
    if (
      !window.confirm(
        `إغلاق وردية نقطة البيع بالنقدية المعدودة ${fmtMoney(Number(countedCash) || 0)}؟ الإغلاق نهائي ولا تُفتح الوردية مرة أخرى.`,
      )
    )
      return;
    setSessError(null);
    try {
      const closed = await apiPost<PosSession>(
        `/retail/pos-sessions/${openSession.id}/close/`,
        { counted_cash: Number(countedCash) },
      );
      setClosedInfo(closed);
      setCountedCash("");
      sessions.setData(await loadSessions());
    } catch (err) {
      setSessError(err instanceof Error ? err.message : "تعذّر إغلاق الجلسة");
    }
  };

  const loadZ = async () => {
    if (!companyId) return;
    const branchId = zBranch || (openSession ? String(openSession.branch) : "");
    if (!branchId) return setZError("اختر الفرع لتقرير الإغلاق.");
    setZError(null);
    setZLoading(true);
    try {
      const rep = await apiGet<ZReport>(
        `/retail/z-report/?company=${companyId}&branch=${branchId}&date=${zDate}`,
      );
      setZReport(rep);
    } catch (err) {
      setZError(err instanceof Error ? err.message : "تعذّر جلب تقرير الإغلاق");
    } finally {
      setZLoading(false);
    }
  };

  const submitSale = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!openSession) return setError("افتح جلسة نقطة بيع أولًا.");
    if (cart.length === 0) return setError("أضف منتجًا واحدًا على الأقل.");
    if (!preview || previewStale) return setError("انتظر تحديث الإجماليات من الخادم قبل إتمام البيع.");
    if (total <= 0) return setError("الإجمالي يجب أن يكون أكبر من صفر.");
    if (needsOverrideReason && overrideReason.trim().length < 3) {
      return setError("اكتب سبب تعديل السعر/الخصم (٣ أحرف على الأقل) — يُسجَّل في سجل التدقيق.");
    }

    const sessionTreasury = openSession.treasury_account;
    let payments: { treasury_account: number; method: string; amount: number }[] = [];
    let treasuryAccount: number | null = null;
    if (paymentMethod === "CASH") {
      const acc = Number(sessionTreasury);
      if (!acc) return setError("اختر حساب الخزينة للنقدية.");
      treasuryAccount = acc;
      payments = [{ treasury_account: acc, method: "CASH", amount: total }];
    } else if (paymentMethod === "BANK") {
      const acc = Number(bankAccount || sessionTreasury);
      if (!acc) return setError("اختر حساب البنك.");
      treasuryAccount = acc;
      payments = [{ treasury_account: acc, method: "BANK", amount: total }];
    } else if (paymentMethod === "MIXED") {
      const cash = Number(cashAmount);
      const bank = Number(bankAmount);
      if (!bankAccount) return setError("اختر حساب البنك.");
      if (!(cash > 0) || !(bank > 0)) return setError("أدخل مبلغي النقدية والبنك.");
      if (Math.abs(cash + bank - total) > 0.01)
        return setError(`مجموع النقدية والبنك (${fmtMoney(cash + bank)}) لا يساوي الإجمالي (${fmtMoney(total)}).`);
      payments = [
        { treasury_account: Number(sessionTreasury), method: "CASH", amount: cash },
        { treasury_account: Number(bankAccount), method: "BANK", amount: bank },
      ];
    }
    // CREDIT: no payments.

    const missing = linesMissingTracking(cart);
    if (missing.length > 0) {
      return setError(
        `اختر التشغيلة/السيريالات أولًا للأصناف: ${missing.map((l) => l.product.name).join("، ")}`,
      );
    }
    setError(null);
    setBusy(true);
    try {
      const inv = await apiPost<SalesInvoice>("/retail/pos-sale/", {
        company: companyId,
        branch: openSession.branch,
        customer: customer ? Number(customer) : null,
        payment_method: paymentMethod,
        treasury_account: treasuryAccount,
        items: buildPosItems(cart),
        price_overrides: buildPriceOverrides(cart),
        payments,
        invoice_discount: invoiceDiscount || 0,
        warehouse: warehouseId ? Number(warehouseId) : null,
        override_reason: needsOverrideReason ? overrideReason.trim() : null,
      });
      // Receipt data with company header for printing.
      try {
        const rec = await apiGet<SalesInvoice>(`/retail/invoices/${inv.id}/receipt/`);
        setReceipt(rec);
      } catch {
        setReceipt(inv);
      }
      setCart([]);
      setInvoiceDiscount(0);
      setOverrideReason("");
      setCashAmount("");
      setBankAmount("");
      setCustomer("");
    } catch (err) {
      const message = err instanceof Error ? err.message : "تعذّر إتمام البيع";
      if (message.includes("طريقة الدفع")) {
        setPaymentError(message);
        setError("");
      } else {
        setError(message);
        setPaymentError("");
      }
    } finally {
      setBusy(false);
    }
  };

  const newSale = () => {
    setReceipt(null);
    focusBarcode();
  };

  // الحساب كان يبدأ فاضيًا أيضًا: نختار صندوق نقدية الفرع المختار تلقائيًا
  // (ولا نمسّ اختيار المستخدم لو اختار بنفسه).
  useEffect(() => {
    if (sessTreasury || !sessBranch) return;
    const accounts = lookups.treasury.data ?? [];
    if (accounts.length === 0) return;
    const inBranch = accounts.filter((a) => String(a.branch ?? "") === sessBranch);
    const cash = inBranch.find((a) => a.kind === "CASH");
    const pick = cash ?? inBranch[0];
    if (pick) setSessTreasury(String(pick.id));
  }, [sessBranch, sessTreasury, lookups.treasury.data]);

  // excludeId: حساب مستبعد من القائمة — في الدفع المختلط يُستبعد حساب
  // خزينة الجلسة لأنه درج النقدية نفسه؛ اختياره كحساب بنك كان يُرفض بـ400.
  // kindFilter: حساب البنك لا يعرض إلا حسابات بنكية. عرض حساب نقدي هنا كان
  // يسمح بدفعة «بنك» على الدرج: تزيد رصيده ولا تحتسبها الوردية.
  const treasuryOptions = (
    value: string,
    onChange: (v: string) => void,
    placeholder: string,
    excludeId?: string,
    kindFilter?: string,
  ) => (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{placeholder}</option>
      {(lookups.treasury.data ?? [])
        .filter((t) => !excludeId || String(t.id) !== excludeId)
        .filter((t) => !kindFilter || t.kind === kindFilter)
        .map((t) => (
        <option key={t.id} value={String(t.id)}>
          {t.name} ({t.kind})
        </option>
      ))}
    </select>
  );

  return (
    <div>
      <PageHeader title="نقطة البيع (POS)" subtitle="بيع سريع بالباركود أو البحث — افتح جلسة أولًا ثم بِع" />

      {/* Session card */}
      <Card title="جلسة نقطة البيع">
        {sessions.loading ? (
          <Loading />
        ) : sessions.error ? (
          <ErrorBox message={sessions.error} />
        ) : openSessions.length > 1 && !pickedSession ? (
          <div className="form-grid">
            <label className="field">
              <span>أكثر من جلسة مفتوحة — اختر جلسة هذه الوردية *</span>
              <select
                value={pickedSessionId}
                onChange={(e) => setPickedSessionId(e.target.value)}
              >
                <option value="">— اختر الجلسة —</option>
                {openSessions.map((s) => (
                  <option key={s.id} value={String(s.id)}>
                    {s.branch_name ?? s.branch} —{" "}
                    {s.treasury_account_name ?? "بلا خزينة"} — افتتاح{" "}
                    {fmtMoney(s.opening_balance)}
                  </option>
                ))}
              </select>
            </label>
          </div>
        ) : openSession ? (
          <div>
            <p>
              جلسة مفتوحة — الفرع: <strong>{openSession.branch_name ?? openSession.branch}</strong>
              {" — "}الخزينة: <strong>{openSession.treasury_account_name ?? "—"}</strong>
              {" — "}رصيد الافتتاح: <strong>{fmtMoney(openSession.opening_balance)}</strong>
            </p>
            {branchWarehouses.length > 1 && (
              <div className="form-grid">
                <label className="field">
                  <span>مخزن الصرف</span>
                  <select value={warehouseId} onChange={(e) => setWarehouseId(e.target.value)}>
                    <option value="">المخزن الافتراضي للفرع</option>
                    {branchWarehouses.map((w) => (
                      <option key={w.id} value={String(w.id)}>
                        {w.name}
                        {w.is_default ? " (افتراضي)" : ""}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            )}
            {canSell && (
              <div className="form-grid">
                <label className="field">
                  <span>النقدية المعدودة عند الإغلاق</span>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    value={countedCash}
                    onChange={(e) => setCountedCash(e.target.value)}
                  />
                </label>
                <div className="form-actions">
                  <Button variant="outline-secondary" type="button" onClick={() => void closeSession()}>
                    إغلاق الجلسة
                  </Button>
                </div>
              </div>
            )}
            {closedInfo && (
              <div className="success-box">
                أُغلقت الجلسة — المتوقع: {fmtMoney(closedInfo.expected_cash ?? 0)}،
                المعدود: {fmtMoney(closedInfo.counted_cash ?? 0)}،
                الفرق: {fmtMoney(closedInfo.cash_difference ?? 0)}
              </div>
            )}
          </div>
        ) : canCreateSession ? (
          <form className="form-grid" onSubmit={openSessionSubmit}>
            <label className="field">
              <span>الفرع *</span>
              <select value={sessBranch} onChange={(e) => setSessBranch(e.target.value)} required>
                <option value="">— اختر الفرع —</option>
                {(lookups.branches.data ?? []).map((b) => (
                  <option key={b.id} value={String(b.id)}>{b.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>حساب الخزينة *</span>
              {treasuryOptions(sessTreasury, setSessTreasury, "— اختر الحساب —")}
            </label>
            <label className="field">
              <span>رصيد الافتتاح</span>
              <input type="number" step="0.01" min="0" value={openingBalance} onChange={(e) => setOpeningBalance(e.target.value)} />
            </label>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit">فتح جلسة</button>
            </div>
          </form>
        ) : permLoading ? (
          <Loading label="جارٍ التحقق من الصلاحيات…" />
        ) : (
          <EmptyState title="لا توجد جلسة مفتوحة، وليس لديك صلاحية فتح جلسة." />
        )}
        <ErrorBox message={sessError} />
      </Card>

      {receipt ? (
        <Card title="الإيصال">
          <div className="receipt">
            <h3>{receipt.company_name ?? "فاتورة بيع"}</h3>
            {receipt.company_tax_number && <p className="muted small">الرقم الضريبي: {receipt.company_tax_number}</p>}
            {receipt.company_phone && <p className="muted small">هاتف: {receipt.company_phone}</p>}
            {receipt.company_address && <p className="muted small">{receipt.company_address}</p>}
            <p>
              فاتورة رقم: <strong>{receipt.number ?? receipt.id}</strong>
              {" — "}التاريخ: {fmtDateDMY(receipt.invoice_date)}
              {" — "}العميل: {receipt.customer_name ?? "نقدي"}
              {" — "}الدفع:{" "}
              {receipt.payment_method === "CASH"
                ? "نقدي"
                : receipt.payment_method === "BANK"
                  ? "بنك"
                  : receipt.payment_method === "CARD"
                    ? "بطاقة"
                    : (receipt.payment_method ?? "—")}
            </p>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>المنتج</th><th>الكمية</th><th>السعر</th><th>الخصم</th><th>المجموع</th></tr>
                </thead>
                <tbody>
                  {(receipt.lines ?? []).map((l, i) => (
                    <tr key={l.id ?? i}>
                      <td>{l.product_name ?? l.product}</td>
                      <td>{l.quantity}</td>
                      <td className="num">{fmtMoney(l.unit_price)}</td>
                      <td className="num">{fmtMoney(l.discount_amount ?? 0)}</td>
                      <td className="num">{fmtMoney(l.line_total ?? l.quantity * Number(l.unit_price))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p>المجموع الفرعي: {fmtMoney(receipt.subtotal ?? 0)}</p>
            <p>الخصم: {fmtMoney(receipt.discount_total ?? 0)}</p>
            <p>الضريبة: {fmtMoney(receipt.tax_total ?? 0)}</p>
            <p><strong>الإجمالي: {fmtMoney(receipt.total)}</strong></p>
            {(receipt.payments ?? []).length > 0 && (
              <p>
                الدفعات:{" "}
                {(receipt.payments ?? []).map((p) => `${p.method === "CASH" ? "نقدي" : "بنك"} ${fmtMoney(p.amount)}`).join(" + ")}
              </p>
            )}
          </div>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => window.print()}>
              طباعة
            </Button>
            <Button variant="outline-secondary" type="button" onClick={newSale}>
              بيع جديد
            </Button>
          </div>
        </Card>
      ) : (
        <div className="pos-layout">
          <Card title="المنتجات">
            <form onSubmit={submitBarcode}>
              <input
                ref={barcodeRef}
                className="search-input"
                type="text"
                placeholder="امسح الباركود أو اكتبه ثم Enter…"
                value={barcode}
                onChange={(e) => setBarcode(e.target.value)}
                autoFocus
              />
            </form>
            <form onSubmit={submitSearch}>
              <input
                className="search-input"
                type="text"
                placeholder="ابحث بالاسم أو الكود ثم Enter لإضافة أول نتيجة…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </form>
            {searchResults.length > 0 && (
              <div className="product-grid">
                {searchResults.map((p) => (
                  <Button plain key={p.id} type="button" onClick={() => { addProduct(p); setSearch(""); focusBarcode(); }}>
                    <span className="product-name">{p.name}</span>
                    <span className="product-price">{fmtMoney(p.sale_price)}</span>
                    {p.barcode && <span className="muted small">{p.barcode}</span>}
                  </Button>
                ))}
              </div>
            )}
            {lookups.products.loading ? (
              <Loading />
            ) : lookups.products.error ? (
              <ErrorBox message={lookups.products.error} />
            ) : (
              <p className="muted small">اضغط Enter في خانة الباركود لإضافة المنتج، أو ابحث واختر من النتائج.</p>
            )}
          </Card>

          <div className="pos-cart-wide">
          <Card title="السلة">
            <form className="form-col" onSubmit={submitSale}>
              {cart.length === 0 ? (
                <p className="muted">السلة فارغة.</p>
              ) : (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr><th>المنتج</th><th>الكمية</th><th>السعر</th><th>خصم</th><th>المجموع</th><th></th></tr>
                    </thead>
                    <tbody>
                      {cart.map((l, lineIndex) => {
                        const lineTotal = lineTotals[lineIndex] ?? 0;
                        return (
                          <tr key={l.product.id}>
                            <td>
                              <div>{l.product.name}</div>
                              {l.product.tracking_mode === "BATCH" && (
                                <div className="muted small">
                                  {l.batch ? (
                                    <>
                                      تشغيلة {l.batch_label ?? `#${l.batch}`}{" "}
                                      <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => void openTracking(l.product, l)}>تغيير</button>
                                    </>
                                  ) : (
                                    <button type="button" className="btn btn-sm btn-danger" onClick={() => void openTracking(l.product, l)}>اختر التشغيلة</button>
                                  )}
                                </div>
                              )}
                              {l.product.tracking_mode === "SERIAL" && (
                                <div className="muted small">
                                  {(l.serial_numbers ?? []).length > 0 ? (
                                    <>
                                      سيريال: {(l.serial_numbers ?? []).join("، ")}{" "}
                                      <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => void openTracking(l.product, l)}>تغيير</button>
                                    </>
                                  ) : (
                                    <button type="button" className="btn btn-sm btn-danger" onClick={() => void openTracking(l.product, l)}>اختر السيريالات</button>
                                  )}
                                </div>
                              )}
                            </td>
                            <td>
                              {l.product.tracking_mode === "SERIAL" ? (
                                <span className="nowrap">{l.quantity}</span>
                              ) : (
                                <>
                                  <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => changeQuantity(l, normalizeQuantity(l.quantity - 1))}>−</button>{" "}
                                  <input
                                    className="qty-input"
                                    type="number"
                                    min="0.001"
                                    step="0.001"
                                    value={l.quantity}
                                    onChange={(e) => changeQuantity(l, normalizeQuantity(Number(e.target.value)))}
                                  />{" "}
                                  <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => changeQuantity(l, normalizeQuantity(l.quantity + 1))}>+</button>
                                </>
                              )}
                            </td>
                            <td>
                              {canOverridePrice ? (
                                <input
                                  className="qty-input"
                                  style={{ width: "4.5rem" }}
                                  type="number"
                                  min="0"
                                  step="0.01"
                                  aria-label={`سعر ${l.product.name}`}
                                  value={l.override_price ?? Number(l.product.sale_price)}
                                  onChange={(e) => {
                                    const next = Number(e.target.value);
                                    const catalog = Number(l.product.sale_price);
                                    setCartLine(l.product.id, {
                                      override_price:
                                        !Number.isFinite(next) || next < 0 || next === catalog ? undefined : next,
                                    });
                                  }}
                                />
                              ) : (
                                fmtMoney(l.override_price ?? l.product.sale_price)
                              )}
                            </td>
                            <td>
                              <input
                                className="qty-input"
                                style={{ width: "4.5rem" }}
                                type="number"
                                min="0"
                                step="0.01"
                                value={l.discount_amount}
                                onChange={(e) => {
                                  const gross = l.quantity * Number(l.override_price ?? l.product.sale_price);
                                  setCartLine(l.product.id, {
                                    discount_amount: normalizeLineDiscount(Number(e.target.value), gross),
                                  });
                                }}
                              />
                            </td>
                            <td className="num">{fmtMoney(lineTotal)}</td>
                            <td>
                              <Button variant="outline-secondary" size="sm" type="button" aria-label={`حذف ${l.product.name}`} title="حذف البند" onClick={() => removeLine(l.product.id)}
                              >
                                ×
                              </Button>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
              <div className="form-grid">
                <label className="field">
                  <span>خصم الفاتورة</span>
                  <input
                    type="number"
                    min="0"
                    step="0.01"
                    value={invoiceDiscount}
                    onChange={(e) => {
                      // صافي البنود بعد خصوماتها كما رجّعه الخادم — أساس سقف الخصم
                      const netSubtotal = preview ? Number(preview.subtotal) : 0;
                      setInvoiceDiscount(normalizeInvoiceDiscount(Number(e.target.value), netSubtotal));
                    }}
                  />
                </label>
                {needsOverrideReason && (
                  <label className="field">
                    <span>سبب تعديل السعر/الخصم *</span>
                    <input
                      value={overrideReason}
                      maxLength={500}
                      placeholder="مثال: عرض خاص بموافقة المدير"
                      onChange={(e) => setOverrideReason(e.target.value)}
                    />
                  </label>
                )}
                <SearchSelect
                  label="العميل (اختياري)"
                  value={customer}
                  onChange={setCustomer}
                  emptyLabel="— بيع نقدي بدون عميل —"
                  placeholder="اكتب الاسم أو الموبايل"
                  options={(lookups.customers.data ?? []).map((c) => ({
                    value: String(c.id),
                    label: c.name,
                    extra: [c.phone, c.tax_number].filter(Boolean).join(" "),
                  }))}
                />
                <label className="field">
                  <span>طريقة الدفع</span>
                  <select
                    value={paymentMethod}
                    onChange={(e) => {
                      setPaymentMethod(e.target.value);
                      setPaymentError("");
                    }}
                  >
                    <option value="CASH">نقدي</option>
                    <option value="BANK">تحويل بنكي</option>
                    <option value="MIXED">مختلط (نقدي + بنك)</option>
                    <option value="CREDIT">آجل</option>
                  </select>
                </label>
                {(paymentMethod === "CASH" || paymentMethod === "MIXED") && (
                  <label className="field">
                    <span>حساب النقدية (خزينة الجلسة)</span>
                    <input value={openSession?.treasury_account_name ?? "— افتح جلسة أولًا —"} disabled />
                  </label>
                )}
                {(paymentMethod === "BANK" || paymentMethod === "MIXED") && (
                  <label className="field">
                    <span>حساب البنك {paymentMethod === "BANK" ? "(افتراضي: خزينة الجلسة)" : "*"}</span>
                    {treasuryOptions(
                      bankAccount,
                      setBankAccount,
                      paymentMethod === "BANK" ? "— خزينة الجلسة —" : "— اختر الحساب —",
                      paymentMethod === "MIXED" ? String(openSession?.treasury_account ?? "") : undefined,
                      "BANK",
                    )}
                  </label>
                )}
                {paymentMethod === "MIXED" && (
                  <>
                    <label className="field">
                      <span>مبلغ النقدية *</span>
                      <input type="number" step="0.01" min="0" value={cashAmount} onChange={(e) => setCashAmount(e.target.value)} />
                    </label>
                    <label className="field">
                      <span>مبلغ البنك *</span>
                      <input type="number" step="0.01" min="0" value={bankAmount} onChange={(e) => setBankAmount(e.target.value)} />
                    </label>
                  </>
                )}
                {paymentError && (
                  <div className="error-box" role="alert" style={{ gridColumn: "1 / -1" }}>
                    {paymentError}
                  </div>
                )}
              </div>
              <div className="total-bar">
                المجموع الفرعي: {fmtMoney(subtotal)} — الخصم: {fmtMoney(discountTotal)} — الضريبة: {fmtMoney(taxTotal)} —{" "}
                <strong>الإجمالي: {fmtMoney(total)}</strong>
                {preview ? "" : " — بانتظار حساب الخادم"}
              </div>
              <ErrorBox message={previewError} />
              {!openSession && <ErrorBox message="لا توجد جلسة مفتوحة — افتح جلسة من البطاقة أعلاه قبل البيع." />}
              <ErrorBox message={error} />
              <Button
                variant="primary"
                className="w-100"
                type="submit"
                disabled={busy || cart.length === 0 || !openSession || !canSell || !preview || previewStale}
              >
                {busy ? "جارٍ إتمام البيع…" : previewStale || !preview ? "جارٍ تحديث الإجماليات…" : "إتمام البيع"}
              </Button>
            </form>
          </Card>
          </div>
        </div>
      )}

      {/* Z-report card */}
      <Card title="تقرير الإغلاق اليومي (Z)">
        <div className="form-grid">
          <label className="field">
            <span>الفرع</span>
            <select value={zBranch} onChange={(e) => setZBranch(e.target.value)}>
              <option value="">— {openSession ? "فرع الجلسة المفتوحة" : "اختر الفرع"} —</option>
              {(lookups.branches.data ?? []).map((b) => (
                <option key={b.id} value={String(b.id)}>{b.name}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>التاريخ</span>
            <DateInput value={zDate} onChange={(v) => setZDate(v)} />
          </label>
          <div className="form-actions">
            <Button variant="outline-secondary" type="button" onClick={() => void loadZ()} disabled={zLoading}>
              {zLoading ? "جارٍ التحميل…" : "عرض التقرير"}
            </Button>
            <ReportExport
              path="/retail/z-report/"
              query={`company=${companyId}&branch=${
                zBranch || (openSession ? String(openSession.branch) : "")
              }&date=${zDate}`}
              disabled={!zReport}
            />
          </div>
        </div>
        <ErrorBox message={zError} />
        {zReport && (
          <div className="table-wrap">
            <table className="table table--compact">
              <tbody>
                <tr><td>عدد فواتير البيع</td><td className="num col-pin-end">{zReport.sales_count}</td></tr>
                <tr><td>إجمالي المبيعات</td><td className="num col-pin-end">{fmtMoney(zReport.sales_total)}</td></tr>
                <tr><td>الخصم</td><td className="num col-pin-end">{fmtMoney(zReport.discount_total)}</td></tr>
                <tr><td>الضريبة</td><td className="num col-pin-end">{fmtMoney(zReport.tax_total)}</td></tr>
                <tr><td>النقدية</td><td className="num col-pin-end">{fmtMoney(zReport.cash_total)}</td></tr>
                <tr><td>البنك</td><td className="num col-pin-end">{fmtMoney(zReport.bank_total)}</td></tr>
                <tr><td>عدد المرتجعات</td><td className="num col-pin-end">{zReport.returns_count}</td></tr>
                <tr><td>إجمالي المرتجعات</td><td className="num col-pin-end">{fmtMoney(zReport.returns_total)}</td></tr>
                <tr><td>مرتجعات نقدية</td><td className="num col-pin-end">{fmtMoney(zReport.cash_returns)}</td></tr>
                <tr><td>صافي النقدية</td><td className="num col-pin-end"><strong>{fmtMoney(zReport.net_cash)}</strong></td></tr>
                <tr><td>صافي الإجمالي</td><td className="num col-pin-end"><strong>{fmtMoney(zReport.net_total)}</strong></td></tr>
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* Recent sessions */}
      <Card title="الجلسات الأخيرة">
        {sessions.loading ? (
          <Loading />
        ) : (sessions.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد جلسات بعد." />
        ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rowKey={(s) => s.id}
            emptyMessage="لا توجد جلسات بعد."
            columns={[
              {
                // «الخزينة» نزلت سطرًا ثانويًا تحت الفرع: عمود 9rem كان يخرج
                // الجدول عن الحاوية عند 1024.
                key: "branch",
                header: "الفرع",
                emphasis: "name",
                render: (s) => s.branch_name ?? s.branch,
                secondary: (s) => `${s.treasury_account_name ?? "—"} · ${statusAr(s.status)}`,
              },

              {
                key: "opening",
                header: "رصيد الافتتاح",
                align: "end",
                width: "8.5rem",
                render: (s) => fmtMoney(s.opening_balance),
              },
              {
                key: "expected",
                header: "المتوقع",
                align: "end",
                width: "8rem",
                render: (s) => (s.expected_cash != null ? fmtMoney(s.expected_cash) : "—"),
              },
              {
                key: "counted",
                header: "المعدود",
                align: "end",
                width: "8rem",
                render: (s) => (s.counted_cash != null ? fmtMoney(s.counted_cash) : "—"),
              },
              {
                key: "difference",
                header: "الفرق",
                align: "end",
                width: "7.5rem",
                emphasis: "total",
                render: (s) => (s.cash_difference != null ? fmtMoney(s.cash_difference) : "—"),
              },
            ]}
            rows={(sessions.data ?? []).slice(0, 10)}
          />
        )}
            </Card>
      {trackingFor && (
        <PosTrackingPicker
          productName={trackingFor.product.name}
          mode={trackingFor.mode}
          batches={trackingFor.batches}
          serials={trackingFor.serials}
          loading={trackingFor.loading}
          error={trackingFor.error}
          initialBatch={trackingFor.initialBatch}
          initialSerials={trackingFor.initialSerials}
          initialQuantity={trackingFor.initialQuantity}
          onConfirm={confirmTracking}
          onCancel={() => setTrackingFor(null)}
        />
      )}
    </div>
  );
}
