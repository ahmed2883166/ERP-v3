// جهات اتصال الشريك (هـ١٥): تاب داخل كارت الطرف.
//
// الشريك له جهة اتصال رئيسية واحدة (تُستخدم في الطباعة والمراسلة) وأي عدد
// من الجهات الأخرى. القيد «رئيسية واحدة» مفروض في الخادم؛ الشاشة تعرضه
// وتسمح بالتعيين، ولا تعيد اختراع القاعدة.
import { useState, type FormEvent } from "react";
import { apiDelete, apiGet, apiPatch, apiPost } from "../api";
import { Button } from "../components/Button";
import { useLoad } from "../components/ui";

export interface PartnerContact {
  id: number;
  customer: number | null;
  supplier: number | null;
  name: string;
  job_title?: string;
  phone?: string;
  mobile?: string;
  email?: string;
  is_primary: boolean;
  is_active?: boolean;
}

type Draft = {
  name: string;
  job_title: string;
  phone: string;
  mobile: string;
  email: string;
  is_primary: boolean;
};

const EMPTY: Draft = { name: "", job_title: "", phone: "", mobile: "", email: "", is_primary: false };

export function PartnerContacts({
  partnerId,
  isCustomer,
  companyId,
  canEdit,
}: {
  partnerId: number;
  isCustomer: boolean;
  companyId: number;
  canEdit: boolean;
}) {
  const side = isCustomer ? "customer" : "supplier";
  const url = `/partners/contacts/?company=${companyId}&${side}=${partnerId}`;
  const list = useLoad<PartnerContact[]>(() => apiGet<PartnerContact[]>(url), [url]);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [editing, setEditing] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reload = async () => {
    list.setData(await apiGet<PartnerContact[]>(url));
  };

  const reset = () => {
    setDraft(EMPTY);
    setEditing(null);
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const payload = {
        company: companyId,
        [side]: partnerId,
        name: draft.name,
        job_title: draft.job_title,
        phone: draft.phone,
        mobile: draft.mobile,
        email: draft.email,
        is_primary: draft.is_primary,
      };
      if (editing != null) {
        await apiPatch<PartnerContact>(`/partners/contacts/${editing}/`, payload);
      } else {
        await apiPost<PartnerContact>("/partners/contacts/", payload);
      }
      reset();
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setBusy(false);
    }
  };

  const startEdit = (contact: PartnerContact) => {
    setEditing(contact.id);
    setDraft({
      name: contact.name,
      job_title: contact.job_title ?? "",
      phone: contact.phone ?? "",
      mobile: contact.mobile ?? "",
      email: contact.email ?? "",
      is_primary: contact.is_primary,
    });
  };

  const makePrimary = async (contact: PartnerContact) => {
    setError(null);
    setBusy(true);
    try {
      await apiPatch<PartnerContact>(`/partners/contacts/${contact.id}/`, { is_primary: true });
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر التعيين");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (contact: PartnerContact) => {
    if (!window.confirm(`حذف جهة الاتصال «${contact.name}»؟`)) return;
    setError(null);
    setBusy(true);
    try {
      await apiDelete(`/partners/contacts/${contact.id}/`);
      if (editing === contact.id) reset();
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الحذف");
    } finally {
      setBusy(false);
    }
  };

  const rows = list.data ?? [];

  return (
    <div>
      {error && <div className="alert alert-danger">{error}</div>}
      {list.loading && rows.length === 0 ? (
        <p className="muted">جارٍ التحميل…</p>
      ) : rows.length === 0 ? (
        <p className="muted">لا توجد جهات اتصال مسجّلة لهذا الطرف.</p>
      ) : (
        <div className="table-wrap">
          <table className="table table--compact">
            <thead>
              <tr>
                <th>الاسم</th>
                <th>الوظيفة</th>
                <th>التليفون</th>
                <th>البريد</th>
                <th>أساسية</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((contact) => (
                <tr key={contact.id}>
                  <td>{contact.name}</td>
                  <td>{contact.job_title || "—"}</td>
                  <td dir="ltr">{contact.phone || contact.mobile || "—"}</td>
                  <td dir="ltr">{contact.email || "—"}</td>
                  <td>
                    {contact.is_primary ? (
                      <span className="badge">أساسية</span>
                    ) : canEdit ? (
                      <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={() => void makePrimary(contact)}>
                        تعيين أساسية
                      </Button>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td>
                    {canEdit && (
                      <>
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(contact)}>
                          تعديل
                        </Button>
                        <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={() => void remove(contact)}>
                          حذف
                        </Button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {canEdit && (
        <form className="form-grid" onSubmit={submit} style={{ marginTop: "0.75rem" }}>
          <label className="field">
            <span>الاسم *</span>
            <input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} required />
          </label>
          <label className="field">
            <span>الوظيفة</span>
            <input value={draft.job_title} onChange={(e) => setDraft({ ...draft, job_title: e.target.value })} />
          </label>
          <label className="field">
            <span>التليفون</span>
            <input value={draft.phone} onChange={(e) => setDraft({ ...draft, phone: e.target.value })} dir="ltr" />
          </label>
          <label className="field">
            <span>موبايل</span>
            <input value={draft.mobile} onChange={(e) => setDraft({ ...draft, mobile: e.target.value })} dir="ltr" />
          </label>
          <label className="field">
            <span>البريد</span>
            <input type="email" value={draft.email} onChange={(e) => setDraft({ ...draft, email: e.target.value })} dir="ltr" />
          </label>
          <label className="field" style={{ flexDirection: "row", alignItems: "center", gap: "0.4rem" }}>
            <input
              type="checkbox"
              checked={draft.is_primary}
              onChange={(e) => setDraft({ ...draft, is_primary: e.target.checked })}
            />
            <span>جهة الاتصال الأساسية</span>
          </label>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            <Button type="submit" size="sm" disabled={busy}>
              {editing != null ? "حفظ التعديل" : "إضافة جهة اتصال"}
            </Button>
            {editing != null && (
              <Button variant="outline-secondary" size="sm" type="button" onClick={reset}>
                إلغاء
              </Button>
            )}
          </div>
        </form>
      )}
    </div>
  );
}
