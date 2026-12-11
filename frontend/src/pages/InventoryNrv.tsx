import { useState, type FormEvent } from "react";
import { apiGet, apiPost, companyIdOf, fmtMoney } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { statusAr, today, useDocAction, useLookups } from "./commercial";

// تقييم مخزون بصافي القيمة البيعية (NRV): الترحيل يخفّض طبقات
// التكلفة/المتوسط إلى NRV ويرحّل قيدًا مدين 5200 / دائن 1200،
// والعكس يعيد القيم بالضبط (ويُرفض إن صُرف جزء بعد التخفيض).
export interface NrvAssessment {
  id: number;
  branch: number;
  branch_name?: string;
  warehouse?: number | null;
  warehouse_name?: string | null;
  product: number;
  product_name?: string;
  number?: string;
  assessment_date: string;
  nrv_per_unit: string;
  quantity: string;
  book_value_before: string;
  book_value_after: string;
  adjustment_amount: string;
  status: string;
  journal_number?: string | null;
  notes?: string;
}

export function InventoryNrvPanel() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canPost = hasPerm("retail:post");
  const canReverse = hasPerm("retail:reverse");
  const companyId = companyIdOf(user);
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useState("");
  const [product, setProduct] = useState("");
  const [nrv, setNrv] = useState("");
  const [assessmentDate, setAssessmentDate] = useState(today());
  const [notes, setNotes] = useState("");

  const assessments = useLoad<NrvAssessment[]>(
    () => apiGet<NrvAssessment[]>(`/retail/nrv-assessments/?company=${companyId}`),
    [companyId],
  );
  const reload = async () => {
    assessments.setData(
      await apiGet<NrvAssessment[]>(`/retail/nrv-assessments/?company=${companyId}`),
    );
  };
  const actions = useDocAction("/retail/nrv-assessments", reload);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!branch || !product) return setFormError("اختر الفرع والمنتج.");
    if (nrv === "" || Number(nrv) < 0)
      return setFormError("أدخل صافي القيمة البيعية للوحدة (لا تقل عن صفر).");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<NrvAssessment>("/retail/nrv-assessments/", {
        company: companyId,
        branch: Number(branch),
        product: Number(product),
        assessment_date: assessmentDate,
        nrv_per_unit: nrv,
        notes,
      });
      setNrv("");
      setNotes("");
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ التقييم");
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      {canCreate && (
        <Card title="تقييم NRV جديد (تخفيض لصافي القيمة البيعية)">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>الفرع *</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>{b.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>المنتج *</span>
                <select value={product} onChange={(e) => setProduct(e.target.value)} required>
                  <option value="">— اختر المنتج —</option>
                  {(lookups.products.data ?? []).map((p) => (
                    <option key={p.id} value={String(p.id)}>{p.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>صافي القيمة البيعية للوحدة *</span>
                <input
                  type="number"
                  min="0"
                  step="0.0001"
                  value={nrv}
                  onChange={(e) => setNrv(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <input
                  type="date"
                  value={assessmentDate}
                  onChange={(e) => setAssessmentDate(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            <p className="muted small">
              الترحيل يخفّض تكلفة مخزون المنتج في كل مخازن الفرع إلى القيمة
              البيعية ويرحّل الفرق خسارة (مدين 5200 / دائن 1200)؛ وتُحسب
              تكلفة البيع بعدها بالقيمة المخفَّضة. يُرفض بلا مخزون أو إن لم
              تقل القيمة البيعية عن التكلفة.
            </p>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ التقييم"}
              </button>
            </div>
          </form>
        </Card>
      )}

      <Card title="تقييمات NRV">
        <ErrorBox message={actions.error} />
        {assessments.loading ? (
          <Loading />
        ) : assessments.error ? (
          <ErrorBox message={assessments.error} />
        ) : (assessments.data ?? []).length === 0 ? (
          <p className="muted">لا توجد تقييمات NRV بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th><th>التاريخ</th><th>المنتج</th><th>الفرع</th>
                  <th>NRV/وحدة</th><th>الكمية</th><th>القيمة قبل</th>
                  <th>القيمة بعد</th><th>التخفيض</th><th>الحالة</th><th>القيد</th>
                  {(canPost || canReverse) && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {(assessments.data ?? []).map((a) => (
                  <tr key={a.id}>
                    <td>{a.number ?? a.id}</td>
                    <td>{a.assessment_date}</td>
                    <td>{a.product_name ?? "—"}</td>
                    <td>{a.branch_name ?? "—"}</td>
                    <td>{fmtMoney(Number(a.nrv_per_unit))}</td>
                    <td>{a.quantity}</td>
                    <td>{fmtMoney(Number(a.book_value_before))}</td>
                    <td>{fmtMoney(Number(a.book_value_after))}</td>
                    <td>{fmtMoney(Number(a.adjustment_amount))}</td>
                    <td>{statusAr(a.status)}</td>
                    <td>{a.journal_number ?? "—"}</td>
                    {(canPost || canReverse) && (
                      <td className="row-actions">
                        {canPost && a.status === "DRAFT" && (
                          <button
                            className="btn btn-sm btn-outline-secondary"
                            disabled={actions.busy(a.id)}
                            onClick={() => {
                              if (
                                !window.confirm(
                                  `ترحيل تقييم NRV ${a.number ?? a.id} يخفّض قيمة مخزون ${a.product_name ?? "الصنف"}` +
                                    ` في ${a.branch_name ?? "الفرع"} بمبلغ ${fmtMoney(Number(a.adjustment_amount))}` +
                                    " ويرحّل قيدًا مدين 5200 / دائن 1200. متابعة؟",
                                )
                              )
                                return;
                              void actions.act(a.id, "post");
                            }}
                          >
                            ترحيل
                          </button>
                        )}
                        {canReverse && a.status === "POSTED" && (
                          <button
                            className="btn btn-sm btn-outline-secondary"
                            disabled={actions.busy(a.id)}
                            onClick={() => {
                              if (
                                !window.confirm(
                                  `عكس تقييم NRV ${a.number ?? a.id} يعيد قيمة المخزون كما كانت بقيد عكسي` +
                                    (a.journal_number ? ` (القيد ${a.journal_number})` : "") +
                                    "، ويُرفض إن صُرف جزء من الكمية بعد التخفيض. متابعة؟",
                                )
                              )
                                return;
                              void actions.act(a.id, "reverse");
                            }}
                          >
                            عكس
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
    </>
  );
}

export default function InventoryNrvPage() {
  return (
    <div>
      <PageHeader
        title="تقييم المخزون (NRV)"
        subtitle="تخفيض المخزون لصافي القيمة البيعية بقيد محاسبي"
      />
      <InventoryNrvPanel />
    </div>
  );
}
