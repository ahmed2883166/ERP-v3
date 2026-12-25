import { useContractingLookups } from "./shared";
import { DataTable, PageHeader } from "../../components/ui";
import { RowActions } from "../../components/RowActions";
import { useEffect, useState, type FormEvent } from "react";
import { useBusyGuard } from "../../hooks/useBusyGuard";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  fmtMoney,
  type ContractingAdjustmentItem,
} from "../../api";
import { Card, ErrorBox } from "../../components/ui";
import { usePermissions } from "../../permissions";

function AdjustmentItemsCard({ companyId, customers }: { companyId: number | null; customers: { id: number; name: string }[] }) {
  // الشاشة كانت بلا أي فحص صلاحية: من يفتحها يرى النموذج وأزرار الحذف
  // ويجرّبها فيرد الخادم 403 — الفحص هنا يخفي ما لا يملكه المستخدم.
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const canCreate = hasPerm("contracting:create");
  const canEdit = hasPerm("contracting:edit");
  const canDelete = hasPerm("contracting:delete");
  const [items, setItems] = useState<ContractingAdjustmentItem[]>([]);
  const [accounts, setAccounts] = useState<{ id: number; code?: string; name_ar?: string; name?: string }[]>([]);
  const [customerFilter, setCustomerFilter] = useState("");
  const [form, setForm] = useState({ customer: "", name: "", kind: "ADDITION", calc_type: "FIXED", value: "", account: "", tax_rate: "0", apply_by_default: true, is_active: true, sort_order: "0" });
  const [editingId, setEditingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  // بند ٦٦: بند المستخلص كان يُضاف مرتين بضغطتين.
  const { busy, guard } = useBusyGuard();
  const reload = () => {
    if (!companyId) return;
    const q = `company=${companyId}${customerFilter ? `&customer=${customerFilter}` : ""}`;
    apiGet<ContractingAdjustmentItem[]>(`/contracting/invoice-adjustment-items/?${q}`)
      .then((rows) => setItems(Array.isArray(rows) ? rows : []))
      .catch((e) => setError(e instanceof Error ? e.message : "تعذّر التحميل"));
  };
  useEffect(reload, [companyId, customerFilter]);
  useEffect(() => {
    if (companyId) apiGet(`/accounting/accounts/?company=${companyId}`).then((v: any) => setAccounts(Array.isArray(v) ? v : v?.results ?? [])).catch(() => {});
  }, [companyId]);
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try { await fn(); reload(); } catch (e) { setError(e instanceof Error ? e.message : "تعذّر التنفيذ"); }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (editingId !== null ? !canEdit : !canCreate) return;
    const payload = {
      ...form,
      customer: Number(form.customer),
      account: Number(form.account),
      sort_order: Number(form.sort_order || 0),
      // الممسوح "" كان يرفضه الخادم في حقول Decimal.
      value: form.value === "" ? 0 : Number(form.value),
      tax_rate: form.tax_rate === "" ? 0 : Number(form.tax_rate),
    };
    void guard(() => run(async () => {
      if (editingId) await apiPatch(`/contracting/invoice-adjustment-items/${editingId}/`, payload);
      else await apiPost("/contracting/invoice-adjustment-items/", payload);
      setEditingId(null);
      setForm({ customer: customerFilter, name: "", kind: "ADDITION", calc_type: "FIXED", value: "", account: "", tax_rate: "0", apply_by_default: true, is_active: true, sort_order: "0" });
    }));
  };
  return (
    <Card>
      <p className="muted">بنود خاصة بكل عميل تظهر عند إنشاء مستخلص مشروعه، ولكل بند حسابه المقابل في دليل الحسابات.</p>
      <ErrorBox message={error} />
      <label className="field"><span>عرض بنود عميل</span>
        <select value={customerFilter} onChange={(e) => setCustomerFilter(e.target.value)}>
          <option value="">كل العملاء</option>
          {customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
      </label>
      {items.length > 0 && (
        <DataTable
          columns={[
            { key: "c1", header: "العميل", render: (item) => item.customer_name },
            { key: "c2", header: "البند", text: true, render: (item) => item.name },
            { key: "c3", header: "النوع", render: (item) => (item.kind === "DEDUCTION" ? "خصم" : "إضافة") },
            {
              key: "c4",
              header: "القيمة",
              numeric: true,
              render: (item) => (item.calc_type === "PERCENT" ? `${item.value}%` : fmtMoney(item.value)),
            },
            { key: "c5", header: "الحساب", render: (item) => item.account_name },
            ...(canEdit || canDelete
              ? [{
                  key: "actions",
                  header: "إجراءات",
                  render: (item: ContractingAdjustmentItem) => (
                    <RowActions
                      primary={
                        canEdit ? (
                          <button type="button" className="btn btn-sm btn-outline-primary" onClick={() => { setEditingId(item.id); setForm({ customer: String(item.customer), name: item.name, kind: item.kind, calc_type: item.calc_type, value: String(item.value), account: String(item.account), tax_rate: String(item.tax_rate), apply_by_default: item.apply_by_default, is_active: item.is_active, sort_order: String(item.sort_order) }); }}>تعديل</button>
                        ) : null
                      }
                    >
                      {canEdit && <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => void run(() => apiPatch(`/contracting/invoice-adjustment-items/${item.id}/`, { is_active: !item.is_active }))}>{item.is_active ? "إيقاف" : "تفعيل"}</button>}
                      {canDelete && <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => { if (window.confirm(`حذف بند «${item.name}»؟`)) void run(() => apiDelete(`/contracting/invoice-adjustment-items/${item.id}/`)); }}>حذف</button>}
                      <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => setExpandedId(expandedId === item.id ? null : item.id)}>{expandedId === item.id ? "إخفاء التفاصيل" : "التفاصيل"}</button>
                    </RowActions>
                  ),
                }]
              : []),
          ]}
          rows={items}
          rowKey={(item) => item.id}
          renderDetailRow={(item) =>
            expandedId === item.id ? (
            <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
              <span>ضريبة %: <strong>{item.tax_rate}</strong></span>
              <span>افتراضي: <strong>{item.apply_by_default ? "نعم" : "لا"}</strong></span>
              <span>نشط: <strong>{item.is_active ? "نعم" : "لا"}</strong></span>
            </div>
            ) : null
          }
          tableClassName="table--mobile-cards"
        />
      )}
      {(editingId !== null ? canEdit : canCreate) ? (
        <>
      <h3 className="card-subtitle">{editingId ? "تعديل بند" : "بند جديد"}</h3>
      <form className="form-grid" onSubmit={submit}>
        <label className="field"><span>العميل *</span>
          <select required value={form.customer} onChange={(e) => setForm({ ...form, customer: e.target.value })}>
            <option value="">— اختر العميل —</option>
            {customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </label>
        <label className="field"><span>اسم البند *</span><input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
        <label className="field"><span>النوع</span>
          <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
            <option value="ADDITION">إضافة</option><option value="DEDUCTION">خصم</option>
          </select>
        </label>
        <label className="field"><span>طريقة الحساب</span>
          <select value={form.calc_type} onChange={(e) => setForm({ ...form, calc_type: e.target.value })}>
            <option value="FIXED">مبلغ ثابت</option><option value="PERCENT">نسبة %</option>
          </select>
        </label>
        <label className="field"><span>{form.calc_type === "PERCENT" ? "النسبة %" : "المبلغ"}</span>
          <input required type="number" step="any" min="0" value={form.value} onChange={(e) => setForm({ ...form, value: e.target.value })} />
        </label>
        <label className="field"><span>الحساب المقابل *</span>
          <select required value={form.account} onChange={(e) => setForm({ ...form, account: e.target.value })}>
            <option value="">— اختر الحساب —</option>
            {accounts.map((a) => <option key={a.id} value={a.id}>{a.code ? `${a.code} — ` : ""}{a.name_ar ?? a.name}</option>)}
          </select>
        </label>
        <label className="field"><span>ضريبة البند %</span><input type="number" step="any" min="0" value={form.tax_rate} onChange={(e) => setForm({ ...form, tax_rate: e.target.value })} /></label>
        <label className="field"><span>الترتيب</span><input type="number" step="1" value={form.sort_order} onChange={(e) => setForm({ ...form, sort_order: e.target.value })} /></label>
        <label><input type="checkbox" checked={form.apply_by_default} onChange={(e) => setForm({ ...form, apply_by_default: e.target.checked })} /> يُطبق افتراضيًا</label>
        <label><input type="checkbox" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} /> نشط</label>
        <button className="btn btn-primary" type="submit" disabled={busy}>
          {busy ? "جارٍ الحفظ…" : editingId ? "حفظ التعديل" : "إضافة البند"}
        </button>
        {editingId && <button type="button" className="btn btn-outline-secondary" onClick={() => setEditingId(null)}>إلغاء</button>}
      </form>
        </>
      ) : (
        <p className="muted">عرض فقط — إضافة البنود وتعديلها يحتاج صلاحية contracting:create / contracting:edit.</p>
      )}
    </Card>
  );
}

export default function BillingAdjustmentsPage() {
  const { companyId, customers } = useContractingLookups();
  return (
    <div className="page">
      <PageHeader
        title="بنود إضافات وخصومات"
        subtitle="بنود خاصة بكل عميل تظهر عند إنشاء مستخلص مشروعه — لكل بند حسابه المقابل"
      />
      <AdjustmentItemsCard companyId={companyId} customers={customers.data ?? []} />
    </div>
  );
}
