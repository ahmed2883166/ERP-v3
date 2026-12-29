import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, companyIdOf, fmtMoney, type ProductSerial } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import { statusAr, today, useDocAction, useLookups } from "./commercial";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { RowActions } from "../components/RowActions";
import { DocStatusBadge } from "./procurement/status";
import { SearchSelect } from "../components/SearchSelect";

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

  // صف التفاصيل: الحقول الثانوية (الفرع، NRV/وحدة، القيمة قبل، القيد)
  // تفتح تحت الصف بدل ما الجدول يبقى ١٢ عمودًا ويخرج عن الشاشة عند ١٢٨٠.
  const [detailId, setDetailId] = useState<number | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/retail/nrv-assessments/new"));
  const navigate = useNavigate();
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useDefaultBranch();
  const [product, setProduct] = useState("");
  const [nrv, setNrv] = useState("");
  const [assessmentDate, setAssessmentDate] = useState(today());
  const [notes, setNotes] = useState("");
  // تقييم مخزن بعينه؛ فارغ = كل مخازن الفرع.
  const [warehouse, setWarehouse] = useState("");
  // تقييم سيريال بعينه (وحدات متتبَّعة/سيارات)؛ فارغ = تقييم على مستوى المنتج.
  const [serial, setSerial] = useState("");

  const assessments = useLoad<NrvAssessment[]>(
    () => apiGet<NrvAssessment[]>(`/retail/nrv-assessments/?company=${companyId}`),
    [companyId],
  );
  const reload = async () => {
    assessments.setData(
      await apiGet<NrvAssessment[]>(`/retail/nrv-assessments/?company=${companyId}`),
    );
  };
  const warehouses = useLoad<{ id: number; name: string }[]>(
    () =>
      branch
        ? apiGet<{ id: number; name: string }[]>(`/warehouses/warehouses/?company=${companyId}&branch=${branch}`)
        : Promise.resolve([] as { id: number; name: string }[]),
    [companyId, branch],
  );
  // السيريالات تُحمَّل للمنتج والفرع المختارين فقط — التقييم على سيريال
  // يحتاج وحدة موجودة بعينها.
  const serialsUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (product) q.set("product", product);
    if (branch) q.set("branch", branch);
    return `/retail/serials/?${q.toString()}`;
  };
  const serials = useLoad<ProductSerial[]>(
    () =>
      product && branch
        ? apiGet<ProductSerial[]>(serialsUrl())
        : Promise.resolve([] as ProductSerial[]),
    [companyId, product, branch],
  );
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
        branch: branch ? Number(branch) : null,
        product: product ? Number(product) : null,
        assessment_date: assessmentDate,
        nrv_per_unit: nrv,
        warehouse: warehouse ? Number(warehouse) : null,
        serial: serial ? Number(serial) : null,
        notes,
      });
      setNrv("");
      setNotes("");
      setSerial("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/retail/nrv-assessments");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ التقييم");
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/nrv-assessments">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات التقييم">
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
                <SearchSelect
                  bare
                  required
                  ariaLabel="المنتج"
                  value={product}
                  onChange={setProduct}
                  emptyLabel="— اختر المنتج —"
                  placeholder="اسم الصنف أو كوده"
                  options={(lookups.products.data ?? []).map((p) => ({
                    value: String(p.id),
                    label: p.name,
                    code: p.sku,
                  }))}
                />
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
                <span>المخزن</span>
                <select value={warehouse} onChange={(e) => setWarehouse(e.target.value)}>
                  <option value="">— كل مخازن الفرع —</option>
                  {(warehouses.data ?? []).map((w) => (
                    <option key={w.id} value={String(w.id)}>{w.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>السيريال</span>
                <select value={serial} onChange={(e) => setSerial(e.target.value)}>
                  <option value="">— بلا سيريال (تقييم المنتج كله) —</option>
                  {(serials.data ?? []).map((s) => (
                    <option key={s.id} value={String(s.id)}>{s.serial_number}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={assessmentDate} onChange={(v) => setAssessmentDate(v)} required />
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
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ التقييم"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/retail/nrv-assessments">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="تقييمات NRV">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/retail/nrv-assessments/new">+ تقييم جديد</CreateLink>
        </div>
        <ErrorBox message={actions.error} />
        {assessments.loading ? (
          <Loading />
        ) : assessments.error ? (
          <ErrorBox message={assessments.error} />
        ) : (assessments.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد تقييمات NRV بعد." />
        ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rowKey={(a) => a.id}
            rows={assessments.data ?? []}
            emptyMessage="لا توجد تقييمات NRV بعد."
            columns={[
              {
                // «التاريخ» نزل سطرًا ثانويًا تحت الرقم: عمودان كانا يخرجان
                // الجدول عن الحاوية عند 1024.
                key: "number",
                header: "الرقم",
                emphasis: "name",
                render: (a) => (
                  <>
                    {a.number ?? a.id}
                    {a.journal_number ? (
                      <div>
                        <Link
                          className="btn btn-link btn-sm p-0"
                          style={{ fontSize: "0.75rem", textDecoration: "none" }}
                          to={`/accounting/journals?search=${encodeURIComponent(a.journal_number)}`}
                          title="فتح القيد فى شاشة القيود"
                        >
                          قيد {a.journal_number}
                        </Link>
                      </div>
                    ) : null}
                  </>
                ),
                secondary: (a) => fmtDateDMY(a.assessment_date),
              },
              { key: "product", header: "المنتج", text: true, render: (a) => a.product_name ?? "—" },
              { key: "qty", header: "الكمية", align: "end", width: "5.5rem", render: (a) => a.quantity },

              {
                key: "adjustment",
                header: "التخفيض",
                align: "end",
                width: "8rem",
                emphasis: "total",
                render: (a) => fmtMoney(Number(a.adjustment_amount)),
              },

              {
                key: "actions",
                header: "إجراءات",
                width: "8rem",
                render: (a) => (
                                <RowActions
                                  primary={
                                    canPost && a.status === "DRAFT" ? (
                                      <Button variant="outline-primary" size="sm" type="button" disabled={actions.busy(a.id)} onClick={() => void actions.act(a.id, "post", a.number)}
                                      >
                                        ترحيل
                                      </Button>
                                    ) : canReverse && a.status === "POSTED" ? (
                                      <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(a.id)} onClick={() => void actions.act(a.id, "reverse", a.number)}
                                      >
                                        عكس
                                      </Button>
                                    ) : null
                                  }
                                >
                                  <Button variant="outline-secondary" size="sm" type="button" onClick={() => setDetailId(detailId === a.id ? null : a.id)}>
                                    {detailId === a.id ? "إخفاء التفاصيل" : "التفاصيل"}
                                  </Button>
                                </RowActions>
                ),
              },
            ]}
            renderDetailRow={(a) =>
              detailId === a.id ? (
                <div className="report-detail-row">
                  <span><span className="muted">الحالة: </span><DocStatusBadge status={a.status} label={statusAr(a.status)} /></span>
                  <span><span className="muted">القيمة بعد: </span>{fmtMoney(Number(a.book_value_after))}</span>
                  <span><span className="muted">الفرع: </span>{a.branch_name ?? "—"}</span>
                  <span><span className="muted">NRV/وحدة: </span>{fmtMoney(Number(a.nrv_per_unit))}</span>
                  <span><span className="muted">القيمة قبل: </span>{fmtMoney(Number(a.book_value_before))}</span>
                  <span>
                    <span className="muted">القيد: </span>
                    {a.journal_number ? (
                      <Link
                        className="btn btn-link btn-sm p-0"
                        style={{ fontSize: "0.75rem", textDecoration: "none" }}
                        to={`/accounting/journals?search=${encodeURIComponent(a.journal_number)}`}
                        title="فتح القيد فى شاشة القيود"
                      >
                        {a.journal_number}
                      </Link>
                    ) : (
                      "—"
                    )}
                  </span>
                </div>
              ) : null
            }
          />
        )}
      </Card>
        </>
      )}
    </>
  );
}

export default function InventoryNrvPage() {
  const isNew = Boolean(useMatch("/retail/nrv-assessments/new"));
  return (
    <div>
      <PageHeader
        title={isNew ? "تقييم NRV جديد" : "تقييم المخزون (NRV)"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "تخفيض المخزون لصافي القيمة البيعية بقيد محاسبي"}
      />
      <InventoryNrvPanel />
    </div>
  );
}
