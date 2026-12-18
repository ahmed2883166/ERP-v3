// أكواد ضريبية: معدل + سريان + فئة + قابلية استرداد. سطور الفواتير
// تشير للكود بدل نسبة حرة؛ تغيير سعر ضريبة = تعديل الكود (بسريان)،
// والنسبة المخزنة على كل سطر تظل مصدر الحقيقة للتقارير والإقرار.
// الأكواد المصرية القياسية تُبذَر عند أول فتح للصفحة (14% عامة، صفر
// تصدير، صفر معفاة، 5% جدول).
import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  companyIdOf,
} from "./api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { canCreateAt } from "../../createPerm";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink, StatusBadge } from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { RowActions } from "../../components/RowActions";
import { fmtDateDMY } from "../../dates";

interface TaxCode {
  id: number;
  code: string;
  name: string;
  rate: string;
  category: string;
  is_recoverable: boolean;
  valid_from: string | null;
  valid_to: string | null;
  is_active: boolean;
}

const CATEGORY_LABELS: Record<string, string> = {
  GENERAL: "قيمة مضافة عامة",
  ZERO_RATED: "خاضعة بسعر صفر (تصدير)",
  EXEMPT: "معفاة",
  SCHEDULE: "ضريبة جدول",
  OTHER: "أخرى",
};

const CREATE_PATH = "/tax/tax-codes/new";

export function TaxCodesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // أكواد الضرائب إعداد للشركة كلها: tax:manage وحدها لا تكفي للكتابة
  // (الخادم يرفضها بلا نطاق كل الفروع) — نُطفئ الأزرار ونشرح السبب.
  const canEditCompany = hasPerm("core:branch_all");
  const canManage = canCreateAt(CREATE_PATH, hasPerm);
  const canManageBlocked = hasPerm("tax:manage") && !canEditCompany;
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch(CREATE_PATH));
  const navigate = useNavigate();

  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [rate, setRate] = useState("");
  const [category, setCategory] = useState("GENERAL");
  const [isRecoverable, setIsRecoverable] = useState(true);
  const [validFrom, setValidFrom] = useState("");
  const [validTo, setValidTo] = useState("");
  const [effectiveOn, setEffectiveOn] = useState("");
  const [appliedEffective, setAppliedEffective] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [search, setSearch] = useState("");

  const listUrl =
    `/tax/tax-codes/?company=${companyId}` +
    (appliedEffective ? `&effective_on=${appliedEffective}` : "");
  const codes = useLoad<TaxCode[]>(
    async () => apiGet<TaxCode[]>(listUrl),
    [companyId, appliedEffective, refreshKey],
  );
  // بحث محلي على الكود أو الاسم — الأكواد قليلة فالسؤال للخادم بلا داعي.
  const needle = search.trim().toLowerCase();
  const rows = (codes.data ?? []).filter(
    (r) =>
      !needle ||
      r.code.toLowerCase().includes(needle) ||
      r.name.toLowerCase().includes(needle),
  );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canManage || !companyId || !code.trim() || !name.trim() || !rate) return;
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<TaxCode>("/tax/tax-codes/", {
        company: companyId,
        code: code.trim(),
        name: name.trim(),
        rate,
        category,
        is_recoverable: isRecoverable,
        valid_from: validFrom || null,
        valid_to: validTo || null,
      });
      setCode("");
      setName("");
      setRate("");
      setCategory("GENERAL");
      setIsRecoverable(true);
      setValidFrom("");
      setValidTo("");
      setRefreshKey((k) => k + 1);
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/tax/tax-codes");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الكود");
    } finally {
      setSaving(false);
    }
  };

  const toggleActive = async (row: TaxCode) => {
    setFormError(null);
    try {
      await apiPatch<TaxCode>(`/tax/tax-codes/${row.id}/`, {
        is_active: !row.is_active,
      });
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تحديث الكود");
    }
  };

  const remove = async (id: number) => {
    if (!window.confirm("حذف كود الضريبة؟ لا يمكن التراجع، والكودات المستخدمة في فواتير قديمة تبقى في سجلها.")) return;
    setFormError(null);
    try {
      await apiDelete(`/tax/tax-codes/${id}/`);
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف الكود");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "كود ضريبي جديد" : "أكواد ضريبية"}
        subtitle={isNew ? "كود = معدل + سريان + فئة + قابلية استرداد — احفظ وارجع للقائمة" : "كود = معدل + سريان + فئة + قابلية استرداد. بند الفاتورة يختار الكود فيملأ نسبته المخزنة؛ تغيير سعر ضريبة = تعديل الكود لا تدوير على السطور"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/tax/tax-codes">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && (
      <Card title="بيانات الكود">
        {canManageBlocked && (
          <p className="muted">
            تعديل الأكواد الضريبية يخص الشركة كلها — يحتاج صلاحية كل الفروع (branch:all) أو حساب مدير الشركة. العرض متاح لك.
          </p>
        )}
        <form onSubmit={submit}>
          <div className="form-grid">
            <label className="field">
              <span>الكود</span>
              <input
                type="text"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                placeholder="مثال: VAT-14"
                disabled={!canManage}
              />
            </label>
            <label className="field">
              <span>الاسم</span>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="مثال: قيمة مضافة عامة 14%"
                disabled={!canManage}
              />
            </label>
            <label className="field">
              <span>النسبة %</span>
              <input
                type="number"
                step="0.01"
                min="0"
                max="100"
                value={rate}
                onChange={(e) => setRate(e.target.value)}
                placeholder="مثال: 14"
                disabled={!canManage}
              />
            </label>
            <label className="field">
              <span>الفئة</span>
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                disabled={!canManage}
              >
                {Object.entries(CATEGORY_LABELS).map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>ضريبة مدخلات قابلة للاسترداد</span>
              <select
                value={isRecoverable ? "yes" : "no"}
                onChange={(e) => setIsRecoverable(e.target.value === "yes")}
                disabled={!canManage}
              >
                <option value="yes">نعم</option>
                <option value="no">لا</option>
              </select>
            </label>
            <label className="field">
              <span>سارٍ من</span>
              <DateInput value={validFrom} onChange={setValidFrom} disabled={!canManage} />
            </label>
            <label className="field">
              <span>سارٍ حتى</span>
              <DateInput value={validTo} onChange={setValidTo} disabled={!canManage} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={!canManage || saving}>
                {saving ? "جارٍ الحفظ…" : "إضافة كود"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/tax/tax-codes">رجوع للقائمة</Link>
            </div>
          </div>
          {formError && <ErrorBox message={formError} />}
        </form>
      </Card>
      )}
      {!isNew && (
        <>
      <Card title="الأكواد">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/tax/tax-codes/new">+ كود ضريبي جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بالكود أو الاسم…"
          count={rows.length}
          onClear={() => setSearch("")}
        />
        <div className="form-grid">
          <label className="field">
            <span>سارية في تاريخ</span>
            <DateInput value={effectiveOn} onChange={setEffectiveOn} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setAppliedEffective(effectiveOn)}
            >
              عرض
            </Button>
            <Button
              plain
              className="btn btn-ghost"
              type="button"
              onClick={() => {
                setEffectiveOn("");
                setAppliedEffective("");
              }}
            >
              كل الأكواد
            </Button>
          </div>
        </div>
        {codes.loading ? (
          <Loading />
        ) : codes.error ? (
          <ErrorBox message={codes.error} />
        ) : rows.length === 0 ? (
          <EmptyState
            title={
              (codes.data ?? []).length === 0
                ? "لا توجد أكواد بعد — الأكواد المصرية القياسية (14% / صفر تصدير / صفر معفاة / 5% جدول) تُبذَر تلقائيًا عند أول فتح للصفحة."
                : "لا توجد أكواد مطابقة للبحث."
            }
          />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الكود</th>
                  <th>الاسم</th>
                  <th>النسبة</th>
                  <th>الفئة</th>
                  <th>استرداد مدخلات</th>
                  <th>السريان</th>
                  <th>نشط</th>
                  {canManage && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    <td>{r.code}</td>
                    <td>{r.name}</td>
                    <td className="num">{r.rate}%</td>
                    <td>{CATEGORY_LABELS[r.category] ?? r.category}</td>
                    <td>{r.is_recoverable ? "نعم" : "لا"}</td>
                    <td className="nowrap">
                      {r.valid_from ? fmtDateDMY(r.valid_from) : "—"} إلى{" "}
                      {r.valid_to ? fmtDateDMY(r.valid_to) : "—"}
                    </td>
                    <td>
                      <StatusBadge tone={r.is_active ? "green" : "grey"}>
                        {r.is_active ? "نشط" : "موقوف"}
                      </StatusBadge>
                    </td>
                    {canManage && (
                      <td>
                        <RowActions
                          primary={
                            <Button plain className="btn btn-ghost" type="button" onClick={() => toggleActive(r)}>
                              {r.is_active ? "إيقاف" : "تفعيل"}
                            </Button>
                          }
                        >
                          <Button plain className="btn btn-ghost" type="button" onClick={() => remove(r.id)}>
                            حذف
                          </Button>
                        </RowActions>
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
      )}
    </div>
  );
}
