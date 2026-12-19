// أنواع العمولات في نقل البضائع: نسبة أو مبلغ مقطوع، واتجاه من يتحملها
// (العميل / صاحب العربية / المكتب)، وطبيعتها (إيراد ليّا أو التزام عليّا)،
// وحسابها من دليل حسابات الشركة. الحساب إلزامي، والبرنامج لا ينشئ حسابات.
import { useState, type CSSProperties, type FormEvent } from "react";
import { apiDelete, apiGet, apiPatch, apiPost, companyIdOf, fmtMoney, type Account } from "../../api";
import { useAuth } from "../../auth";
import { AccountPicker } from "../../components/AccountPicker";
import { Card, ErrorBox, PageHeader, StatusBadge, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { usePermissions } from "../../permissions";

type Row = Record<string, any>;

const DIRECTIONS: { value: string; label: string }[] = [
  { value: "CUSTOMER", label: "على العميل" },
  { value: "OWNER", label: "على صاحب العربية" },
  { value: "OFFICE", label: "على المكتب" },
];
const NATURES: { value: string; label: string }[] = [
  { value: "REVENUE", label: "إيراد ليّا" },
  { value: "LIABILITY", label: "التزام عليّا" },
];
const CALC_METHODS: { value: string; label: string }[] = [
  { value: "PERCENT", label: "نسبة من سعر الشحنة" },
  { value: "FIXED", label: "مبلغ مقطوع" },
];

const money = (value: unknown) => fmtMoney(value as number | string | null | undefined);
const asRows = (value: unknown): Row[] => (Array.isArray(value) ? (value as Row[]) : ((value as { results?: Row[] })?.results ?? []));
const labelOf = (list: { value: string; label: string }[], value: string) => list.find((item) => item.value === value)?.label ?? value;

/** قيمة النوع كما تُقرأ في الشاشة: نسبة أو مبلغ مقطوع. */
function valueLabel(row: Row): string {
  return row.calc_method === "PERCENT" ? `${money(row.rate)}%` : money(row.amount);
}

const BLANK: Row = {
  name: "",
  calc_method: "PERCENT",
  rate: "",
  amount: "",
  direction: "CUSTOMER",
  nature: "REVENUE",
  account: "",
  is_active: true,
  notes: "",
};

const clipStyle: CSSProperties = { overflowWrap: "anywhere" };

export function CommissionTypesPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm } = usePermissions();
  const canEdit = hasPerm("logistics:edit");
  const types = useLoad<Row[]>(
    () => apiGet(`/logistics/commission-types/?company=${companyId ?? 0}`).then(asRows),
    [companyId],
  );
  const accounts = useLoad<Account[]>(
    () => apiGet(`/accounting/accounts/?company=${companyId ?? 0}`).then((v) => (Array.isArray(v) ? (v as Account[]) : ((v as { results: Account[] }).results ?? []))),
    [companyId],
  );
  const [form, setForm] = useState<Row>(BLANK);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const reload = async () => types.setData(await apiGet(`/logistics/commission-types/?company=${companyId ?? 0}`).then(asRows));

  const payload = () => ({
    company: companyId,
    name: String(form.name).trim(),
    calc_method: form.calc_method,
    rate: form.calc_method === "PERCENT" ? form.rate : "0",
    amount: form.calc_method === "FIXED" ? form.amount : "0",
    direction: form.direction,
    nature: form.nature,
    account: form.account ? Number(form.account) : null,
    is_active: Boolean(form.is_active),
    notes: form.notes ?? "",
  });

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    try {
      if (editingId === null) await apiPost("/logistics/commission-types/", payload());
      else await apiPatch(`/logistics/commission-types/${editingId}/`, payload());
      setNotice(editingId === null ? "تم حفظ نوع العمولة" : "تم حفظ التعديل");
      setEditingId(null);
      setForm(BLANK);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الحفظ");
    }
  };

  const startEdit = (row: Row) => {
    setEditingId(row.id);
    setError(null);
    setNotice(null);
    setForm({
      name: row.name ?? "",
      calc_method: row.calc_method ?? "PERCENT",
      rate: row.calc_method === "PERCENT" ? String(row.rate ?? "") : "",
      amount: row.calc_method === "FIXED" ? String(row.amount ?? "") : "",
      direction: row.direction ?? "CUSTOMER",
      nature: row.nature ?? "REVENUE",
      account: row.account ? String(row.account) : "",
      is_active: row.is_active !== false,
      notes: row.notes ?? "",
    });
  };

  const run = async (fn: () => Promise<unknown>, message: string) => {
    setError(null);
    setNotice(null);
    try {
      await fn();
      setNotice(message);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تنفيذ العملية");
    }
  };

  return (
    <div>
      <PageHeader
        title="أنواع العمولات"
        subtitle="كل نوع عمولة: نسبة من سعر الشحنة أو مبلغ مقطوع، ومن يتحملها، وطبيعتها، وحسابها في دليل الحسابات. القيود تُرحَّل على الحساب المختار هنا."
      />
      <ErrorBox message={error ?? types.error ?? accounts.error} />
      {notice && <div className="success-box">{notice}</div>}
      <Card title={editingId !== null ? "تعديل نوع عمولة" : "نوع عمولة جديد"}>
        <form className="form-grid" onSubmit={(e) => void submit(e)}>
          <label>
            الاسم *
            <input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </label>
          <label>
            طريقة الحساب
            <select value={form.calc_method} onChange={(e) => setForm({ ...form, calc_method: e.target.value })}>
              {CALC_METHODS.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          {form.calc_method === "PERCENT" ? (
            <label>
              النسبة % *
              <input
                required
                type="number"
                step="any"
                min="0"
                max="100"
                value={form.rate}
                onChange={(e) => setForm({ ...form, rate: e.target.value })}
              />
            </label>
          ) : (
            <label>
              المبلغ المقطوع *
              <input
                required
                type="number"
                step="any"
                min="0"
                value={form.amount}
                onChange={(e) => setForm({ ...form, amount: e.target.value })}
              />
            </label>
          )}
          <label>
            الاتجاه
            <select value={form.direction} onChange={(e) => setForm({ ...form, direction: e.target.value })}>
              {DIRECTIONS.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            الطبيعة
            <select value={form.nature} onChange={(e) => setForm({ ...form, nature: e.target.value })}>
              {NATURES.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <AccountPicker
            label="حساب العمولة"
            required
            accounts={accounts.data ?? []}
            value={form.account}
            onChange={(value) => setForm({ ...form, account: value })}
            preferredKind={form.nature === "REVENUE" ? "revenue" : "liability"}
            note={
              form.nature === "REVENUE"
                ? "الإيراد يُقيَّد على حساب إيرادات."
                : "الالتزام يُقيَّد على حساب خصوم أو مصروفات."
            }
          />
          <label>
            ملاحظات
            <input value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
          </label>
          <label>
            <input
              type="checkbox"
              checked={Boolean(form.is_active)}
              onChange={(e) => setForm({ ...form, is_active: e.target.checked })}
            />
            نشط
          </label>
          <Button plain type="submit" className="btn btn-primary" disabled={!canEdit}>
            {editingId !== null ? "حفظ التعديل" : "إضافة النوع"}
          </Button>
          {editingId !== null && (
            <Button plain
              type="button"
              className="btn btn-outline-secondary"
              onClick={() => {
                setEditingId(null);
                setForm(BLANK);
              }}
            >
              إلغاء التعديل
            </Button>
          )}
        </form>
        <p className="muted small">
          لا ينشئ البرنامج حسابات بنفسه: إن لم يكن الحساب موجودًا في دليل الحسابات أضفه أولًا من شاشة دليل الحسابات،
          ثم اختره هنا.
        </p>
      </Card>
      <Card title="أنواع العمولات">
        {(types.data ?? []).length === 0 ? (
          <p>لا أنواع عمولات بعد — أضف أول نوع من النموذج بالأعلى.</p>
        ) : (
          <div className="table-wrap">
            {/* calc(100% - 2px): حدود الخلايا كانت بتزيد الجدول 2px عن الحاوية
                فيظهر تمرير أفقي وهمي */}
            <table className="table" style={{ tableLayout: "fixed", width: "calc(100% - 2px)" }}>
              <colgroup>
                {/* عمودان مرنان فقط (الاسم والحساب)؛ الباقي بعروض محسوبة
                    عشان مجموعها يقل عن عرض الحاوية فلا عمود يتصفّر. */}
                <col />
                <col style={{ width: "6rem" }} />
                <col style={{ width: "8rem" }} />
                <col style={{ width: "5.5rem" }} />
                <col style={{ width: "5.5rem" }} />
                <col />
                <col style={{ width: "5.5rem" }} />
                <col style={{ width: "10rem" }} />
              </colgroup>
              <thead>
                <tr>
                  <th className="nowrap">الاسم</th>
                  <th className="nowrap">طريقة الحساب</th>
                  <th className="num nowrap">القيمة</th>
                  <th className="nowrap">الاتجاه</th>
                  <th className="nowrap">الطبيعة</th>
                  <th className="nowrap">الحساب</th>
                  <th className="nowrap">الحالة</th>
                  <th className="nowrap">إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(types.data ?? []).map((row) => (
                  <tr key={row.id}>
                    <td style={clipStyle} title={`${row.name}${row.notes ? ` — ${row.notes}` : ""}`}>
                      <strong>{row.name}</strong>
                    </td>
                    <td className="nowrap">{row.calc_method_display ?? labelOf(CALC_METHODS, row.calc_method)}</td>
                    <td className="num nowrap">{valueLabel(row)}</td>
                    <td className="nowrap">{row.direction_display ?? labelOf(DIRECTIONS, row.direction)}</td>
                    <td>
                      <StatusBadge tone={row.nature === "REVENUE" ? "green" : "amber"}>
                        {row.nature_display ?? labelOf(NATURES, row.nature)}
                      </StatusBadge>
                    </td>
                    <td
                      style={clipStyle}
                      title={row.account_code ? `${row.account_code} — ${row.account_name}` : ""}
                    >
                      {row.account_code ? `${row.account_code} — ${row.account_name}` : "—"}
                    </td>
                    <td>
                      <StatusBadge tone={row.is_active ? "green" : "grey"}>{row.is_active ? "نشط" : "موقوف"}</StatusBadge>
                    </td>
                    <td className="row-actions">
                      <Button plain
                        type="button"
                        className="btn btn-sm btn-outline-primary"
                        disabled={!canEdit}
                        onClick={() => startEdit(row)}
                      >
                        تعديل
                      </Button>{" "}
                      <Button plain
                        type="button"
                        className="btn btn-sm btn-outline-secondary"
                        disabled={!canEdit}
                        onClick={() =>
                          void run(
                            () => apiPatch(`/logistics/commission-types/${row.id}/`, { is_active: !row.is_active }),
                            row.is_active ? "تم إيقاف النوع" : "تم تفعيل النوع",
                          )
                        }
                      >
                        {row.is_active ? "إيقاف" : "تفعيل"}
                      </Button>{" "}
                      <Button plain
                        type="button"
                        className="btn btn-sm btn-outline-danger"
                        disabled={!canEdit}
                        onClick={() => {
                          if (window.confirm(`حذف نوع العمولة «${row.name}»؟`))
                            void run(() => apiDelete(`/logistics/commission-types/${row.id}/`), "تم حذف النوع");
                        }}
                      >
                        حذف
                      </Button>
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
