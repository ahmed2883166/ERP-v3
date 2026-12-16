import { useState, type FormEvent } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  hrApi,
  type Company,
  type PayrollRuleSet,
  type TaxTable,
  type TaxTableVersion,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { fmtDateDMY, todayISO } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

function today(): string {
  return todayISO();
}

function cfgNum(cfg: Record<string, unknown>, section: string, key: string): string {
  const sec = cfg[section];
  if (typeof sec !== "object" || sec === null) return "";
  const v = (sec as Record<string, unknown>)[key];
  return v == null ? "" : String(v);
}

function cfgTop(cfg: Record<string, unknown>, key: string): string {
  const v = cfg[key];
  return v == null ? "" : String(v);
}

interface InsuranceFields {
  minBase: string;
  maxBase: string;
  employeeRate: string;
  employerRate: string;
}

const EMPTY_INS: InsuranceFields = { minBase: "", maxBase: "", employeeRate: "", employerRate: "" };

export default function RulesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyWide = hasPerm("core:branch_all");
  const canCreate = hasPerm("hr:create") && companyWide;
  const canEdit = hasPerm("hr:edit") && companyWide;
  const canCreateTaxVersion = user?.is_superuser === true;
  const companyId = companyIdOf(user);

  const [formError, setFormError] = useState<string | null>(null);
  // شاشتان: قائمة مجموعات القواعد ومسار إنشاء مجموعة.
  const isNew = Boolean(useMatch("/hr/rules/new"));
  const navigate = useNavigate();
  const [taxError, setTaxError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<PayrollRuleSet | null>(null);

  const [name, setName] = useState("");
  const [effectiveFrom, setEffectiveFrom] = useState(today());
  const [effectiveTo, setEffectiveTo] = useState("");
  const [retirementAge, setRetirementAge] = useState("60");
  const [divisor, setDivisor] = useState("");
  const [insurance, setInsurance] = useState<InsuranceFields>(EMPTY_INS);
  const [insuranceExpat, setInsuranceExpat] = useState<InsuranceFields>(EMPTY_INS);

  const [taxTable, setTaxTable] = useState("");
  const [taxFrom, setTaxFrom] = useState(today());
  const [taxTo, setTaxTo] = useState("");
  const [exemption, setExemption] = useState("0");
  const [bracketGroups, setBracketGroups] = useState("[]");

  const company = useLoad<Company[]>(
    () => apiGet<Company[]>("/core/companies/"),
    [],
  );
  const ruleSets = useLoad<PayrollRuleSet[]>(
    () => hrApi.ruleSets.list(companyId ?? 0),
    [companyId],
  );
  const taxTables = useLoad<TaxTable[]>(() => hrApi.taxTables.list());
  const taxVersions = useLoad<TaxTableVersion[]>(() => hrApi.taxTableVersions.list());

  const companyCountry = company.data?.find((c) => c.id === companyId)?.country ?? "EG";

  const refreshRules = async () => {
    ruleSets.setData(await hrApi.ruleSets.list(companyId ?? 0));
  };

  const setIns = (key: keyof InsuranceFields, value: string) =>
    setInsurance((prev) => ({ ...prev, [key]: value }));
  const setInsEx = (key: keyof InsuranceFields, value: string) =>
    setInsuranceExpat((prev) => ({ ...prev, [key]: value }));

  const buildConfiguration = (): Record<string, unknown> => {
    // الضريبة لا تعيش هنا أبدًا — مصدرها جداول ضريبية مؤرخة الإصدار.
    const cfg: Record<string, unknown> = {};
    if (divisor) cfg.monthly_daily_divisor = Number(divisor);
    const ins: Record<string, unknown> = {};
    if (insurance.minBase !== "") ins.min_base = Number(insurance.minBase);
    if (insurance.maxBase !== "") ins.max_base = Number(insurance.maxBase);
    if (insurance.employeeRate !== "") ins.employee_rate = Number(insurance.employeeRate);
    if (insurance.employerRate !== "") ins.employer_rate = Number(insurance.employerRate);
    if (Object.keys(ins).length) cfg.insurance = ins;
    const ex: Record<string, unknown> = {};
    if (insuranceExpat.minBase !== "") ex.min_base = Number(insuranceExpat.minBase);
    if (insuranceExpat.maxBase !== "") ex.max_base = Number(insuranceExpat.maxBase);
    if (insuranceExpat.employeeRate !== "") ex.employee_rate = Number(insuranceExpat.employeeRate);
    if (insuranceExpat.employerRate !== "") ex.employer_rate = Number(insuranceExpat.employerRate);
    // تأمينات الوافدين (GOSI) بند سعودي: لا يُرسل لشركة غير سعودية.
    if (companyCountry === "SA" && Object.keys(ex).length) cfg.insurance_expat = ex;
    return cfg;
  };

  const startEdit = (rs: PayrollRuleSet) => {
    setEditing(rs);
    const cfg = rs.configuration ?? {};
    setName(rs.name);
    setEffectiveFrom(rs.effective_from);
    setEffectiveTo(rs.effective_to ?? "");
    setRetirementAge(String(rs.retirement_age));
    setDivisor(cfgTop(cfg, "monthly_daily_divisor"));
    setInsurance({
      minBase: cfgNum(cfg, "insurance", "min_base"),
      maxBase: cfgNum(cfg, "insurance", "max_base"),
      employeeRate: cfgNum(cfg, "insurance", "employee_rate"),
      employerRate: cfgNum(cfg, "insurance", "employer_rate"),
    });
    setInsuranceExpat({
      minBase: cfgNum(cfg, "insurance_expat", "min_base"),
      maxBase: cfgNum(cfg, "insurance_expat", "max_base"),
      employeeRate: cfgNum(cfg, "insurance_expat", "employee_rate"),
      employerRate: cfgNum(cfg, "insurance_expat", "employer_rate"),
    });
    setFormError(null);
    // النموذج في مسار /new: بلا هذا الانتقال لم يكن الزر يفتح شيئًا.
    navigate("/hr/rules/new");
  };

  const startCreate = () => {
    setEditing(null);
    setName("");
    setEffectiveFrom(today());
    setEffectiveTo("");
    setRetirementAge("60");
    setDivisor("");
    setInsurance(EMPTY_INS);
    setInsuranceExpat(EMPTY_INS);
    setFormError(null);
  };

  const submitRuleSet = async (e: FormEvent) => {
    e.preventDefault();
    if (editing ? !canEdit : !canCreate) return;
    setFormError(null);
    setSaving(true);
    try {
      const body = {
        // البلد يتبع الشركة دائمًا (السيرفر يرفض مجموعة قواعد ببلد آخر).
        country: companyCountry,
        name,
        effective_from: effectiveFrom,
        effective_to: effectiveTo || null,
        configuration: buildConfiguration(),
        retirement_age: Number(retirementAge),
        is_active: true,
      };
      if (editing) await hrApi.ruleSets.update(editing.id, body);
      else await hrApi.ruleSets.create(body);
      startCreate();
      await refreshRules();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/hr/rules");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ مجموعة القواعد");
    } finally {
      setSaving(false);
    }
  };

  const submitTaxVersion = async (e: FormEvent) => {
    e.preventDefault();
    if (!canCreateTaxVersion) return;
    setTaxError(null);
    let groups: unknown;
    try {
      groups = JSON.parse(bracketGroups);
    } catch {
      setTaxError("مجموعات الشرائح ليست JSON صحيحًا — راجع الأقواس والفواصل.");
      return;
    }
    if (!Array.isArray(groups)) {
      setTaxError("مجموعات الشرائح يجب أن تكون قائمة JSON (تبدأ بـ [ وتنتهي بـ ]).");
      return;
    }
    setSaving(true);
    try {
      await hrApi.taxTableVersions.create({
        tax_table: Number(taxTable),
        valid_from: taxFrom,
        valid_to: taxTo || null,
        annual_personal_exemption: Number(exemption),
        bracket_groups: groups,
      });
      setTaxTo("");
      setBracketGroups("[]");
      taxVersions.setData(await hrApi.taxTableVersions.list());
    } catch (err) {
      setTaxError(err instanceof Error ? err.message : "تعذّر حفظ إصدار الجدول الضريبي");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "مجموعة قواعد جديدة" : "قواعد المرتبات والضرائب"}
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
            : "مجموعات قواعد الاحتساب والتأمينات والجداول الضريبية المؤرخة"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/hr/rules">← رجوع للقائمة</Link>
        </div>
      )}
      <p className="muted small">
        بلد الشركة الحالي: {companyCountry === "SA" ? "السعودية — لا ضريبة دخل على الرواتب، التأمينات الاجتماعية (GOSI) فقط" : "مصر — قانون 7 لسنة 2024 للضريبة + التأمينات الاجتماعية"}.
        مجموعة القواعد يجب أن تطابق بلد الشركة.
      </p>

      {isNew && (editing ? canEdit : canCreate) && (
        <Card title={editing ? `تعديل مجموعة القواعد: ${editing.name}` : "مجموعة قواعد جديدة"}>
          <form className="form-grid" onSubmit={submitRuleSet}>
            <label className="field">
              <span>البلد *</span>
              {/* بلد المجموعة يتبع بلد الشركة — لا خيار لبلد آخر (السيرفر يرفضه). */}
              <select value={companyCountry} onChange={() => undefined} disabled>
                <option value="EG">مصر</option>
                <option value="SA">السعودية</option>
              </select>
            </label>
            <label className="field">
              <span>اسم المجموعة *</span>
              <input value={name} onChange={(e) => setName(e.target.value)} required />
            </label>
            <label className="field">
              <span>سارية من *</span>
              <DateInput value={effectiveFrom} onChange={(v) => setEffectiveFrom(v)} required />
            </label>
            <label className="field">
              <span>سارية حتى (فارغ = ما زالت سارية)</span>
              <DateInput value={effectiveTo} onChange={(v) => setEffectiveTo(v)} />
            </label>
            <label className="field">
              <span>سن التقاعد *</span>
              <select value={retirementAge} onChange={(e) => setRetirementAge(e.target.value)}>
                <option value="60">60 سنة</option>
                <option value="61">61 سنة</option>
              </select>
            </label>
            <label className="field">
              <span>قاسم الشهر/اليوم (اختياري)</span>
              <input type="number" step="0.0001" min="0" value={divisor} onChange={(e) => setDivisor(e.target.value)} placeholder="مثال: 30" />
            </label>
            <h3 className="card-subtitle">التأمينات — الحدود والنسب %</h3>
            <label className="field">
              <span>الحد الأدنى لأجر التأمين</span>
              <input type="number" step="0.01" min="0" value={insurance.minBase} onChange={(e) => setIns("minBase", e.target.value)} />
            </label>
            <label className="field">
              <span>الحد الأقصى لأجر التأمين</span>
              <input type="number" step="0.01" min="0" value={insurance.maxBase} onChange={(e) => setIns("maxBase", e.target.value)} />
            </label>
            <label className="field">
              <span>نسبة الموظف %</span>
              <input type="number" step="0.01" min="0" max="100" value={insurance.employeeRate} onChange={(e) => setIns("employeeRate", e.target.value)} />
            </label>
            <label className="field">
              <span>نسبة صاحب العمل %</span>
              <input type="number" step="0.01" min="0" max="100" value={insurance.employerRate} onChange={(e) => setIns("employerRate", e.target.value)} />
            </label>
            {companyCountry === "SA" && (
              <h3 className="card-subtitle">تأمينات الوافدين — insurance_expat (السعودية — GOSI)</h3>
            )}
            {companyCountry === "SA" && (
              <>
                <label className="field">
                  <span>الحد الأدنى لأجر التأمين</span>
                  <input type="number" step="0.01" min="0" value={insuranceExpat.minBase} onChange={(e) => setInsEx("minBase", e.target.value)} />
                </label>
                <label className="field">
                  <span>الحد الأقصى لأجر التأمين</span>
                  <input type="number" step="0.01" min="0" value={insuranceExpat.maxBase} onChange={(e) => setInsEx("maxBase", e.target.value)} />
                </label>
                <label className="field">
                  <span>نسبة الموظف %</span>
                  <input type="number" step="0.01" min="0" max="100" value={insuranceExpat.employeeRate} onChange={(e) => setInsEx("employeeRate", e.target.value)} />
                </label>
                <label className="field">
                  <span>نسبة صاحب العمل %</span>
                  <input type="number" step="0.01" min="0" max="100" value={insuranceExpat.employerRate} onChange={(e) => setInsEx("employerRate", e.target.value)} />
                </label>
              </>
            )}
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "إنشاء مجموعة القواعد"}
              </Button>
              {editing && (
                <Button variant="outline-secondary" type="button" onClick={startCreate}>
                  إلغاء التعديل
                </Button>
              )}
            </div>
          </form>
          <ErrorBox message={formError} />
          <p className="muted small">
            الضريبة لا تُدخَل هنا أبدًا — مصدرها الجداول الضريبية المؤرخة في القسم بالأسفل.
            مجموعة قواعد مرتبطة بدورة مرتبات لا يمكن تعديل إعداداتها؛ أنشئ إصدارًا جديدًا بتاريخ سريان جديد.
          </p>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="مجموعات القواعد">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/hr/rules/new" onClick={startCreate}>+ مجموعة قواعد جديدة</CreateLink>
        </div>
        {ruleSets.loading ? (
          <Loading />
        ) : ruleSets.error ? (
          <ErrorBox message={ruleSets.error} />
        ) : (ruleSets.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد مجموعات قواعد بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الاسم</th>
                  <th>البلد</th>
                  <th>سارية من</th>
                  <th>سارية حتى</th>
                  <th>سن التقاعد</th>
                  <th>نشطة</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {(ruleSets.data ?? []).map((r) => (
                  <tr key={r.id}>
                    <td>{r.name}</td>
                    <td>{r.country === "SA" ? "السعودية" : "مصر"}</td>
                    <td className="nowrap">{fmtDateDMY(r.effective_from)}</td>
                    <td className="nowrap">{r.effective_to ? fmtDateDMY(r.effective_to) : "—"}</td>
                    <td className="num">{r.retirement_age}</td>
                    <td>{r.is_active ? "نعم" : "لا"}</td>
                    <td>
                      {canEdit && (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(r)}>
                          تعديل
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="الجداول الضريبية (قراءة فقط)">
        <p className="muted small">
          مصر: قانون 7 لسنة 2024 مهيأ مسبقًا (سارٍ من 01/03/2024، بلا نهاية).
          السعودية: لا يوجد جدول ضريبة دخل — تُطبق التأمينات الاجتماعية (GOSI) فقط.
          الإصدارات لا تُعدَّل؛ عند تغيير القانون أضف إصدارًا جديدًا بتاريخ سريان جديد.
        </p>
        {taxTables.loading ? (
          <Loading />
        ) : (taxTables.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد جداول ضريبية." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الكود</th>
                  <th>البلد</th>
                  <th>الاسم</th>
                  <th>مرجع القانون</th>
                </tr>
              </thead>
              <tbody>
                {(taxTables.data ?? []).map((t) => (
                  <tr key={t.id}>
                    <td>{t.code}</td>
                    <td>{t.country === "SA" ? "السعودية" : "مصر"}</td>
                    <td>{t.name_ar}</td>
                    <td>{t.law_reference ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <h3 className="card-subtitle">إصدارات الجداول الضريبية</h3>
        {taxVersions.loading ? (
          <Loading />
        ) : taxVersions.error ? (
          <ErrorBox message={taxVersions.error} />
        ) : (taxVersions.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد إصدارات بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الجدول</th>
                  <th>سارٍ من</th>
                  <th>سارٍ حتى</th>
                  <th>الإعفاء الشخصي السنوي</th>
                </tr>
              </thead>
              <tbody>
                {(taxVersions.data ?? []).map((v) => (
                  <tr key={v.id}>
                    <td>{v.table_code ?? v.tax_table}</td>
                    <td className="nowrap">{fmtDateDMY(v.valid_from)}</td>
                    <td className="nowrap">{v.valid_to ? fmtDateDMY(v.valid_to) : "—"}</td>
                    <td className="num">{fmtMoney(v.annual_personal_exemption)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {canCreateTaxVersion && (
          <form className="form-grid" onSubmit={submitTaxVersion}>
            <h3 className="card-subtitle">إضافة إصدار جديد</h3>
            <label className="field">
              <span>الجدول الضريبي *</span>
              <select value={taxTable} onChange={(e) => setTaxTable(e.target.value)} required>
                <option value="">— اختر الجدول —</option>
                {(taxTables.data ?? []).map((t) => (
                  <option key={t.id} value={String(t.id)}>
                    {t.code} — {t.name_ar}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>سارٍ من *</span>
              <DateInput value={taxFrom} onChange={(v) => setTaxFrom(v)} required />
            </label>
            <label className="field">
              <span>سارٍ حتى (فارغ = ما زال ساريًا)</span>
              <DateInput value={taxTo} onChange={(v) => setTaxTo(v)} />
            </label>
            <label className="field">
              <span>الإعفاء الشخصي السنوي *</span>
              <input type="number" step="0.01" min="0" value={exemption} onChange={(e) => setExemption(e.target.value)} required />
            </label>
            <label className="field field-wide">
              <span>مجموعات الشرائح (JSON) *</span>
              <textarea
                value={bracketGroups}
                onChange={(e) => setBracketGroups(e.target.value)}
                rows={6}
                dir="ltr"
                placeholder='[{"from": 0, "to": 600000, "rate": 0}, ...]'
              />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "إضافة الإصدار"}
              </Button>
            </div>
          </form>
        )}
        <ErrorBox message={taxError} />
      </Card>
        </>
      )}
    </div>
  );
}
