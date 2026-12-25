import { useEffect, useState, type FormEvent } from "react";
import { useBusyGuard } from "../hooks/useBusyGuard";
import { apiDelete, apiGet, apiPatch, apiPost, fmtMoney } from "../api";
import { Card, DataTable, ErrorBox } from "./ui";
import { RowActions } from "./RowActions";

export interface InvoiceAdjustmentItem {
  id: number;
  customer?: number;
  customer_name?: string;
  patient?: number;
  patient_name?: string;
  name: string;
  kind: string;
  calc_type: string;
  value: number | string;
  account: number;
  account_name?: string;
  tax_rate: number | string;
  return_policy?: string;
  return_policy_display?: string;
  apply_by_default: boolean;
  is_active: boolean;
  sort_order: number;
}

export interface InvoiceAdjustmentSnapshot {
  id: number;
  item: number;
  name: string;
  kind: string;
  amount: number | string;
  account_name?: string;
  tax_rate: number | string;
  return_policy?: string;
  return_policy_display?: string;
}

type OwnerField = "customer" | "patient";

export function useAdjustmentSelection(
  endpoint: string,
  companyId: number | null,
  ownerField: OwnerField,
  ownerId: string | number | null | undefined,
) {
  const [items, setItems] = useState<InvoiceAdjustmentItem[]>([]);
  const [selected, setSelected] = useState<Record<number, string>>({});
  useEffect(() => {
    if (!companyId || !ownerId) {
      setItems([]);
      setSelected({});
      return;
    }
    apiGet<InvoiceAdjustmentItem[]>(
      `${endpoint}?company=${companyId}&${ownerField}=${ownerId}`,
    )
      .then((rows) => {
        const active = (Array.isArray(rows) ? rows : []).filter((r) => r.is_active);
        setItems(active);
        setSelected(
          Object.fromEntries(active.filter((r) => r.apply_by_default).map((r) => [r.id, ""])),
        );
      })
      .catch(() => setItems([]));
  }, [companyId, endpoint, ownerField, ownerId]);
  const payload = Object.entries(selected).map(([item, amount]) => ({
    item: Number(item),
    ...(amount !== "" ? { amount: Number(amount) } : {}),
  }));
  return { items, selected, setSelected, payload };
}

export function AdjustmentSelection({
  items,
  selected,
  setSelected,
}: {
  items: InvoiceAdjustmentItem[];
  selected: Record<number, string>;
  setSelected: (value: Record<number, string>) => void;
}) {
  if (items.length === 0) return null;
  return (
    <div>
      <h3 className="sub-title">إضافات وخصومات العميل</h3>
      {items.map((item) => (
        <label key={item.id} className="field">
          <span>
            <input
              type="checkbox"
              checked={item.id in selected}
              onChange={(e) => {
                const next = { ...selected };
                if (e.target.checked) next[item.id] = "";
                else delete next[item.id];
                setSelected(next);
              }}
            />{" "}
            {item.name} ({item.kind === "DEDUCTION" ? "خصم" : "إضافة"} —{" "}
            {item.calc_type === "PERCENT" ? `${item.value}%` : fmtMoney(item.value)})
            {item.return_policy
              ? ` — عند المرتجع: ${item.return_policy === "KEEP" ? "يبقى" : "يُعكس بنسبة المرتجع"}`
              : ""}
          </span>
          {item.id in selected && (
            <input
              type="number"
              min="0"
              step="0.01"
              placeholder="مبلغ بديل (اختياري)"
              value={selected[item.id]}
              onChange={(e) => setSelected({ ...selected, [item.id]: e.target.value })}
            />
          )}
        </label>
      ))}
    </div>
  );
}

export function AdjustmentItemsCard({
  endpoint,
  companyId,
  ownerField,
  ownerLabel,
  owners,
  title,
  showReturnPolicy = false,
}: {
  endpoint: string;
  companyId: number | null;
  ownerField: OwnerField;
  ownerLabel: string;
  owners: { id: number; name: string }[];
  title: string;
  showReturnPolicy?: boolean;
}) {
  const [items, setItems] = useState<InvoiceAdjustmentItem[]>([]);
  const [accounts, setAccounts] = useState<
    { id: number; code?: string; name_ar?: string; name?: string; is_active?: boolean }[]
  >([]);
  const [ownerFilter, setOwnerFilter] = useState("");
  const empty = {
    owner: "", name: "", kind: "ADDITION", calc_type: "FIXED", value: "",
    account: "", tax_rate: "0", return_policy: "REVERSE_PROPORTIONALLY",
    apply_by_default: true, is_active: true, sort_order: "0",
  };
  const [form, setForm] = useState(empty);
  const [editingId, setEditingId] = useState<number | null>(null);
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  // بند ٦٦: بند الإضافة/الخصم كان يُضاف مرتين بضغطتين.
  const { busy, guard } = useBusyGuard();
  const reload = () => {
    if (!companyId) return;
    const q = `company=${companyId}${ownerFilter ? `&${ownerField}=${ownerFilter}` : ""}`;
    apiGet<InvoiceAdjustmentItem[]>(`${endpoint}?${q}`)
      .then((rows) => setItems(Array.isArray(rows) ? rows : []))
      .catch((e) => setError(e instanceof Error ? e.message : "تعذّر التحميل"));
  };
  useEffect(reload, [companyId, endpoint, ownerField, ownerFilter]);
  useEffect(() => {
    if (companyId)
      apiGet(`/accounting/accounts/?company=${companyId}`)
        .then((v: any) => setAccounts(Array.isArray(v) ? v : (v?.results ?? [])))
        .catch(() => {});
  }, [companyId]);
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر التنفيذ");
    }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const { owner, return_policy, ...rest } = form;
    const payload = {
      ...rest,
      ...(showReturnPolicy ? { return_policy } : {}),
      [ownerField]: Number(owner),
      account: Number(form.account),
      sort_order: Number(form.sort_order || 0),
      // الحقل الممسوح يصل "" فيرفضه الخادم (Decimal) بدل اعتباره صفرًا.
      value: form.value === "" ? 0 : Number(form.value),
      tax_rate: form.tax_rate === "" ? 0 : Number(form.tax_rate),
    };
    void guard(() => run(async () => {
      if (editingId) await apiPatch(`${endpoint}${editingId}/`, payload);
      else await apiPost(endpoint, payload);
      setEditingId(null);
      setForm({ ...empty, owner: ownerFilter });
    }));
  };
  return (
    <Card title={title}>
      <p className="muted">لكل بند حسابه المقابل في دليل الحسابات، ويُحفظ كلقطة على الفاتورة.</p>
      <ErrorBox message={error} />
      <label className="field">
        <span>عرض بنود {ownerLabel}</span>
        <select value={ownerFilter} onChange={(e) => setOwnerFilter(e.target.value)}>
          <option value="">الكل</option>
          {owners.map((o) => (
            <option key={o.id} value={o.id}>{o.name}</option>
          ))}
        </select>
      </label>
      {items.length > 0 && (
        <DataTable<InvoiceAdjustmentItem>
          columns={[
            { key: "owner", header: ownerLabel, render: (item) => item.customer_name ?? item.patient_name ?? "—" },
            { key: "name", header: "البند", emphasis: "name", render: (item) => item.name },
            { key: "kind", header: "النوع", render: (item) => item.kind === "DEDUCTION" ? "خصم" : "إضافة" },
            {
              key: "value",
              header: "القيمة",
              numeric: true,
              render: (item) => item.calc_type === "PERCENT" ? `${item.value}%` : fmtMoney(item.value),
            },
            { key: "actions", header: "إجراءات", render: (item) => (
                <RowActions
                  primary={
                    <button type="button" className="btn btn-sm btn-outline-primary" onClick={() => {
                      setEditingId(item.id);
                      setForm({
                        owner: String(item.customer ?? item.patient ?? ""), name: item.name,
                        kind: item.kind, calc_type: item.calc_type, value: String(item.value),
                        account: String(item.account), tax_rate: String(item.tax_rate),
                        return_policy: item.return_policy ?? "REVERSE_PROPORTIONALLY",
                        apply_by_default: item.apply_by_default, is_active: item.is_active,
                        sort_order: String(item.sort_order),
                      });
                    }}>تعديل</button>
                  }
                >
                  <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => void run(() => apiPatch(`${endpoint}${item.id}/`, { is_active: !item.is_active }))}>
                    {item.is_active ? "إيقاف" : "تفعيل"}
                  </button>
                  <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => {
                    if (window.confirm(`حذف بند «${item.name}»؟`))
                      void run(() => apiDelete(`${endpoint}${item.id}/`));
                  }}>حذف</button>
                  <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => setExpandedId(expandedId === item.id ? null : item.id)}>
                    {expandedId === item.id ? "إخفاء التفاصيل" : "التفاصيل"}
                  </button>
                </RowActions>
              ),
            },
          ]}
          rows={items}
          rowKey={(item) => item.id}
          renderDetailRow={(item) =>
            expandedId === item.id ? (
            <div className="form-grid">
              <div className="field"><span>الحساب</span><div>{item.account_name ?? "—"}</div></div>
              <div className="field"><span>ضريبة %</span><div>{item.tax_rate}</div></div>
              {showReturnPolicy && (
                <div className="field">
                  <span>عند المرتجع</span>
                  <div>{item.return_policy === "KEEP" ? "يبقى" : "يُعكس بنسبة المرتجع"}</div>
                </div>
              )}
              <div className="field"><span>افتراضي</span><div>{item.apply_by_default ? "نعم" : "لا"}</div></div>
              <div className="field"><span>نشط</span><div>{item.is_active ? "نعم" : "لا"}</div></div>
            </div>
            ) : null
          }
          searchText={(item) => [
            item.customer_name ?? item.patient_name ?? "",
            item.name,
            item.kind === "DEDUCTION" ? "خصم" : "إضافة",
            item.value,
            item.account_name ?? "",
            item.tax_rate,
            item.return_policy ?? "",
            item.apply_by_default ? "افتراضي" : "",
            item.is_active ? "نشط" : "غير نشط",
          ].join(" ")}
          tableClassName="table--mobile-cards"
        />
      )}
      <h3 className="card-subtitle">{editingId ? "تعديل بند" : "بند جديد"}</h3>
      <form className="form-grid" onSubmit={submit}>
        <label className="field"><span>{ownerLabel} *</span>
          <select required value={form.owner} onChange={(e) => setForm({ ...form, owner: e.target.value })}>
            <option value="">— اختر —</option>
            {owners.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
          </select>
        </label>
        <label className="field"><span>اسم البند *</span>
          <input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        </label>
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
            {accounts.filter((a) => a.is_active !== false).map((a) => (
              <option key={a.id} value={a.id}>{a.code} — {a.name_ar ?? a.name}</option>
            ))}
          </select>
        </label>
        <label className="field"><span>نسبة الضريبة %</span>
          <input type="number" step="any" min="0" value={form.tax_rate} onChange={(e) => setForm({ ...form, tax_rate: e.target.value })} />
        </label>
        {showReturnPolicy && (
          <label className="field"><span>سياسة المرتجع</span>
            <select value={form.return_policy} onChange={(e) => setForm({ ...form, return_policy: e.target.value })}>
              <option value="REVERSE_PROPORTIONALLY">يُعكس بنسبة المرتجع</option>
              <option value="KEEP">يبقى ولا يُعكس</option>
            </select>
          </label>
        )}
        <label className="field"><span>الترتيب</span>
          <input type="number" min="0" value={form.sort_order} onChange={(e) => setForm({ ...form, sort_order: e.target.value })} />
        </label>
        <label className="field"><span>يُطبق افتراضيًا</span>
          <input type="checkbox" checked={form.apply_by_default} onChange={(e) => setForm({ ...form, apply_by_default: e.target.checked })} />
        </label>
        <label className="field"><span>نشط</span>
          <input type="checkbox" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} />
        </label>
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={busy}>
            {busy ? "جارٍ الحفظ…" : editingId ? "حفظ التعديل" : "إضافة البند"}
          </button>
        </div>
      </form>
    </Card>
  );
}
