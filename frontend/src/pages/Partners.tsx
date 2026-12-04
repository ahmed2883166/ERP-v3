import { useState, type FormEvent } from "react";
import { apiDelete, apiGet, apiPost, apiPut, companyIdOf, fmtMoney, type Partner, type PaymentTerm } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";

const CREDIT_BADGE: Record<string, { label: string; tone: "green" | "amber" | "red" }> = {
  ok: { label: "ضمن الحد", tone: "green" },
  near: { label: "قريب من الحد", tone: "amber" },
  over: { label: "تجاوز الحد", tone: "red" },
};

function PartnerSection({
  title,
  endpoint,
  companyId,
  isCustomer,
  terms,
}: {
  title: string;
  endpoint: string;
  companyId: number;
  isCustomer: boolean;
  terms: PaymentTerm[];
}) {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("partners:create");
  const canEdit = hasPerm("partners:edit");
  const canDelete = hasPerm("partners:edit");
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [email, setEmail] = useState("");
  const [openingBalance, setOpeningBalance] = useState("");
  const [creditLimit, setCreditLimit] = useState("");
  const [discountPercent, setDiscountPercent] = useState("");
  const [discountFixed, setDiscountFixed] = useState("");
  const [paymentTerm, setPaymentTerm] = useState("");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId) });
    if (debouncedSearch) q.set("search", debouncedSearch);
    return `${endpoint}?${q.toString()}`;
  };
  const list = useLoad<Partner[]>(
    () => apiGet<Partner[]>(listUrl()),
    [companyId, debouncedSearch],
  );

  const termName = (id?: number | null) =>
    terms.find((t) => t.id === id)?.name ?? "—";

  const resetForm = () => {
    setName("");
    setPhone("");
    setEmail("");
    setOpeningBalance("");
    setCreditLimit("");
    setDiscountPercent("");
    setDiscountFixed("");
    setPaymentTerm("");
    setEditingId(null);
  };

  const startEdit = (p: Partner) => {
    setEditingId(p.id);
    setName(p.name);
    setPhone(p.phone ?? "");
    setEmail(p.email ?? "");
    setOpeningBalance(p.opening_balance != null ? String(p.opening_balance) : "");
    setCreditLimit(p.credit_limit != null ? String(p.credit_limit) : "");
    setDiscountPercent(p.discount_percent != null ? String(p.discount_percent) : "");
    setDiscountFixed(p.discount_fixed != null ? String(p.discount_fixed) : "");
    setPaymentTerm(p.payment_term ? String(p.payment_term) : "");
    setFormError(null);
  };

  const removePartner = async (p: Partner) => {
    if (!window.confirm(`حذف «${p.name}»؟ لا يمكن حذف شريك له مستندات.`)) return;
    setDeletingId(p.id);
    setFormError(null);
    try {
      await apiDelete(`${endpoint}${p.id}/?company=${companyId}`);
      list.setData(await apiGet<Partner[]>(listUrl()));
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الحذف");
    } finally {
      setDeletingId(null);
    }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSaving(true);
    try {
      const payload: Record<string, unknown> = {
        company: companyId,
        name,
        phone: phone || null,
        email: email || null,
        opening_balance: openingBalance ? Number(openingBalance) : 0,
        payment_term: paymentTerm ? Number(paymentTerm) : null,
      };
      if (isCustomer) {
        payload.credit_limit = creditLimit ? Number(creditLimit) : 0;
        payload.discount_percent = discountPercent ? Number(discountPercent) : 0;
        payload.discount_fixed = discountFixed ? Number(discountFixed) : 0;
      }
      if (editingId) {
        await apiPut<Partner>(`${endpoint}${editingId}/?company=${companyId}`, payload);
      } else {
        await apiPost<Partner>(endpoint, payload);
      }
      resetForm();
      list.setData(await apiGet<Partner[]>(listUrl()));
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title={title}>
      {canCreate && (
        <form className="form-grid" onSubmit={submit}>
        <label className="field">
          <span>الاسم *</span>
          <input value={name} onChange={(e) => setName(e.target.value)} required />
        </label>
        <label className="field">
          <span>الهاتف</span>
          <input value={phone} onChange={(e) => setPhone(e.target.value)} />
        </label>
        <label className="field">
          <span>البريد الإلكتروني</span>
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label className="field">
          <span>الرصيد الافتتاحي</span>
          <input type="number" step="0.01" value={openingBalance} onChange={(e) => setOpeningBalance(e.target.value)} />
        </label>
        <label className="field">
          <span>شرط السداد</span>
          <select value={paymentTerm} onChange={(e) => setPaymentTerm(e.target.value)}>
            <option value="">— الافتراضي (نقدي) —</option>
            {terms.map((t) => (
              <option key={t.id} value={String(t.id)}>
                {t.name} ({t.days} يوم){t.is_default ? " — افتراضي" : ""}
              </option>
            ))}
          </select>
        </label>
        {isCustomer && (
          <>
            <label className="field">
              <span>حد الائتمان (0 = بلا حد)</span>
              <input type="number" step="0.01" min="0" value={creditLimit} onChange={(e) => setCreditLimit(e.target.value)} />
            </label>
            <label className="field">
              <span>خصم العميل % (يُطبَّق تلقائيًا)</span>
              <input type="number" step="0.01" min="0" max="100" value={discountPercent} onChange={(e) => setDiscountPercent(e.target.value)} />
            </label>
            <label className="field">
              <span>خصم ثابت (إن لم توجد نسبة)</span>
              <input type="number" step="0.01" min="0" value={discountFixed} onChange={(e) => setDiscountFixed(e.target.value)} />
            </label>
          </>
        )}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={saving}>
            {saving ? "جارٍ الحفظ…" : editingId ? "حفظ التعديل" : "إضافة"}
          </button>
          {editingId && (
            <button className="btn btn-outline-secondary" type="button" onClick={resetForm}>
              إلغاء التعديل
            </button>
          )}
        </div>
      </form>
      )}
      <ErrorBox message={formError} />
      <ListFilters
        search={search}
        onSearchChange={setSearch}
        searchPlaceholder="ابحث بالاسم أو الهاتف أو البريد…"
        count={(list.data ?? []).length}
        onClear={() => setSearch("")}
      />
      {list.loading ? (
        <Loading />
      ) : list.error ? (
        <ErrorBox message={list.error} />
      ) : (list.data ?? []).length === 0 ? (
        <p className="muted">لا توجد بيانات بعد.</p>
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>#</th>
                <th>الاسم</th>
                <th>الهاتف</th>
                <th>الرصيد الافتتاحي</th>
                <th>شرط السداد</th>
                {isCustomer && (
                  <>
                    <th>حد الائتمان</th>
                    <th>المستحق</th>
                    <th>حالة الحد</th>
                    <th>الخصم</th>
                  </>
                )}
                {(canEdit || canDelete) && <th>إجراءات</th>}
              </tr>
            </thead>
            <tbody>
              {(list.data ?? []).map((p) => (
                <tr key={p.id}>
                  <td>{p.id}</td>
                  <td>{p.name}</td>
                  <td>{p.phone ?? "—"}</td>
                  <td>{fmtMoney(p.opening_balance ?? 0)}</td>
                  <td>{termName(p.payment_term)}</td>
                  {isCustomer && (
                    <>
                      <td>{p.credit_limit != null && Number(p.credit_limit) > 0 ? fmtMoney(p.credit_limit) : "بلا حد"}</td>
                      <td>{fmtMoney(p.outstanding ?? 0)}</td>
                      <td>
                        <StatusBadge tone={CREDIT_BADGE[p.credit_status ?? "ok"].tone}>
                          {CREDIT_BADGE[p.credit_status ?? "ok"].label}
                        </StatusBadge>
                      </td>
                      <td>
                        {Number(p.discount_percent ?? 0) > 0
                          ? `${p.discount_percent}%`
                          : Number(p.discount_fixed ?? 0) > 0
                            ? fmtMoney(p.discount_fixed ?? 0)
                            : "—"}
                      </td>
                    </>
                  )}
                  {(canEdit || canDelete) && (
                    <td className="row-actions">
                      {canEdit && (
                        <button className="btn btn-sm btn-outline-secondary" onClick={() => startEdit(p)}>
                          تعديل
                        </button>
                      )}
                      {canDelete && (
                        <button
                          className="btn btn-sm btn-outline-danger"
                          disabled={deletingId === p.id}
                          onClick={() => void removePartner(p)}
                        >
                          {deletingId === p.id ? "جارٍ…" : "حذف"}
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function PaymentTermsCard({ companyId, terms, reload }: {
  companyId: number;
  terms: PaymentTerm[];
  reload: () => Promise<void>;
}) {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("partners:create");
  const [name, setName] = useState("");
  const [days, setDays] = useState("30");
  const [isDefault, setIsDefault] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      await apiPost<PaymentTerm>("/partners/payment-terms/", {
        company: companyId,
        name,
        days: Number(days),
        is_default: isDefault,
      });
      setName("");
      setDays("30");
      setIsDefault(false);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title="شروط السداد">
      <p className="muted">
        شروط السداد تُحفظ على العميل/المورد، والفاتورة الجديدة تأخذ شرطه
        وتحسب تاريخ استحقاقها منه (المتأخر = تجاوز تاريخ الاستحقاق).
      </p>
      {canCreate && (
        <form className="form-grid" onSubmit={submit}>
          <label className="field">
            <span>الاسم *</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="مثال: آجل 45 يومًا" required />
          </label>
          <label className="field">
            <span>الأيام *</span>
            <input type="number" min="0" value={days} onChange={(e) => setDays(e.target.value)} required />
          </label>
          <label className="field">
            <span>افتراضي للشركة</span>
            <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
          </label>
          <div className="form-actions">
            <button className="btn btn-primary" type="submit" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : "إضافة شرط"}
            </button>
          </div>
        </form>
      )}
      <ErrorBox message={error} />
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>الاسم</th>
              <th>الأيام</th>
              <th>افتراضي</th>
            </tr>
          </thead>
          <tbody>
            {terms.map((t) => (
              <tr key={t.id}>
                <td>{t.name}</td>
                <td>{t.days}</td>
                <td>{t.is_default ? "نعم" : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

export default function PartnersPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [reloadKey, setReloadKey] = useState(0);
  const terms = useLoad<PaymentTerm[]>(
    () => apiGet<PaymentTerm[]>(`/partners/payment-terms/?company=${companyId}`),
    [companyId, reloadKey],
  );
  const reloadTerms = async () => {
    terms.setData(await apiGet<PaymentTerm[]>(`/partners/payment-terms/?company=${companyId}`));
    setReloadKey((k) => k + 1);
  };
  return (
    <div>
      <PageHeader title="العملاء والموردون" subtitle="إدارة بيانات الشركاء التجاريين — خصم العميل، شروط السداد، حد الائتمان" />
      <PaymentTermsCard companyId={companyId ?? 0} terms={terms.data ?? []} reload={reloadTerms} />
      <PartnerSection title="العملاء" endpoint="/partners/customers/" companyId={companyId ?? 0} isCustomer terms={terms.data ?? []} />
      <PartnerSection title="الموردون" endpoint="/partners/suppliers/" companyId={companyId ?? 0} isCustomer={false} terms={terms.data ?? []} />
    </div>
  );
}
