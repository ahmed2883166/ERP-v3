import { useEffect, useState, type FormEvent } from "react";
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
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink, StatusBadge,
  DataTable,
} from "../../components/ui";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { fmtDateDMY, todayISO } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { ListFilters } from "../../components/ListFilters";
import { RowActions } from "../../components/RowActions";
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
  const companyId = companyIdOf(user);

  const [formError, setFormError] = useState<string | null>(null);
  // شاشتان: قائمة مجموعات القواعد ومسار إنشاء مجموعة.
  const isNew = Boolean(useMatch("/hr/rules/new"));
  const navigate = useNavigate();
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<PayrollRuleSet | null>(null);

  const [name, setName] = useState("");
  const [effectiveFrom, setEffectiveFrom] = useState(today());
  const [effectiveTo, setEffectiveTo] = useState("");
  const [retirementAge, setRetirementAge] = useState("60");
  const [divisor, setDivisor] = useState("");
  const [insurance, setInsurance] = useState<InsuranceFields>(EMPTY_INS);
  const [insuranceExpat, setInsuranceExpat] = useState<InsuranceFields>(EMPTY_INS);

  const company = useLoad<Company[]>(
    () => apiGet<Company[]>("/core/companies/"),
    [],
  );
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const ruleSets = useLoad<PayrollRuleSet[]>(
    () => hrApi.ruleSets.list(companyId ?? 0),
    [companyId],
  );
  const taxTables = useLoad<TaxTable[]>(() => hrApi.taxTables.list());
  const taxVersions = useLoad<TaxTableVersion[]>(() => hrApi.taxTableVersions.list());
  // نسخة الشرائح السارية اليوم — للعرض في بند الضريبة داخل قواعد المرتبات.
  const activeTaxVersion =
    (taxVersions.data ?? []).find((version) => {
      const today = todayISO();
      return version.valid_from <= today && (!version.valid_to || version.valid_to >= today);
    }) ??
    (taxVersions.data ?? [])[0] ??
    null;

  const companyCountry = company.data?.find((c) => c.id === companyId)?.country ?? "EG";

  // إصدار جديد يرث نسب التأمينات من المجموعة السارية لحظة وصول البيانات —
  // النسب مش بتتعدل هنا، فإصدار بلا تأمينات كان ينزل المرتب بلا تأمين.
  useEffect(() => {
    if (editing) return;
    const list = ruleSets.data ?? [];
    if (!list.length) return;
    if (insurance.employeeRate !== "" || insurance.employerRate !== "") return;
    const active = list.find((rs) => !rs.effective_to || rs.effective_to >= today());
    const activeCfg = (active?.configuration ?? {}) as Record<string, unknown>;
    setInsurance({
      minBase: cfgNum(activeCfg, "insurance", "min_base"),
      maxBase: cfgNum(activeCfg, "insurance", "max_base"),
      employeeRate: cfgNum(activeCfg, "insurance", "employee_rate"),
      employerRate: cfgNum(activeCfg, "insurance", "employer_rate"),
    });
    setInsuranceExpat({
      minBase: cfgNum(activeCfg, "insurance_expat", "min_base"),
      maxBase: cfgNum(activeCfg, "insurance_expat", "max_base"),
      employeeRate: cfgNum(activeCfg, "insurance_expat", "employee_rate"),
      employerRate: cfgNum(activeCfg, "insurance_expat", "employer_rate"),
    });
  }, [editing, ruleSets.data, insurance.employeeRate, insurance.employerRate]);

  const refreshRules = async () => {
    ruleSets.setData(await hrApi.ruleSets.list(companyId ?? 0));
  };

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
    // النسب مش بتتعدل هنا، فإصدار جديد يبدأ بنسب المجموعة السارية بدل ما
    // يتعمل بلا تأمينات — وإلا ينزل المرتب بلا تأمين بلا ما حد ياخد باله.
    const active = (ruleSets.data ?? []).find(
      (rs) => !rs.effective_to || rs.effective_to >= today(),
    );
    const activeCfg = (active?.configuration ?? {}) as Record<string, unknown>;
    setInsurance({
      minBase: cfgNum(activeCfg, "insurance", "min_base"),
      maxBase: cfgNum(activeCfg, "insurance", "max_base"),
      employeeRate: cfgNum(activeCfg, "insurance", "employee_rate"),
      employerRate: cfgNum(activeCfg, "insurance", "employer_rate"),
    });
    setInsuranceExpat({
      minBase: cfgNum(activeCfg, "insurance_expat", "min_base"),
      maxBase: cfgNum(activeCfg, "insurance_expat", "max_base"),
      employeeRate: cfgNum(activeCfg, "insurance_expat", "employee_rate"),
      employerRate: cfgNum(activeCfg, "insurance_expat", "employer_rate"),
    });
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

  // فلترة مجموعات القواعد على العميل: بحث بالاسم + شيبس الحالة.
  const filtered = (ruleSets.data ?? []).filter((r) => {
    if (statusFilter === "active" && !r.is_active) return false;
    if (statusFilter === "inactive" && r.is_active) return false;
    const needle = search.trim();
    return !needle || r.name.includes(needle);
  });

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
            <h3 className="card-subtitle">بند التأمينات — حصة العامل وحصة صاحب العمل</h3>
            <div className="field" style={{ gridColumn: "1 / -1" }}>
              <div className="muted small">
                النسب المحفوظة في قواعد هذه المجموعة — والمحرك يقرأ إصدار الحزمة المؤكد الأحدث إن وُجد له إصدار ساري، فالمصدر النهائي دائمًا «التأمينات الاجتماعية»:
                {" "}حصة العامل <strong>{insurance.employeeRate || "—"}%</strong>
                {" · "}حصة صاحب العمل <strong>{insurance.employerRate || "—"}%</strong>
                {" · "}أجر التأمين من <strong>{insurance.minBase || "—"}</strong> إلى <strong>{insurance.maxBase || "—"}</strong>
              </div>
              <div className="small" style={{ marginTop: "0.25rem" }}>
                <strong>التعديل من «التأمينات الاجتماعية»</strong> — هنا عرض فقط، لا تعديل.
              </div>
            </div>
            <h3 className="card-subtitle">بند الضريبة</h3>
            <div className="field" style={{ gridColumn: "1 / -1" }}>
              <div className="muted small">
                {activeTaxVersion
                  ? <>الشرائح السارية: <strong>{activeTaxVersion.table_code ?? "—"}</strong> من <strong>{fmtDateDMY(activeTaxVersion.valid_from)}</strong>
                    {activeTaxVersion.valid_to ? <> حتى <strong>{fmtDateDMY(activeTaxVersion.valid_to)}</strong></> : " — بلا نهاية"}
                    {" · "}الإعفاء الشخصي السنوي <strong>{fmtMoney(activeTaxVersion.annual_personal_exemption)}</strong></>
                  : "لا توجد شرائح ضريبية سارية — عرّفها من «ضريبة المرتبات»."}
              </div>
              <div className="small" style={{ marginTop: "0.25rem" }}>
                <strong>التعديل من «ضريبة المرتبات»</strong> — هنا عرض فقط، لا تعديل.
              </div>
            </div>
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
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث باسم مجموعة القواعد…"
          statusOptions={[
            { value: "active", label: "نشطة" },
            { value: "inactive", label: "موقوفة" },
          ]}
          status={statusFilter}
          onStatusChange={setStatusFilter}
          count={filtered.length}
          onClear={() => {
            setSearch("");
            setStatusFilter("");
          }}
        />
        {ruleSets.loading ? (
          <Loading />
        ) : ruleSets.error ? (
          <ErrorBox message={ruleSets.error} />
        ) : (ruleSets.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد مجموعات قواعد بعد." />
        ) : (
          <DataTable
            columns={[
              { key: "c1", header: "الاسم", render: (r) => r.name },
              { key: "c2", header: "البلد", render: (r) => r.country === "SA" ? "السعودية" : "مصر" },
              {
                key: "c3",
                header: "سارية من",
                className: "nowrap",
                render: (r) => fmtDateDMY(r.effective_from),
              },
              {
                key: "c4",
                header: "سارية حتى",
                className: "nowrap",
                render: (r) => r.effective_to ? fmtDateDMY(r.effective_to) : "—",
              },
              { key: "c5", header: "سن التقاعد", numeric: true, render: (r) => r.retirement_age },
              {
                key: "c6",
                header: "نشطة",
                render: (r) => (
                  <StatusBadge tone={r.is_active ? "green" : "grey"} dot>
                    {r.is_active ? "نشطة" : "موقوفة"}
                  </StatusBadge>
                ),
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (r) => (
                  <RowActions
                    primary={
                      canEdit ? (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(r)}>
                          تعديل
                        </Button>
                      ) : undefined
                    }
                  />
                ),
              },
            ]}
            rows={filtered}
            rowKey={(r) => r.id}
  tableClassName="table--mobile-cards"
/>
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
          <DataTable
            columns={[
              { key: "c1", header: "الكود", render: (t) => t.code },
              { key: "c2", header: "البلد", render: (t) => t.country === "SA" ? "السعودية" : "مصر" },
              { key: "c3", header: "الاسم", render: (t) => t.name_ar },
              { key: "c4", header: "مرجع القانون", render: (t) => t.law_reference ?? "—" },
            ]}
            rows={taxTables.data ?? []}
            rowKey={(t) => t.id}
  tableClassName="table--mobile-cards"
/>
        )}

        <h3 className="card-subtitle">إصدارات الجداول الضريبية</h3>
        {taxVersions.loading ? (
          <Loading />
        ) : taxVersions.error ? (
          <ErrorBox message={taxVersions.error} />
        ) : (taxVersions.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد إصدارات بعد." />
        ) : (
          <DataTable
            columns={[
              { key: "c1", header: "الجدول", render: (v) => v.table_code ?? v.tax_table },
              {
                key: "c2",
                header: "سارٍ من",
                className: "nowrap",
                render: (v) => fmtDateDMY(v.valid_from),
              },
              {
                key: "c3",
                header: "سارٍ حتى",
                className: "nowrap",
                render: (v) => v.valid_to ? fmtDateDMY(v.valid_to) : "—",
              },
              {
                key: "c4",
                header: "الإعفاء الشخصي السنوي",
                numeric: true,
                render: (v) => fmtMoney(v.annual_personal_exemption),
              },
            ]}
            rows={taxVersions.data ?? []}
            rowKey={(v) => v.id}
  tableClassName="table--mobile-cards"
/>
        )}

      </Card>
        </>
      )}
    </div>
  );
}
