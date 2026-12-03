import { useState, type FormEvent } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Partner } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";

function PartnerSection({
  title,
  endpoint,
  companyId,
}: {
  title: string;
  endpoint: string;
  companyId: number;
}) {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("partners:create");
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [email, setEmail] = useState("");
  const [openingBalance, setOpeningBalance] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const list = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`${endpoint}?company=${companyId}`),
    [companyId],
  );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<Partner>(endpoint, {
        company: companyId,
        name,
        phone: phone || null,
        email: email || null,
        opening_balance: openingBalance ? Number(openingBalance) : 0,
      });
      setName("");
      setPhone("");
      setEmail("");
      setOpeningBalance("");
      const fresh = await apiGet<Partner[]>(`${endpoint}?company=${companyId}`);
      list.setData(fresh);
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
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={saving}>
            {saving ? "جارٍ الحفظ…" : "إضافة"}
          </button>
        </div>
      </form>
      )}
      <ErrorBox message={formError} />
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
                <th>البريد الإلكتروني</th>
                <th>الرصيد الافتتاحي</th>
              </tr>
            </thead>
            <tbody>
              {(list.data ?? []).map((p) => (
                <tr key={p.id}>
                  <td>{p.id}</td>
                  <td>{p.name}</td>
                  <td>{p.phone ?? "—"}</td>
                  <td>{p.email ?? "—"}</td>
                  <td>{fmtMoney(p.opening_balance ?? 0)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

export default function PartnersPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  return (
    <div>
      <PageHeader title="العملاء والموردون" subtitle="إدارة بيانات الشركاء التجاريين" />
      <PartnerSection title="العملاء" endpoint="/partners/customers/" companyId={companyId ?? 0} />
      <PartnerSection title="الموردون" endpoint="/partners/suppliers/" companyId={companyId ?? 0} />
    </div>
  );
}
