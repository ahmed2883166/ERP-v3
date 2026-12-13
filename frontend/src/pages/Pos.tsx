import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type PosSession,
  type Product,
  type ProductBatch,
  type ProductSerial,
  type SalesInvoice,
  type ZReport,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { statusAr, today, useLookups } from "./commercial";
import {
  buildPosItems,
  buildPriceOverrides,
  normalizeInvoiceDiscount,
  normalizeLineDiscount,
  normalizeQuantity,
  type PosCartLine,
} from "./posCart";
import { ReportExport } from "../components/ReportExport";
import { DateInput } from "../components/DateInput";

import { fmtDateDMY } from "../dates";

type CartLine = PosCartLine & { product: Product };

/** نافذة اختيار التشغيلة/السيريالات لصنف متتبع قبل دخوله السلة. */
type TrackingPicker = {
  product: Product;
  quantity: number;
  loading: boolean;
  error: string | null;
  batches: ProductBatch[];
  serials: ProductSerial[];
  batchId: string;
  serialIds: number[];
};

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
  const { hasPerm } = usePermissions();
  const canSell = hasPerm("retail:post");
  const canCreateSession = hasPerm("retail:create");
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [barcode, setBarcode] = useState("");
  const [search, setSearch] = useState("");
  const [cart, setCart] = useState<CartLine[]>([]);
  const [invoiceDiscount, setInvoiceDiscount] = useState(0);
  const [paymentMethod, setPaymentMethod] = useState("CASH");
  const [customer, setCustomer] = useState("");
  const [bankAccount, setBankAccount] = useState("");
  const [cashAmount, setCashAmount] = useState("");
  const [bankAmount, setBankAmount] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<SalesInvoice | null>(null);
  const [busy, setBusy] = useState(false);

  // Session
  const [sessBranch, setSessBranch] = useState("");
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

  const sessions = useLoad<PosSession[]>(
    () => apiGet<PosSession[]>(`/retail/pos-sessions/?company=${companyId}`),
    [companyId],
  );
  const openSession = useMemo(
    () => (sessions.data ?? []).find((s) => s.status === "OPEN"),
    [sessions.data],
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
  const canOverridePrice = hasPerm("retail:approve");

  useEffect(() => {
    if (!companyId || cart.length === 0) {
      setPreview(null);
      setPreviewError(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      apiPost<PosPreview>("/retail/pos-preview/", {
        company: companyId,
        customer: customer ? Number(customer) : null,
        items: buildPosItems(cart),
        price_overrides: buildPriceOverrides(cart),
        invoice_discount: invoiceDiscount || 0,
      })
        .then((data) => {
          if (cancelled) return;
          setPreview(data);
          setPreviewError(null);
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

  // الصنف المتتبع لا يدخل السلة قبل اختيار تشغيلته/سيريالاته: الخادم
  // يرفض بيع صنف متتبع بلا تشغيلة أو بعدد سيريالات مخالف، فبدل ما
  // يتفاجأ الكاشير عند الدفع نطلب الاختيار أولًا من نفس الشاشة.
  const isTracked = (p: Product) => p.tracking_mode === "BATCH" || p.tracking_mode === "SERIAL";

  const addProduct = (p: Product, qty = 1) => {
    const existing = cart.find((l) => l.product.id === p.id);
    if (isTracked(p)) {
      void openPicker(p, (existing?.quantity ?? 0) + qty);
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

  const [picker, setPicker] = useState<TrackingPicker | null>(null);

  const openPicker = async (p: Product, qty: number) => {
    if (!isTracked(p)) return;
    const existing = cart.find((l) => l.product.id === p.id);
    const quantity = normalizeQuantity(qty);
    setPicker({
      product: p,
      quantity,
      loading: true,
      error: null,
      batches: [],
      serials: [],
      batchId: existing?.batch ? String(existing.batch) : "",
      serialIds: [],
    });
    try {
      const q = new URLSearchParams({ company: String(companyId ?? ""), product: String(p.id) });
      const branchId = openSession ? String(openSession.branch) : "";
      if (branchId) q.set("branch", branchId);
      if (p.tracking_mode === "BATCH") {
        const rows = await apiGet<ProductBatch[]>(`/retail/batches/?${q.toString()}`);
        const available = rows.filter((b) => Number(b.quantity) > 0);
        setPicker((cur) =>
          cur && cur.product.id === p.id ? { ...cur, loading: false, batches: available } : cur,
        );
      } else {
        q.set("status", "AVAILABLE");
        const rows = await apiGet<ProductSerial[]>(`/retail/serials/?${q.toString()}`);
        setPicker((cur) =>
          cur && cur.product.id === p.id ? { ...cur, loading: false, serials: rows } : cur,
        );
      }
    } catch (err) {
      setPicker((cur) =>
        cur && cur.product.id === p.id
          ? {
              ...cur,
              loading: false,
              error: err instanceof Error ? err.message : "تعذّر تحميل التشغيلات/السيريالات",
            }
          : cur,
      );
    }
  };

  const confirmPicker = () => {
    if (!picker) return;
    const qty = picker.quantity;
    const chosenSerials = picker.serials
      .filter((row) => picker.serialIds.includes(row.id))
      .map((row) => row.serial_number);
    if (picker.product.tracking_mode === "BATCH" && !picker.batchId) return;
    if (picker.product.tracking_mode === "SERIAL" && chosenSerials.length !== qty) return;
    setCart((prev) => {
      const hit = prev.find((l) => l.product.id === picker.product.id);
      const patch: Partial<CartLine> = {
        quantity: qty,
        batch: picker.product.tracking_mode === "BATCH" ? Number(picker.batchId) : undefined,
        serial_numbers: picker.product.tracking_mode === "SERIAL" ? chosenSerials : [],
      };
      if (hit) return prev.map((l) => (l.product.id === picker.product.id ? { ...l, ...patch } : l));
      return [...prev, { product: picker.product, discount_amount: 0, ...patch } as CartLine];
    });
    setPicker(null);
  };

  // تغيير كمية بند متتبع بالسيريال يُبطل اختيار السيريالات (العدد يجب أن
  // يساوي الكمية)، فيُطلب الاختيار من جديد قبل البيع.
  const changeQuantity = (line: CartLine, next: number) => {
    const quantity = normalizeQuantity(next);
    if (line.product.tracking_mode === "SERIAL") {
      setCartLine(line.product.id, { quantity, serial_numbers: [] });
    } else {
      setCartLine(line.product.id, { quantity });
    }
  };

  const trackingLabel = (line: CartLine) => {
    if (line.product.tracking_mode === "BATCH") {
      if (!line.batch) return "اختر التشغيلة";
      const row = picker?.batches.find((b) => b.id === line.batch);
      return row ? `تشغيلة ${row.batch_number}` : `تشغيلة #${line.batch}`;
    }
    if (line.product.tracking_mode === "SERIAL") {
      const count = line.serial_numbers?.length ?? 0;
      return count === line.quantity ? `${count} سيريال` : "اختر السيريالات";
    }
    return "—";
  };

  const setCartLine = (id: number, patch: Partial<CartLine>) =>
    setCart((prev) => prev.map((l) => (l.product.id === id ? { ...l, ...patch } : l)));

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
        branch: Number(sessBranch),
        treasury_account: Number(sessTreasury),
        opening_balance: Number(openingBalance) || 0,
      });
      sessions.setData(await apiGet<PosSession[]>(`/retail/pos-sessions/?company=${companyId}`));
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
      sessions.setData(await apiGet<PosSession[]>(`/retail/pos-sessions/?company=${companyId}`));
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
    if (!preview) return setError("انتظر حساب الإجماليات من الخادم قبل إتمام البيع.");
    if (total <= 0) return setError("الإجمالي يجب أن يكون أكبر من صفر.");
    const untracked = cart.find((l) => {
      if (l.product.tracking_mode === "BATCH") return !l.batch;
      if (l.product.tracking_mode === "SERIAL") return (l.serial_numbers?.length ?? 0) !== l.quantity;
      return false;
    });
    if (untracked)
      return setError(
        `اختر ${untracked.product.tracking_mode === "BATCH" ? "التشغيلة" : "السيريالات"} للصنف ${untracked.product.name} قبل البيع.`,
      );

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
      setCashAmount("");
      setBankAmount("");
      setCustomer("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إتمام البيع");
    } finally {
      setBusy(false);
    }
  };

  const newSale = () => {
    setReceipt(null);
    focusBarcode();
  };

  const treasuryOptions = (value: string, onChange: (v: string) => void, placeholder: string) => (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{placeholder}</option>
      {(lookups.treasury.data ?? []).map((t) => (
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
        ) : openSession ? (
          <div>
            <p>
              جلسة مفتوحة — الفرع: <strong>{openSession.branch_name ?? openSession.branch}</strong>
              {" — "}الخزينة: <strong>{openSession.treasury_account_name ?? "—"}</strong>
              {" — "}رصيد الافتتاح: <strong>{fmtMoney(openSession.opening_balance)}</strong>
            </p>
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
                  <button className="btn btn-outline-secondary" type="button" onClick={() => void closeSession()}>
                    إغلاق الجلسة
                  </button>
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
        ) : (
          <p className="muted">لا توجد جلسة مفتوحة، وليس لديك صلاحية فتح جلسة.</p>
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
                      <td>{fmtMoney(l.unit_price)}</td>
                      <td>{fmtMoney(l.discount_amount ?? 0)}</td>
                      <td>{fmtMoney(l.line_total ?? l.quantity * Number(l.unit_price))}</td>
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
            <button className="btn btn-primary" type="button" onClick={() => window.print()}>
              طباعة
            </button>
            <button className="btn btn-outline-secondary" type="button" onClick={newSale}>
              بيع جديد
            </button>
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
                  <button key={p.id} type="button" className="product-tile" onClick={() => { addProduct(p); setSearch(""); focusBarcode(); }}>
                    <span className="product-name">{p.name}</span>
                    <span className="product-price">{fmtMoney(p.sale_price)}</span>
                    {p.barcode && <span className="muted small">{p.barcode}</span>}
                  </button>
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

          <Card title="السلة">
            <form className="form-col" onSubmit={submitSale}>
              {cart.length === 0 ? (
                <p className="muted">السلة فارغة.</p>
              ) : (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr><th>المنتج</th><th>التشغيلة/السيريال</th><th>الكمية</th><th>السعر</th><th>خصم</th><th>المجموع</th><th></th></tr>
                    </thead>
                    <tbody>
                      {cart.map((l, lineIndex) => {
                        const lineTotal = lineTotals[lineIndex] ?? 0;
                        return (
                          <tr key={l.product.id}>
                            <td>{l.product.name}</td>
                            <td>
                              {isTracked(l.product) ? (
                                <>
                                  <span className={trackingLabel(l).startsWith("اختر") ? "badge badge-danger" : "badge badge-off"}>
                                    {trackingLabel(l)}
                                  </span>{" "}
                                  <button
                                    type="button"
                                    className="btn btn-sm btn-outline-secondary"
                                    onClick={() => void openPicker(l.product, l.quantity)}
                                  >
                                    تغيير
                                  </button>
                                </>
                              ) : (
                                "—"
                              )}
                            </td>
                            <td>
                              <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => changeQuantity(l, l.quantity - 1)}>−</button>{" "}
                              <input
                                className="qty-input"
                                type="number"
                                min="1"
                                step="1"
                                value={l.quantity}
                                onChange={(e) => changeQuantity(l, Number(e.target.value))}
                              />{" "}
                              <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => changeQuantity(l, l.quantity + 1)}>+</button>
                            </td>
                            <td>
                              {canOverridePrice ? (
                                <input
                                  className="qty-input"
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
                            <td>{fmtMoney(lineTotal)}</td>
                            <td>
                              <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => removeLine(l.product.id)}>
                                حذف
                              </button>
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
                <label className="field">
                  <span>العميل (اختياري)</span>
                  <select value={customer} onChange={(e) => setCustomer(e.target.value)}>
                    <option value="">— بيع نقدي بدون عميل —</option>
                    {(lookups.customers.data ?? []).map((c) => (
                      <option key={c.id} value={String(c.id)}>{c.name}</option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>طريقة الدفع</span>
                  <select value={paymentMethod} onChange={(e) => setPaymentMethod(e.target.value)}>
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
                    {treasuryOptions(bankAccount, setBankAccount, paymentMethod === "BANK" ? "— خزينة الجلسة —" : "— اختر الحساب —")}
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
              </div>
              <div className="total-bar">
                المجموع الفرعي: {fmtMoney(subtotal)} — الخصم: {fmtMoney(discountTotal)} — الضريبة: {fmtMoney(taxTotal)} —{" "}
                <strong>الإجمالي: {fmtMoney(total)}</strong>
                {preview ? "" : " — بانتظار حساب الخادم"}
              </div>
              <ErrorBox message={previewError} />
              {!openSession && <ErrorBox message="لا توجد جلسة مفتوحة — افتح جلسة من البطاقة أعلاه قبل البيع." />}
              <ErrorBox message={error} />
              <button className="btn btn-primary w-100" type="submit" disabled={busy || cart.length === 0 || !openSession || !canSell}>
                {busy ? "جارٍ إتمام البيع…" : "إتمام البيع"}
              </button>
            </form>
          </Card>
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
            <button className="btn btn-outline-secondary" type="button" onClick={() => void loadZ()} disabled={zLoading}>
              {zLoading ? "جارٍ التحميل…" : "عرض التقرير"}
            </button>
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
          <p className="muted">لا توجد جلسات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>الفرع</th><th>الخزينة</th><th>الحالة</th><th>رصيد الافتتاح</th><th>المتوقع</th><th>المعدود</th><th>الفرق</th></tr>
              </thead>
              <tbody>
                {(sessions.data ?? []).slice(0, 10).map((s) => (
                  <tr key={s.id}>
                    <td>{s.branch_name ?? s.branch}</td>
                    <td>{s.treasury_account_name ?? "—"}</td>
                    <td>{statusAr(s.status)}</td>
                    <td>{fmtMoney(s.opening_balance)}</td>
                    <td>{s.expected_cash != null ? fmtMoney(s.expected_cash) : "—"}</td>
                    <td>{s.counted_cash != null ? fmtMoney(s.counted_cash) : "—"}</td>
                    <td>{s.cash_difference != null ? fmtMoney(s.cash_difference) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {picker && (
        <div className="erp-modal-backdrop" role="dialog" aria-modal="true">
          <div className="erp-modal">
            <div className="erp-modal-head">
              <h2>اختيار {picker.product.tracking_mode === "BATCH" ? "التشغيلة" : "السيريالات"} — {picker.product.name}</h2>
            </div>
            <p className="muted">الكمية المطلوبة: {picker.quantity}</p>
            {picker.loading ? (
              <Loading />
            ) : picker.error ? (
              <ErrorBox message={picker.error} />
            ) : picker.product.tracking_mode === "BATCH" ? (
              picker.batches.length === 0 ? (
                <p className="muted">
                  لا توجد تشغيلات متاحة للصنف {picker.product.name} في هذا الفرع — استلم بضاعة للصنف أو أنشئ تشغيلة أولًا.
                </p>
              ) : (
                <label className="field">
                  <span>التشغيلة</span>
                  <select
                    value={picker.batchId}
                    onChange={(e) => {
                      const batchId = e.target.value;
                      setPicker((cur) => (cur ? { ...cur, batchId } : cur));
                    }}
                  >
                    <option value="">اختر التشغيلة</option>
                    {picker.batches.map((b) => (
                      <option key={b.id} value={String(b.id)}>
                        {b.batch_number} — متاح {b.quantity}
                        {b.expiry_date ? ` — انتهاء ${fmtDateDMY(b.expiry_date)}` : ""}
                      </option>
                    ))}
                  </select>
                </label>
              )
            ) : picker.serials.length === 0 ? (
              <p className="muted">
                لا توجد سيريالات متاحة للصنف {picker.product.name} في هذا الفرع — استلم بضاعة للصنف أولًا.
              </p>
            ) : (
              <div className="table-wrap">
                <table className="table table--compact">
                  <thead>
                    <tr><th></th><th>السيريال</th><th>التشغيلة</th></tr>
                  </thead>
                  <tbody>
                    {picker.serials.map((row) => {
                      const checked = picker.serialIds.includes(row.id);
                      return (
                        <tr key={row.id}>
                          <td>
                            <input
                              type="checkbox"
                              checked={checked}
                              aria-label={`سيريال ${row.serial_number}`}
                              onChange={() =>
                                setPicker((cur) => {
                                  if (!cur) return cur;
                                  const next = checked
                                    ? cur.serialIds.filter((id) => id !== row.id)
                                    : [...cur.serialIds, row.id];
                                  return { ...cur, serialIds: next };
                                })
                              }
                            />
                          </td>
                          <td>{row.serial_number}</td>
                          <td>{row.batch ?? "—"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            {picker.product.tracking_mode === "SERIAL" && picker.serials.length > 0 && (
              <p className="muted">
                اخترت {picker.serialIds.length} من {picker.quantity} — العدد لازم يساوي الكمية.
              </p>
            )}
            <div className="erp-modal-actions">
              <button
                type="button"
                className="btn btn-primary"
                onClick={confirmPicker}
                disabled={
                  picker.loading ||
                  (picker.product.tracking_mode === "BATCH"
                    ? !picker.batchId
                    : picker.serialIds.length !== picker.quantity)
                }
              >
                إضافة للسلة
              </button>
              <button type="button" className="btn btn-outline-secondary" onClick={() => setPicker(null)}>
                إلغاء
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
