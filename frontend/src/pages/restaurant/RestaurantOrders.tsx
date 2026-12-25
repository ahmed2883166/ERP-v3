// شاشة المطعم: طلبات الطاولات — قائمة، إنشاء، تفاصيل، مرتجع جزئي بالبنود،
// وإلغاء طلب مدفوع بسبب إلزامي. الباك إند: /restaurant/orders/.
import { useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  companyIdOf,
  fmtMoney,
  type Branch,
  type Partner,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import {
  Card,
  CreateLink,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
} from "../../components/ui";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { Button } from "../../components/Button";
import { fmtDateDMY } from "../../dates";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";

// ---------- أنواع الخادم ----------

export interface MenuItem {
  id: number;
  name: string;
  category?: string;
  price: string;
  is_available: boolean;
}

export interface OrderLine {
  id?: number;
  menu_item: number | null;
  menu_item_name?: string | null;
  description?: string;
  quantity: string | number;
  unit_price: string | number;
  tax_rate: string | number;
  returned_quantity?: string | number;
  line_subtotal?: string | number;
  line_tax?: string | number;
}

export interface OrderReturn {
  id: number;
  return_date: string;
  subtotal: string;
  tax_total: string;
  total: string;
  reason: string;
}

export interface RestaurantOrder {
  id: number;
  branch: number | null;
  branch_name?: string | null;
  table_number: string;
  status: string;
  lines: OrderLine[];
  subtotal: string;
  tax_total: string;
  total_amount: string;
  returns: OrderReturn[];
  notes?: string;
  created_at: string;
  is_demo?: boolean;
  accounting_note?: string;
  /** اسم خزينة القبض — غير مُصدَّر من الـAPI حاليًا؛ يُعرض لو أُضيف. */
  treasury_account_name?: string | null;
}

/** الحالات كما يعرّفها الخادم (models.RestaurantOrder.Status). */
export const ORDER_STATUS: { value: string; label: string; tone: BadgeTone }[] = [
  { value: "PENDING", label: "قيد الانتظار", tone: "grey" },
  { value: "PREPARING", label: "قيد التحضير", tone: "amber" },
  { value: "SERVED", label: "تم التقديم", tone: "blue" },
  { value: "PAID", label: "مدفوع", tone: "green" },
  { value: "PARTIALLY_RETURNED", label: "مرتجع جزئي", tone: "amber" },
  { value: "RETURNED", label: "مرتجع", tone: "red" },
  { value: "CANCELLED", label: "ملغي", tone: "red" },
];

export function statusLabel(status: string): string {
  return ORDER_STATUS.find((s) => s.value === status)?.label ?? status;
}

function statusTone(status: string): BadgeTone {
  return ORDER_STATUS.find((s) => s.value === status)?.tone ?? "grey";
}

export function OrderStatusBadge({ status }: { status: string }) {
  return <StatusBadge tone={statusTone(status)}>{statusLabel(status)}</StatusBadge>;
}

/** المتبقي القابل للترجيع من بند = الكمية − المرتجع، ولا يكون سالبًا. */
export function remainingQuantity(line: OrderLine): number {
  const qty = Number(line.quantity ?? 0);
  const returned = Number(line.returned_quantity ?? 0);
  return Math.max(0, Number((qty - returned).toFixed(3)));
}

/** ضريبة بند بنسبته — نفس حساب الخادم (ROUND_HALF_UP على قرشين). */
export function lineTax(subtotal: number, rate: number): number {
  return Math.round(((subtotal * rate) / 100 + Number.EPSILON) * 100) / 100;
}

export interface DraftLine {
  menu_item: string;
  description: string;
  quantity: string;
  unit_price: string;
  tax_rate: string;
}

export function emptyDraftLine(): DraftLine {
  return { menu_item: "", description: "", quantity: "1", unit_price: "", tax_rate: "0" };
}

/** إجماليات الطلب من بنوده: قبل الضريبة، الضريبة، الإجمالي. */
export function draftTotals(lines: DraftLine[]): {
  subtotal: number;
  tax: number;
  total: number;
} {
  let subtotal = 0;
  let tax = 0;
  for (const l of lines) {
    const qty = Number(l.quantity || 0);
    const price = Number(l.unit_price || 0);
    const rate = Number(l.tax_rate || 0);
    const net = (Number.isFinite(qty) ? qty : 0) * (Number.isFinite(price) ? price : 0);
    subtotal += net;
    tax += lineTax(net, Number.isFinite(rate) ? rate : 0);
  }
  return {
    subtotal: Number(subtotal.toFixed(2)),
    tax: Number(tax.toFixed(2)),
    total: Number((subtotal + tax).toFixed(2)),
  };
}

const listUrl = (companyId: number | null, search: string) => {
  const q = new URLSearchParams({ company: String(companyId ?? "") });
  if (search.trim()) q.set("search", search.trim());
  return `/restaurant/orders/?${q.toString()}`;
};

// ---------- قائمة الطلبات ----------

export function RestaurantOrdersPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canView = hasPerm("restaurant:view");
  const canEdit = hasPerm("restaurant:edit");
  const canCreate = hasPerm("restaurant:create");

  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  // فلتر عرض لا نموذج إنشاء: يبقى فارغًا يعني «كل الفروع».
  const [branchFilter, setBranchFilter] = useState("");

  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );

  const orders = useLoad<RestaurantOrder[]>(
    () =>
      apiGet<RestaurantOrder[]>(listUrl(companyId, search), {
        branch: branchFilter || "all",
      }),
    [companyId, search, branchFilter],
  );

  // رد غير متوقع (كائن بدل قائمة) كان يرمي استثناء ويترك الشاشة بيضاء.
  const rows = useMemo(() => {
    const list = Array.isArray(orders.data) ? orders.data : [];
    return list.filter((o) => (status ? o.status === status : true));
  }, [orders.data, status]);

  if (!canView) {
    return (
      <div>
        <PageHeader title="طلبات المطعم" subtitle="طلبات الطاولات والمرتجعات" />
        <Card>
          <p>ليس لديك صلاحية عرض طلبات المطعم.</p>
        </Card>
      </div>
    );
  }

  return (
    <div>
      <PageHeader
        title="طلبات المطعم"
        subtitle="طلبات الطاولات ببنودها وضريبتها، والمرتجع الجزئي بالكميات، وإلغاء الطلب المدفوع بسبب"
      />
      {/* RES-1: الشاشة تعرض بيعًا وضريبة وتحصيلًا فقط. نفس نص cost_note في
          تقرير النشاط (backend/restaurant/reports.py) حتى لا يُقرأ الإيراد
          كأنه ربحية كاملة. */}
      <p className="muted" style={{ marginBottom: "0.5rem" }}>
        تكلفة البضاعة غير محتسبة: موديول المطعم لا يحتفظ بمخزون ولا وصفات، فلا يُرحَّل قيد تكلفة ولا
        يُعرض هامش. الأرقام هنا بيع وضريبة وتحصيل فقط.
      </p>
      <div style={{ marginBottom: "0.75rem" }}>
        {canCreate && (
          <CreateLink className="btn btn-primary" to="/restaurant/orders/new">
            + طلب جديد
          </CreateLink>
        )}
      </div>
      <Card title="الطلبات">
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الطاولة…"
          statusOptions={ORDER_STATUS.map((s) => ({ value: s.value, label: s.label }))}
          status={status}
          onStatusChange={setStatus}
          count={rows.length}
          extra={
            <label className="field" style={{ minWidth: "12rem" }}>
              <span>الفرع</span>
              <select
                value={branchFilter}
                onChange={(e) => setBranchFilter(e.target.value)}
              >
                <option value="">— كل الفروع —</option>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={String(b.id)}>
                    {b.name}
                  </option>
                ))}
              </select>
            </label>
          }
        />
        {orders.loading ? (
          <Loading />
        ) : orders.error ? (
          <ErrorBox message={orders.error} />
        ) : rows.length === 0 ? (
          <EmptyState title="لا توجد طلبات بهذه الفلاتر." />
        ) : (
          <div className="table-wrap">
            <table className="table sticky-actions">
              <thead>
                <tr>
                  <th>الطلب</th>
                  <th>الطاولة</th>
                  <th>الفرع</th>
                  <th className="num">قبل الضريبة</th>
                  <th className="num">الضريبة</th>
                  <th className="num">الإجمالي</th>
                  <th>التاريخ</th>
                  <th>الحالة</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rows.map((o) => (
                  <tr key={o.id}>
                    <td>#{o.id}</td>
                    <td>{o.table_number}</td>
                    <td>{o.branch_name ?? "—"}</td>
                    <td className="num">{fmtMoney(o.subtotal)}</td>
                    <td className="num">{fmtMoney(o.tax_total)}</td>
                    <td className="num">
                      <strong>{fmtMoney(o.total_amount)}</strong>
                    </td>
                    <td className="nowrap">{fmtDateDMY(o.created_at?.slice(0, 10))}</td>
                    <td>
                      <OrderStatusBadge status={o.status} />
                    </td>
                    <td className="row-actions">
                      <Link className="btn btn-sm btn-outline-primary" to={`/restaurant/orders/${o.id}`}>
                        {canEdit ? "فتح ومعالجة" : "عرض"}
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

// ---------- إنشاء طلب ----------

export function RestaurantOrderNewPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canCreate = hasPerm("restaurant:create");
  const navigate = useNavigate();

  const [table, setTable] = useState("");
  // شاشة إنشاء: تبدأ بفرع المستخدم النشط لا بفرع فارغ (بند ٩٩).
  const [branch, setBranch] = useDefaultBranch();
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<DraftLine[]>([emptyDraftLine()]);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const menu = useLoad<MenuItem[]>(
    () => apiGet<MenuItem[]>(`/restaurant/menu-items/?company=${companyId}`),
    [companyId],
  );
  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );

  const totals = draftTotals(lines);

  const setLine = (i: number, patch: Partial<DraftLine>) =>
    setLines((prev) => prev.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));

  const pickItem = (i: number, id: string) => {
    const item = (menu.data ?? []).find((m) => String(m.id) === id);
    setLine(i, {
      menu_item: id,
      description: item?.name ?? "",
      unit_price: item ? String(item.price) : "",
    });
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canCreate || saving) return;
    if (!table.trim()) return setError("أدخل رقم الطاولة.");
    const valid = lines.filter((l) => l.menu_item && Number(l.quantity) > 0);
    if (valid.length === 0) return setError("أضف بندًا واحدًا على الأقل بكمية أكبر من صفر.");
    setError(null);
    setSaving(true);
    try {
      const created = await apiPost<RestaurantOrder>("/restaurant/orders/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        table_number: table.trim(),
        notes: notes.trim(),
        lines: valid.map((l) => ({
          menu_item: Number(l.menu_item),
          description: l.description,
          quantity: Number(l.quantity),
          unit_price: Number(l.unit_price || 0),
          tax_rate: Number(l.tax_rate || 0),
        })),
      });
      navigate(`/restaurant/orders/${created.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ الطلب");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader title="طلب جديد" subtitle="بنود الطلب من قائمة الطعام، والضريبة تُحسب لكل بند بنسبته" />
      <div style={{ marginBottom: "0.75rem" }}>
        <Link className="btn btn-outline-secondary" to="/restaurant/orders">
          ← رجوع للطلبات
        </Link>
      </div>
      <Card title="بيانات الطلب">
        {!canCreate ? (
          <p className="muted">إنشاء الطلبات يحتاج صلاحية إضافة على المطعم.</p>
        ) : (
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>رقم الطاولة *</span>
                <input value={table} onChange={(e) => setTable(e.target.value)} required />
              </label>
              <label className="field">
                <span>الفرع</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)}>
                  <option value="">— فرعي الافتراضي —</option>
                  {(branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field" style={{ gridColumn: "1 / -1" }}>
                <span>ملاحظات</span>
                <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
              </label>
            </div>

            <h3 className="sub-title">البنود</h3>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الصنف</th>
                    <th className="num">الكمية</th>
                    <th className="num">سعر الوحدة</th>
                    <th className="num">ضريبة %</th>
                    <th className="num">الإجمالي</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {lines.map((l, i) => {
                    const net = Number(l.quantity || 0) * Number(l.unit_price || 0);
                    const tax = lineTax(net, Number(l.tax_rate || 0));
                    return (
                      <tr key={i}>
                        <td>
                          <select
                            aria-label="الصنف"
                            value={l.menu_item}
                            onChange={(e) => pickItem(i, e.target.value)}
                          >
                            <option value="">— اختر الصنف —</option>
                            {(menu.data ?? []).map((m) => (
                              <option key={m.id} value={String(m.id)}>
                                {m.name}
                                {m.is_available ? "" : " (غير متاح)"}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td className="num">
                          <input
                            aria-label="الكمية"
                            type="number"
                            min="0.001"
                            step="0.001"
                            value={l.quantity}
                            onChange={(e) => setLine(i, { quantity: e.target.value })}
                          />
                        </td>
                        <td className="num">
                          <input
                            aria-label="سعر الوحدة"
                            type="number"
                            min="0"
                            step="0.01"
                            value={l.unit_price}
                            onChange={(e) => setLine(i, { unit_price: e.target.value })}
                          />
                        </td>
                        <td className="num">
                          <input
                            aria-label="ضريبة البند %"
                            type="number"
                            min="0"
                            max="100"
                            step="0.01"
                            value={l.tax_rate}
                            onChange={(e) => setLine(i, { tax_rate: e.target.value })}
                          />
                        </td>
                        <td className="num">{fmtMoney(net + tax)}</td>
                        <td className="row-actions">
                          <Button
                            variant="outline-secondary"
                            size="sm"
                            type="button"
                            disabled={lines.length === 1}
                            onClick={() => setLines((prev) => prev.filter((_, idx) => idx !== i))}
                          >
                            حذف
                          </Button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <div className="form-actions">
              <Button
                variant="outline-secondary"
                type="button"
                onClick={() => setLines((prev) => [...prev, emptyDraftLine()])}
              >
                + إضافة بند
              </Button>
            </div>

            <div className="total-bar" data-testid="order-totals">
              قبل الضريبة: <strong>{fmtMoney(totals.subtotal)}</strong> · الضريبة:{" "}
              <strong>{fmtMoney(totals.tax)}</strong> · الإجمالي:{" "}
              <strong>{fmtMoney(totals.total)}</strong>
            </div>

            <ErrorBox message={error} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ الطلب"}
              </Button>
            </div>
          </form>
        )}
      </Card>
    </div>
  );
}

// ---------- تفاصيل الطلب ----------

export function RestaurantOrderDetailPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canEdit = hasPerm("restaurant:edit");
  const navigate = useNavigate();

  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const order = useLoad<RestaurantOrder>(
    () => apiGet<RestaurantOrder>(`/restaurant/orders/${id}/?company=${companyId}`),
    [id, companyId, reloadKey],
  );

  // مرتجع جزئي: كميات مختارة من البنود.
  const [returnQty, setReturnQty] = useState<Record<number, string>>({});
  const [returnReason, setReturnReason] = useState("");

  const selectedReturn = useMemo(() => {
    const rows = (order.data?.lines ?? [])
      .map((l) => {
        const raw = returnQty[l.id ?? -1];
        const qty = Number(raw ?? 0);
        const remaining = remainingQuantity(l);
        return { line: l, qty: Number.isFinite(qty) ? qty : 0, remaining };
      })
      .filter((r) => r.qty > 0 && r.line.id != null);
    const subtotal = rows.reduce((s, r) => s + r.qty * Number(r.line.unit_price ?? 0), 0);
    const tax = rows.reduce(
      (s, r) => s + lineTax(r.qty * Number(r.line.unit_price ?? 0), Number(r.line.tax_rate ?? 0)),
      0,
    );
    return { rows, subtotal, tax, total: subtotal + tax };
  }, [order.data, returnQty]);

  const submitReturn = async () => {
    if (!order.data || busy) return;
    if (selectedReturn.rows.length === 0) {
      setError("حدد كمية من بند واحد على الأقل للترجيع.");
      return;
    }
    const over = selectedReturn.rows.find((r) => r.qty > r.remaining);
    if (over) {
      setError(`الكمية المرتجعة من بند «${over.line.description || over.line.id}» أكبر من المتبقي (${over.remaining}).`);
      return;
    }
    if (
      !window.confirm(
        `تسجيل مرتجع بقيمة ${fmtMoney(selectedReturn.total)} (منها ضريبة ${fmtMoney(selectedReturn.tax)})؟ سيُعكس نصيب البنود من نفس خزينة القبض.`,
      )
    )
      return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await apiPost(`/restaurant/orders/${order.data.id}/returns/`, {
        reason: returnReason.trim(),
        lines: selectedReturn.rows.map((r) => ({ line: r.line.id, quantity: r.qty })),
      });
      setReturnQty({});
      setReturnReason("");
      setNotice("سُجّل المرتجع.");
      setReloadKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تسجيل المرتجع");
    } finally {
      setBusy(false);
    }
  };

  const changeStatus = async (status: string) => {
    if (!order.data || busy) return;
    setError(null);
    setBusy(true);
    try {
      await apiPatch(`/restaurant/orders/${order.data.id}/`, { status });
      setReloadKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تغيير الحالة");
    } finally {
      setBusy(false);
    }
  };

  // إلغاء الطلب المدفوع: سبب إلزامي، ولا يظهر إلا لطلب مدفوع بلا أي مرتجع.
  const [cancelReason, setCancelReason] = useState("");
  const [cancelOpen, setCancelOpen] = useState(false);
  const canCancel =
    canEdit &&
    order.data?.status === "PAID" &&
    (order.data?.returns ?? []).length === 0;

  const submitCancel = async () => {
    if (!order.data || busy) return;
    const reason = cancelReason.trim();
    if (!reason) {
      setError("سبب الإلغاء إلزامي — اكتبه قبل الإلغاء.");
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await apiPost(`/restaurant/orders/${order.data.id}/cancel/`, { reason });
      setCancelOpen(false);
      setCancelReason("");
      setNotice("أُلغي الطلب.");
      setReloadKey((k) => k + 1);
    } catch (err) {
      const message = err instanceof Error ? err.message : "تعذّر إلغاء الطلب";
      // الخادم الذي لا يعرف المسار بعد يرد 404: رسالة واضحة بدل خطأ غامض.
      setError(/^خطأ 404|Not found|غير موجود/i.test(message)
        ? "إلغاء الطلب المدفوع غير متاح على هذا الخادم بعد (الميزة لم تُنشر)."
        : message);
    } finally {
      setBusy(false);
    }
  };

  const removeOrder = async () => {
    if (!order.data) return;
    if (!window.confirm(`حذف طلب الطاولة ${order.data.table_number}؟`)) return;
    setBusy(true);
    setError(null);
    try {
      await apiDelete(`/restaurant/orders/${order.data.id}/`);
      navigate("/restaurant/orders");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حذف الطلب");
      setBusy(false);
    }
  };

  if (order.loading) return <Loading label="جارٍ تحميل الطلب…" />;
  if (order.error) return <ErrorBox message={order.error} />;
  if (!order.data) return <EmptyState title="الطلب غير موجود." />;

  const o = order.data;
  const hasReturns = (o.returns ?? []).length > 0;

  return (
    <div>
      <PageHeader
        title={`طلب طاولة ${o.table_number}`}
        subtitle={`#${o.id} — ${o.branch_name ?? "بلا فرع"} — ${fmtDateDMY(o.created_at?.slice(0, 10))}`}
      />
      <div style={{ marginBottom: "0.75rem" }}>
        <Link className="btn btn-outline-secondary" to="/restaurant/orders">
          ← رجوع للطلبات
        </Link>
      </div>

      <ErrorBox message={error} />
      {notice && <div className="success-box">{notice}</div>}

      <Card title="الطلب">
        <div className="form-grid">
          <label className="field">
            <span>الحالة</span>
            <div>
              <OrderStatusBadge status={o.status} />
            </div>
          </label>
          <label className="field">
            <span>الفرع</span>
            <input value={o.branch_name ?? "—"} readOnly />
          </label>
          <label className="field">
            <span>قبل الضريبة</span>
            <input className="num" value={fmtMoney(o.subtotal)} readOnly />
          </label>
          <label className="field">
            <span>الضريبة</span>
            <input className="num" value={fmtMoney(o.tax_total)} readOnly />
          </label>
          <label className="field">
            <span>الإجمالي</span>
            <input className="num" value={fmtMoney(o.total_amount)} readOnly />
          </label>
          <label className="field">
            <span>الخزينة التي قبضت</span>
            <input value={o.treasury_account_name ?? (o.status === "PAID" ? "غير معروضة من الخادم" : "—")} readOnly />
          </label>
        </div>
        {o.notes ? <p className="muted">ملاحظات: {o.notes}</p> : null}

        <h3 className="sub-title">البنود</h3>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>الصنف</th>
                <th className="num">الكمية</th>
                <th className="num">المرتجع</th>
                <th className="num">المتبقي</th>
                <th className="num">سعر الوحدة</th>
                <th className="num">ضريبة %</th>
                <th className="num">الإجمالي</th>
                {canEdit && o.status === "PAID" && <th className="num">كمية الترجيع</th>}
              </tr>
            </thead>
            <tbody>
              {(o.lines ?? []).map((l) => {
                const remaining = remainingQuantity(l);
                const net = Number(l.quantity ?? 0) * Number(l.unit_price ?? 0);
                return (
                  <tr key={l.id}>
                    <td>{l.description || l.menu_item_name || "—"}</td>
                    <td className="num">{Number(l.quantity ?? 0)}</td>
                    <td className="num">{Number(l.returned_quantity ?? 0)}</td>
                    <td className="num">{remaining}</td>
                    <td className="num">{fmtMoney(l.unit_price)}</td>
                    <td className="num">{Number(l.tax_rate ?? 0)}</td>
                    <td className="num">{fmtMoney(net + lineTax(net, Number(l.tax_rate ?? 0)))}</td>
                    {canEdit && o.status === "PAID" && (
                      <td className="num">
                        <input
                          aria-label={`كمية ترجيع ${l.description || l.id}`}
                          type="number"
                          min="0"
                          max={remaining}
                          step="0.001"
                          disabled={remaining <= 0}
                          value={returnQty[l.id ?? -1] ?? ""}
                          onChange={(e) =>
                            setReturnQty((prev) => ({ ...prev, [l.id ?? -1]: e.target.value }))
                          }
                        />
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {canEdit && o.status === "PAID" && (
          <>
            <h3 className="sub-title">مرتجع جزئي بالكميات</h3>
            <div className="form-grid">
              <label className="field" style={{ gridColumn: "1 / -1" }}>
                <span>سبب المرتجع (اختياري)</span>
                <input
                  value={returnReason}
                  onChange={(e) => setReturnReason(e.target.value)}
                  placeholder="مثال: طبق رجع من الطاولة"
                />
              </label>
            </div>
            <div className="total-bar" data-testid="return-totals">
              قبل الضريبة: <strong>{fmtMoney(selectedReturn.subtotal)}</strong> ·
              الضريبة: <strong>{fmtMoney(selectedReturn.tax)}</strong> · المبلغ
              المرتجع: <strong>{fmtMoney(selectedReturn.total)}</strong>
            </div>
            <div className="form-actions">
              <Button variant="primary" type="button" disabled={busy} onClick={() => void submitReturn()}>
                {busy ? "جارٍ التنفيذ…" : "تسجيل المرتجع"}
              </Button>
            </div>
          </>
        )}

        <h3 className="sub-title">المرتجعات</h3>
        {hasReturns ? (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>التاريخ</th>
                  <th className="num">قبل الضريبة</th>
                  <th className="num">الضريبة</th>
                  <th className="num">الإجمالي</th>
                  <th>السبب</th>
                </tr>
              </thead>
              <tbody>
                {(o.returns ?? []).map((r) => (
                  <tr key={r.id}>
                    <td className="nowrap">{fmtDateDMY(r.return_date)}</td>
                    <td className="num">{fmtMoney(r.subtotal)}</td>
                    <td className="num">{fmtMoney(r.tax_total)}</td>
                    <td className="num">{fmtMoney(r.total)}</td>
                    <td>{r.reason || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted small">لا توجد مرتجعات على هذا الطلب.</p>
        )}

        {canEdit && (
          <>
            <h3 className="sub-title">إجراءات</h3>
            <div className="form-actions">
              {o.status === "PENDING" && (
                <Button variant="outline-secondary" type="button" disabled={busy} onClick={() => void changeStatus("PREPARING")}>
                  بدء التحضير
                </Button>
              )}
              {o.status === "PREPARING" && (
                <Button variant="outline-secondary" type="button" disabled={busy} onClick={() => void changeStatus("SERVED")}>
                  تم التقديم
                </Button>
              )}
              {(o.status === "PENDING" || o.status === "PREPARING" || o.status === "SERVED") && (
                <Button variant="primary" type="button" disabled={busy} onClick={() => void changeStatus("PAID")}>
                  تسجيل الدفع
                </Button>
              )}
              {canCancel && (
                <Button
                  variant="danger"
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setError(null);
                    setCancelOpen(true);
                  }}
                >
                  إلغاء الطلب المدفوع
                </Button>
              )}
              {o.status !== "PAID" && !hasReturns && (
                <Button variant="outline-danger" type="button" disabled={busy} onClick={() => void removeOrder()}>
                  حذف الطلب
                </Button>
              )}
            </div>
            {cancelOpen && canCancel && (
              <div className="form-grid" style={{ marginTop: "0.75rem" }}>
                <label className="field" style={{ gridColumn: "1 / -1" }}>
                  <span>سبب الإلغاء * (إلزامي)</span>
                  <input
                    aria-label="سبب الإلغاء"
                    value={cancelReason}
                    onChange={(e) => setCancelReason(e.target.value)}
                    placeholder="مثال: العميل ألغى الطلب بعد الدفع"
                  />
                </label>
                <div className="form-actions">
                  <Button variant="danger" type="button" disabled={busy} onClick={() => void submitCancel()}>
                    تأكيد الإلغاء
                  </Button>
                  <Button
                    variant="outline-secondary"
                    type="button"
                    disabled={busy}
                    onClick={() => {
                      setCancelOpen(false);
                      setCancelReason("");
                    }}
                  >
                    تراجع
                  </Button>
                </div>
              </div>
            )}
          </>
        )}

        {o.accounting_note ? <p className="muted small">{o.accounting_note}</p> : null}
      </Card>
    </div>
  );
}

/** الشاشة القديمة كانت Stub عامًا؛ هذا التصدير يحافظ على المسار القديم. */
export default RestaurantOrdersPage;

// يُستخدم في اختبارات الشاشة
export type { Partner };
