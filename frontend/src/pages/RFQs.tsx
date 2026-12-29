// طلبات عروض أسعار الموردين (الحزمة ب): طلب RFQ لعدة موردين، عروض
// كل مورد، مقارنة مرتبة (السعر ثم مدة التوريد)، وترسية تنشئ أمر شراء.
import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type RfqComparison,
  type SupplierQuote,
  type SupplierRFQ,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { CreatePermissionNotice, Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import { RowActions } from "../components/RowActions";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { fmtDateDMY } from "../dates";
import {
  inputValue,
  linesSummary,
  readInput,
  statusAr,
  today,
  useDocAction,
  useLookups,
} from "./commercial";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { SearchSelect } from "../components/SearchSelect";

interface RfqLineDraft {
  product: string;
  quantity: number;
}

interface QuoteLineDraft {
  rfq_line: string;
  unit_price: number;
}

export default function RFQsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("purchasing:create");
  const canApprove = hasPerm("purchasing:approve");
  // إرسال عرض المورد للمورد ورفضه يمران على "purchasing:edit" في الخادم.
  const canEdit = hasPerm("purchasing:edit");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/purchasing/rfqs/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useDefaultBranch();
  const [rfqDate, setRfqDate] = useState(today());
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<RfqLineDraft[]>([{ product: "", quantity: 1 }]);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [comparison, setComparison] = useState<RfqComparison | null>(null);
  const [comparisonLoading, setComparisonLoading] = useState(false);
  const [quoteSupplier, setQuoteSupplier] = useState("");
  const [quoteDeliveryDays, setQuoteDeliveryDays] = useState("7");
  const [quoteValidUntil, setQuoteValidUntil] = useState("");
  const [quoteLines, setQuoteLines] = useState<QuoteLineDraft[]>([]);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // عنوان الطلب وتاريخ الاحتياج — اختياريان الآن (الباك اند يقبلهما).
  const [rfqTitle, setRfqTitle] = useState("");
  const [neededBy, setNeededBy] = useState("");

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    return `/purchasing/rfqs/?${q.toString()}`;
  };
  const list = useLoad<SupplierRFQ[]>(() => apiGet<SupplierRFQ[]>(listUrl()), [
    companyId,
    debouncedSearch,
    status,
  ], listUrl());
  const reload = async () => {
    list.setData(await apiGet<SupplierRFQ[]>(listUrl()));
  };
  const actions = useDocAction("/purchasing/rfqs", reload);

  const quotesUrl = (rfqId: number) =>
    `/purchasing/quotes/?company=${companyId}&rfq=${rfqId}`;
  const [quotesByRfq, setQuotesByRfq] = useState<Record<number, SupplierQuote[]>>({});

  const loadQuotes = async (rfqId: number) => {
    const rows = await apiGet<SupplierQuote[]>(quotesUrl(rfqId));
    setQuotesByRfq((prev) => ({ ...prev, [rfqId]: rows }));
    return rows;
  };

  const loadComparison = async (rfqId: number) => {
    setComparisonLoading(true);
    try {
      const data = await apiGet<RfqComparison>(
        `/purchasing/rfqs/${rfqId}/comparison/?company=${companyId}`,
      );
      setComparison(data);
    } catch (err) {
      setQuoteError(err instanceof Error ? err.message : "تعذّر تحميل المقارنة");
    } finally {
      setComparisonLoading(false);
    }
  };

  const openRfq = async (rfq: SupplierRFQ) => {
    setExpandedId(expandedId === rfq.id ? null : rfq.id);
    setComparison(null);
    if (expandedId !== rfq.id) {
      await loadQuotes(rfq.id);
      setQuoteLines(
        (rfq.lines ?? []).map((l) => ({ rfq_line: String(l.id), unit_price: 0 })),
      );
    }
  };

  // إجراءات عرض المورد (إرسال/رفض): بعد النجاح نعيد تحميل عروض الطلب
  // والمقارنة وقائمة الطلبات (لأن عدد العروض وحالة الطلب يتغيران).
  const quoteActions = useDocAction("/purchasing/quotes", async () => {
    if (expandedId) {
      await loadQuotes(expandedId);
      await loadComparison(expandedId);
    }
    await reload();
  });

  const sendQuote = async (q: SupplierQuote) => {
    await quoteActions.act(q.id, "send", q.supplier_name ?? `#${q.id}`);
  };

  const declineQuote = async (q: SupplierQuote) => {
    if (
      !window.confirm(
        `رفض عرض المورّد ${q.supplier_name ?? `#${q.id}`}؟ ` +
          "يخرج العرض من المقارنة ولا يمكن ترسيته بعد الرفض.",
      )
    )
      return;
    await quoteActions.act(q.id, "decline", q.supplier_name ?? `#${q.id}`);
  };

  const setLine = (i: number, patch: Partial<RfqLineDraft>) =>
    setLines((prev) => prev.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!branch) return setFormError("اختر الفرع.");
    for (let i = 0; i < lines.length; i += 1) {
      const l = lines[i];
      if (l.product && (!Number.isFinite(l.quantity) || l.quantity <= 0)) {
        return setFormError(`السطر ${i + 1}: أدخل كمية أكبر من صفر.`);
      }
    }
    const valid = lines.filter((l) => l.product && l.quantity > 0);
    if (valid.length === 0) return setFormError("أضف بندًا واحدًا على الأقل.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<SupplierRFQ>("/purchasing/rfqs/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        rfq_date: rfqDate,
        title: rfqTitle.trim() || undefined,
        needed_by: neededBy || undefined,
        notes: notes || undefined,
        lines: valid.map((l) => ({ product: Number(l.product), quantity: l.quantity })),
      });
      setLines([{ product: "", quantity: 1 }]);
      setNotes("");
      setRfqTitle("");
      setNeededBy("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/purchasing/rfqs");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء الطلب");
    } finally {
      setSaving(false);
    }
  };

  const submitQuote = async (rfq: SupplierRFQ) => {
    if (!quoteSupplier) return setQuoteError("اختر المورّد.");
    const valid = quoteLines.filter((l) => l.rfq_line && l.unit_price > 0);
    if (valid.length === 0) return setQuoteError("أدخل سعرًا واحدًا على الأقل.");
    setQuoteError(null);
    try {
      // بلا company: مسلسل عرض السعر لا يعرفها (شركتها من طلب العرض) ويردّ
      // «حقل غير معروف» فيفشل حفظ العرض.
      await apiPost<SupplierQuote>("/purchasing/quotes/", {
        rfq: rfq.id,
        supplier: quoteSupplier ? Number(quoteSupplier) : null,
        status: "SENT",
        delivery_days: Number(quoteDeliveryDays) || 0,
        valid_until: quoteValidUntil || null,
        lines: valid.map((l) => ({
          rfq_line: Number(l.rfq_line),
          unit_price: l.unit_price,
        })),
      });
      setQuoteSupplier("");
      setQuoteLines((rfq.lines ?? []).map((l) => ({ rfq_line: String(l.id), unit_price: 0 })));
      await loadQuotes(rfq.id);
    } catch (err) {
      setQuoteError(err instanceof Error ? err.message : "تعذّر حفظ العرض");
    }
  };

  const award = async (rfq: SupplierRFQ, quoteId: number) => {
    if (!window.confirm("ترسية الطلب على هذا العرض وإنشاء أمر شراء؟")) return;
    try {
      const order = await apiPost<{ number?: string }>(
        `/purchasing/rfqs/${rfq.id}/award/`,
        { quote: quoteId },
      );
      setQuoteError(null);
      setNotice(`تم إنشاء أمر الشراء ${order.number ?? ""} من العرض الفائز.`);
      await reload();
    } catch (err) {
      setQuoteError(err instanceof Error ? err.message : "تعذّرت الترسية");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "طلب عروض أسعار جديد" : "طلبات عروض أسعار الموردين"}
        subtitle={
          isNew
            ? canCreate
              ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
              : undefined
            : "اطلب عروضًا من عدة موردين، قارنها (السعر أولًا ثم مدة التوريد)، ورسِّ على الأفضل بأمر شراء"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/purchasing/rfqs">← رجوع للقائمة</Link>
        </div>
      )}
      {notice && <div className="success-box">{notice}</div>}
      {isNew && !canCreate && (
        <CreatePermissionNotice
          subject="طلبات عروض أسعار"
          permission="purchasing:create"
          returnTo="/purchasing/rfqs"
        />
      )}
      {isNew && canCreate && (
        <Card title="بيانات الطلب">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>الفرع *</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={rfqDate} onChange={(v) => setRfqDate(v)} required />
              </label>
              <label className="field">
                <span>عنوان الطلب</span>
                <input
                  value={rfqTitle}
                  onChange={(e) => setRfqTitle(e.target.value)}
                  maxLength={200}
                  placeholder="مثال: خامات تعبئة — الربع الأول"
                />
              </label>
              <label className="field">
                <span>مطلوب قبل</span>
                <DateInput value={neededBy} onChange={(v) => setNeededBy(v)} />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            <h3 className="sub-title">البنود المطلوبة</h3>
            {lines.map((l, i) => (
              <div key={i} className="line-row">
                <SearchSelect
                  bare
                  ariaLabel="المنتج"
                  value={l.product}
                  onChange={(v) => setLine(i, { product: v })}
                  emptyLabel="— اختر المنتج —"
                  placeholder="اسم الصنف أو كوده"
                  options={(lookups.products.data ?? []).map((p) => ({
                    value: String(p.id),
                    label: p.name,
                    code: p.sku,
                  }))}
                />
                <input
                  type="number"
                  step="0.001"
                  min="0"
                  placeholder="الكمية"
                  value={inputValue(l.quantity)}
                  onChange={(e) => setLine(i, { quantity: readInput(e.target.value) })}
                />
                <Button variant="primary" size="sm" type="button" onClick={() => setLines((p) => [...p, { product: "", quantity: 1 }])}
                >
                  +
                </Button>
                <Button variant="primary" size="sm" type="button" aria-label="حذف السطر" title="حذف السطر" disabled={setLines.length === 1} onClick={() => setLines((p) => p.filter((_, idx) => idx !== i))}
                >
                  ×
                </Button>
              </div>
            ))}
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "إنشاء الطلب (مسودة)"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/purchasing/rfqs">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="طلبات عروض الأسعار">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/purchasing/rfqs/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الطلب…"
          statusOptions={[
            { value: "DRAFT", label: "مسودة" },
            { value: "SENT", label: "مرسل" },
            { value: "QUOTED", label: "وصلت عروض" },
            { value: "AWARDED", label: "مُرسّى" },
            { value: "CANCELLED", label: "ملغي" },
          ]}
          status={status}
          onStatusChange={setStatus}
          count={(list.data ?? []).length}
          onClear={() => {
            setSearch("");
            setStatus("");
          }}
        />
        <ErrorBox message={actions.error} />
        <ErrorBox message={quoteError} />
        <ErrorBox message={quoteActions.error} />
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : (list.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد طلبات عروض بعد." />
        ) : (
          <DataTable
          tableClassName="table--mobile-cards"
          rows={list.data ?? []}
          rowKey={(r) => r.id}
          columns={[
            {
              // «الفرع» نزل سطرًا ثانويًا تحت الرقم: عمود كان يخرج الجدول
              // عن الحاوية عند 1024.
              key: "number",
              header: "الرقم",
              emphasis: "name",
              render: (r) => r.number ?? r.id,
              secondary: (r) => r.branch_name ?? "—",
            },
            {
              // «البنود» نزلت سطرًا ثانويًا تحت العنوان بدل عمود نصي تاني.
              key: "title",
              header: "العنوان",
              emphasis: "name",
              render: (r) => (
                <span
                  title={r.title || "—"}
                  style={{ display: "-webkit-box", WebkitBoxOrient: "vertical", WebkitLineClamp: 2, overflow: "hidden", whiteSpace: "normal" }}
                >
                  {r.title || "—"}
                </span>
              ),
              secondary: (r) =>
                linesSummary((r.lines ?? []).map((l) => ({ product_name: l.product_name, quantity: l.quantity }))),
            },
            { key: "date", header: "التاريخ", className: "nowrap", render: (r) => fmtDateDMY(r.rfq_date) },

            { key: "quotes", header: "العروض", numeric: true, render: (r) => r.quotes_count ?? (quotesByRfq[r.id] ?? []).length },
            { key: "status", header: "الحالة", render: (r) => statusAr(r.status) },
            {
              key: "actions",
              header: "إجراءات",
              render: (r) => (
                <RowActions
                  primary={
                    <Button variant="primary" size="sm" type="button" onClick={() => openRfq(r)}>
                      {expandedId === r.id ? "إخفاء" : "العروض"}
                    </Button>
                  }
                >
                  {r.status === "DRAFT" && canEdit ? (
                    <Button variant="primary" size="sm" type="button" disabled={actions.busy(r.id, "send")} onClick={() => actions.act(r.id, "send")}
                    >
                      إرسال للموردين
                    </Button>
                  ) : null}
                  {(r.status === "DRAFT" || r.status === "SENT" || r.status === "QUOTED") && canApprove ? (
                    <Button variant="primary" size="sm" type="button" disabled={actions.busy(r.id, "cancel")} onClick={() => actions.act(r.id, "cancel")}
                    >
                      إلغاء
                    </Button>
                  ) : null}
                </RowActions>
              ),
            },
          ]}
          renderDetailRow={(r) =>
            expandedId === r.id ? (
              <div>
                {(r.lines ?? []).length > 0 ? (
                  <p className="muted small" style={{ marginTop: 0 }}>
                    <strong>بنود الطلب:</strong>{" "}
                    {(r.lines ?? []).map((l) => `${l.product_name ?? l.product} × ${l.quantity}`).join(" — ")}
                  </p>
                ) : null}

                            <h4>العروض الواردة</h4>
                            {(quotesByRfq[r.id] ?? []).length === 0 ? (
                              <EmptyState title="لا توجد عروض بعد — سجّل عرض كل مورد أدناه." />
                            ) : (
                              <DataTable
                              tableClassName="table--mobile-cards table--rfq-quotes"
                              rows={quotesByRfq[r.id] ?? []}
                              rowKey={(q) => q.id}
                              columns={[
                                { key: "supplier", header: "المورّد", text: true, render: (q) => q.supplier_name ?? q.supplier },
                                { key: "status", header: "الحالة", render: (q) => statusAr(q.status) },
                                { key: "delivery", header: "مدة التوريد (يوم)", numeric: true, render: (q) => q.delivery_days ?? "—" },
                                { key: "valid", header: "صالح حتى", className: "nowrap", render: (q) => q.valid_until ?? "—" },
                                { key: "total", header: "الإجمالي", numeric: true, render: (q) => (q.total ? fmtMoney(Number(q.total)) : "—") },
                                {
                                  key: "actions",
                                  header: "إجراءات",
                                  render: (q) => {
                                    const canSend = q.status === "DRAFT" && canEdit;
                                    const canDecline = q.status !== "AWARDED" && q.status !== "DECLINED" && canEdit;
                                    return (
                                      <>
                                        {canSend ? (
                                          <Button variant="primary" size="sm" type="button" disabled={quoteActions.busy(q.id, "send")} onClick={() => void sendQuote(q)}
                                            title="يعلّم العرض مرسلًا للمورّد — لا يمكن الإرسال مرتين"
                                          >
                                            إرسال للمورّد
                                          </Button>
                                        ) : null}{" "}
                                        {canDecline ? (
                                          <Button variant="outline-danger" size="sm" type="button" disabled={quoteActions.busy(q.id, "decline")} onClick={() => void declineQuote(q)}
                                          >
                                            رفض
                                          </Button>
                                        ) : null}
                                        {!canSend && !canDecline ? "—" : null}
                                      </>
                                    );
                                  },
                                },
                              ]}
                            />
                            )}
                            {r.status !== "AWARDED" && r.status !== "CANCELLED" && canCreate && (
                              <div style={{ marginTop: "0.5rem" }}>
                                <h4>تسجيل عرض مورّد</h4>
                                <div className="form-grid">
                                  <label className="field">
                                    <span>المورّد</span>
                                    <SearchSelect
                                      bare
                                      ariaLabel="المورّد"
                                      value={quoteSupplier}
                                      onChange={setQuoteSupplier}
                                      emptyLabel="— اختر المورّد —"
                                      placeholder="اكتب الاسم أو الموبايل"
                                      options={(lookups.suppliers.data ?? []).map((s) => ({
                                        value: String(s.id),
                                        label: s.name,
                                        extra: [s.phone, s.tax_number].filter(Boolean).join(" "),
                                      }))}
                                    />
                                  </label>
                                  <label className="field">
                                    <span>مدة التوريد (يوم)</span>
                                    <input
                                      type="number"
                                      min="0"
                                      value={quoteDeliveryDays}
                                      onChange={(e) => setQuoteDeliveryDays(e.target.value)}
                                    />
                                  </label>
                                  <label className="field">
                                    <span>صالح حتى</span>
                                    <DateInput value={quoteValidUntil} onChange={(v) => setQuoteValidUntil(v)} />
                                  </label>
                                </div>
                                {(r.lines ?? []).map((l, i) => (
                                  <div key={l.id} className="line-row">
                                    <span>{l.product_name ?? l.product} × {l.quantity}</span>
                                    <input
                                      type="number"
                                      step="0.01"
                                      min="0"
                                      placeholder="سعر الوحدة"
                                      value={inputValue(quoteLines[i]?.unit_price)}
                                      onChange={(e) =>
                                        setQuoteLines((prev) =>
                                          prev.map((x, idx) =>
                                            idx === i ? { ...x, unit_price: readInput(e.target.value) } : x,
                                          ),
                                        )
                                      }
                                    />
                                  </div>
                                ))}
                                <div className="form-actions">
                                  <Button variant="primary" type="button" onClick={() => submitQuote(r)}>
                                    حفظ العرض
                                  </Button>{" "}
                                  <Button variant="primary" type="button" onClick={() => loadComparison(r.id)}
                                    disabled={comparisonLoading}
                                  >
                                    {comparisonLoading ? "…" : "عرض المقارنة"}
                                  </Button>
                                </div>
                              </div>
                            )}
                            {comparison && comparison.rfq_id === r.id && (
                              <div style={{ marginTop: "0.75rem" }}>
                                <h4>المقارنة — الأفضل أولًا (السعر ثم مدة التوريد)</h4>
                                {comparison.best_overall && (
                                  <p>
                                    الأفضل إجمالًا: <strong>{comparison.best_overall.supplier_name}</strong> —{" "}
                                    {fmtMoney(Number(comparison.best_overall.total))} —{" "}
                                    {comparison.best_overall.delivery_days} يوم
                                    {canApprove && r.status !== "AWARDED" && (
                                      <>
                                        {" "}
                                        <Button variant="primary" size="sm" type="button" onClick={() => award(r, comparison.best_overall!.quote_id)}
                                        >
                                          ترسية وإنشاء أمر شراء
                                        </Button>
                                      </>
                                    )}
                                  </p>
                                )}
                                <DataTable
                                tableClassName="table--mobile-cards"
                                rows={comparison.totals}
                                rowKey={(t) => t.quote_id}
                                columns={[
                                  { key: "supplier", header: "المورّد", text: true, render: (t) => t.supplier_name },
                                  { key: "total", header: "الإجمالي", numeric: true, render: (t) => fmtMoney(Number(t.total)) },
                                  { key: "delivery", header: "مدة التوريد", numeric: true, render: (t) => `${t.delivery_days} يوم` },
                                  {
                                    key: "actions",
                                    header: "",
                                    render: (t) =>
                                      canApprove && r.status !== "AWARDED" ? (
                                        <Button variant="primary" size="sm" type="button" onClick={() => award(r, t.quote_id)}
                                        >
                                          ترسية على هذا العرض
                                        </Button>
                                      ) : (
                                        "—"
                                      ),
                                  },
                                ]}
                              />
                                {(comparison.lines ?? []).map((cl) => (
                                  <p key={cl.rfq_line_id} className="muted small">
                                    {cl.product_name} × {cl.quantity} — الأفضل:{" "}
                                    {cl.best
                                      ? `${cl.best.supplier_name} بسعر ${fmtMoney(Number(cl.best.unit_price))}`
                                      : "لا عروض"}
                                  </p>
                                ))}
                              </div>
                            )}
                        
              </div>
            ) : null
          }
        />
        )}
      </Card>
        </>
      )}
    </div>
  );
}
