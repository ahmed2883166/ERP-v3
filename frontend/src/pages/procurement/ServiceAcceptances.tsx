// استلام خدمة من المورّد (البند 10): تأكيد أن الخدمة قُدِّمت فعلًا
// قبل ترحيل فاتورتها. إن وُجد استلام على أمر الشراء فلا تُرحَّل
// فاتورته إلا باستلام معتمد يغطي كمياتها.
import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  type PurchaseOrder,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { DataTable, Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { today, useDocAction, useLookups } from "../commercial";
import {
  createServiceAcceptance,
  listServiceAcceptances,
  serviceAcceptanceAction,
  type PurchaseServiceAcceptance,
} from "./api";
import { readInput } from "../commercial";
import { fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { ProcStatusBadge } from "./status";
import { EmptyState } from "../../components/EmptyState";
import { SearchSelect } from "../../components/SearchSelect";

interface AccLineDraft {
  purchase_order_line: string;
  quantity_accepted: number;
}

export default function ServiceAcceptancesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("procurement:create");
  const canApprove = hasPerm("procurement:approve");
  // الإلغاء في الخادم procurement:edit — لا approve.
  const canEdit = hasPerm("procurement:edit");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/procurement/service-acceptances/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useDefaultBranch();
  const [supplier, setSupplier] = useState("");
  const [orderId, setOrderId] = useState("");
  const [accDate, setAccDate] = useState(today());
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<AccLineDraft[]>([
    { purchase_order_line: "", quantity_accepted: 1 },
  ]);
  const [notice, setNotice] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  const [expandedId, setExpandedId] = useState<number | null>(null);

  const orders = useLoad<PurchaseOrder[]>(
    () =>
      apiGet<PurchaseOrder[]>(
        `/purchasing/orders/?company=${companyId}${
          supplier ? `&supplier=${supplier}` : ""
        }`,
      ),
    [companyId, supplier],
  );
  const openOrders = (orders.data ?? []).filter((o) =>
    ["APPROVED", "PARTIAL"].includes(o.status ?? ""),
  );
  const selectedOrder = openOrders.find((o) => String(o.id) === orderId);

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    return q.toString();
  };
  const list = useLoad<PurchaseServiceAcceptance[]>(
    () => listServiceAcceptances(listUrl()),
    [companyId, debouncedSearch, status],
  );
  const reload = async () => {
    list.setData(await listServiceAcceptances(listUrl()));
  };
  const actions = useDocAction("/procurement/service-acceptances", reload);

  const setLine = (i: number, patch: Partial<AccLineDraft>) =>
    setLines((prev) => prev.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!branch) return setFormError("اختر الفرع.");
    if (!supplier) return setFormError("اختر المورّد.");
    if (!orderId) return setFormError("اختر أمر الشراء المعتمد.");
    for (let i = 0; i < lines.length; i += 1) {
      const l = lines[i];
      if (!l.purchase_order_line) continue;
      if (!Number.isFinite(l.quantity_accepted) || l.quantity_accepted <= 0) {
        return setFormError(`السطر ${i + 1}: أدخل كمية مستلَمة أكبر من صفر.`);
      }
    }
    const valid = lines.filter(
      (l) => l.purchase_order_line && l.quantity_accepted > 0,
    );
    if (valid.length === 0)
      return setFormError("أضف بندًا واحدًا على الأقل بكمية مستلَمة أكبر من صفر.");
    setFormError(null);
    setSaving(true);
    try {
      await createServiceAcceptance({
        company: companyId,
        branch: Number(branch),
        supplier: Number(supplier),
        purchase_order: Number(orderId),
        acceptance_date: accDate,
        notes: notes || undefined,
        lines: valid.map((l) => ({
          purchase_order_line: Number(l.purchase_order_line),
          quantity_accepted: l.quantity_accepted,
        })),
      });
      setLines([{ purchase_order_line: "", quantity_accepted: 1 }]);
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/procurement/service-acceptances");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء الاستلام");
    } finally {
      setSaving(false);
    }
  };

  const doAccept = async (a: PurchaseServiceAcceptance) => {
    try {
      await serviceAcceptanceAction(a.id, "accept");
      setNotice(
        `تم اعتماد استلام الخدمة ${a.number} — فاتورة الأمر ${a.order_number ?? ""} أصبحت قابلة للترحيل.`,
      );
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الاعتماد");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "استلام خدمة جديد" : "استلام الخدمات من الموردين"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "أكّد أن الخدمة (صيانة/استشارة/نقل) قُدِّمت فعلًا قبل ترحيل فاتورتها — فاتورة بلا استلام معتمد لا تُرحَّل"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/procurement/service-acceptances">← رجوع للقائمة</Link>
        </div>
      )}
      {notice && <div className="success-box">{notice}</div>}
      {isNew && canCreate && (
        <Card title="بيانات الاستلام">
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
                <span>المورّد *</span>
                <SearchSelect
                  bare
                  required
                  ariaLabel="المورّد"
                  value={supplier}
                  onChange={(v) => {
                    setSupplier(v);
                    setOrderId("");
                  }}
                  emptyLabel={null}
                  placeholder="اكتب الاسم أو الموبايل"
                  options={(lookups.suppliers.data ?? []).map((s) => ({
                    value: String(s.id),
                    label: s.name,
                    extra: [s.phone, s.tax_number].filter(Boolean).join(" "),
                  }))}
                />
              </label>
              <label className="field">
                <span>أمر الشراء (معتمد) *</span>
                <select
                  value={orderId}
                  onChange={(e) => {
                    setOrderId(e.target.value);
                    setLines([{ purchase_order_line: "", quantity_accepted: 1 }]);
                  }}
                  required
                >
                  <option value="">— اختر الأمر —</option>
                  {openOrders.map((o) => (
                    <option key={o.id} value={String(o.id)}>
                      {o.number} — {o.supplier_name ?? ""}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={accDate} onChange={(v) => setAccDate(v)} required />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            <h3 className="sub-title">بنود الخدمة المستلَمة</h3>
            {lines.map((l, i) => (
              <div key={i} className="line-row">
                <select
                  value={l.purchase_order_line}
                  onChange={(e) => setLine(i, { purchase_order_line: e.target.value })}
                >
                  <option value="">— اختر بند الأمر —</option>
                  {(selectedOrder?.lines ?? []).map((pol) => (
                    <option key={pol.id} value={String(pol.id)}>
                      {pol.product_name ?? pol.product} — الكمية {pol.quantity}
                      (المستلَم {pol.received_quantity ?? 0})
                    </option>
                  ))}
                </select>
                <input
                  type="number"
                  step="0.001"
                  min="0"
                  placeholder="الكمية المستلَمة"
                  value={l.quantity_accepted || ""}
                  onChange={(e) => setLine(i, { quantity_accepted: readInput(e.target.value) })}
                />
                <Button variant="primary" size="sm" type="button" onClick={() =>
                    setLines((p) => [...p, { purchase_order_line: "", quantity_accepted: 1 }])
                  }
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
                {saving ? "جارٍ الحفظ…" : "إنشاء الاستلام (مسودة)"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/procurement/service-acceptances">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="استلامات الخدمات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/procurement/service-acceptances/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الاستلام أو الأمر…"
          statusOptions={[
            { value: "DRAFT", label: "مسودة" },
            { value: "ACCEPTED", label: "مستلَمة" },
            { value: "CANCELLED", label: "ملغاة" },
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
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : (list.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد استلامات خدمات بعد." />
        ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rows={list.data ?? []}
            rowKey={(r) => r.id}
            columns={[
              { key: "c0", header: "الرقم", width: "9rem", render: (r) => r.number ?? r.id },
              { key: "c1", header: "التاريخ", date: true, render: (r) => fmtDateDMY(r.acceptance_date) },
              { key: "c2", header: "أمر الشراء", width: "9rem", render: (r) => r.order_number ?? r.purchase_order },
              {
                // «المستلِم» نزل سطرًا ثانويًا تحت المورّد: عمود 8rem كان
                // يخرج الجدول عن الحاوية عند 1024.
                key: "c3",
                header: "المورّد",
                emphasis: "name",
                render: (r) => r.supplier_name ?? "—",
                secondary: (r) => r.received_by_name ?? "—",
              },
              { key: "c5", header: "الحالة", render: (r) => <ProcStatusBadge status={r.status} /> },
              {
                key: "c6",
                header: "إجراءات",
                render: (r) => (
                  <>
<RowActions
                          primary={
                            <>
                              {r.status === "DRAFT" && canApprove && (
                                <Button variant="outline-primary" size="sm" type="button" disabled={actions.busy(r.id, "accept")} onClick={() => void doAccept(r)}
                                >
                                  اعتماد الاستلام
                                </Button>
                              )}
                              {r.status === "DRAFT" && canEdit && (
                                <Button variant="outline-danger" size="sm" type="button" disabled={actions.busy(r.id, "cancel")} onClick={() => actions.act(r.id, "cancel")}
                                >
                                  إلغاء
                                </Button>
                              )}
                            </>
                          }
                        >
                          <Button variant="outline-secondary" size="sm" type="button" onClick={() => setExpandedId(expandedId === r.id ? null : r.id)}
                          >
                            {expandedId === r.id ? "إخفاء البنود" : "البنود"}
                          </Button>
                        </RowActions>
                  </>
                ),
              },
            ]}
            renderDetailRow={(r) =>
              expandedId === r.id ? (
<div className="table-wrap">
                          <table className="table">
                            <thead>
                              <tr>
                                <th>البند</th>
                                <th>الكمية المستلَمة</th>
                              </tr>
                            </thead>
                            <tbody>
                              {(r.lines ?? []).map((l) => (
                                <tr key={l.id}>
                                  <td>{l.product_name ?? l.purchase_order_line}</td>
                                  <td>{l.quantity_accepted}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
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
