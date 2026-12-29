import { useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, apiPatch, companyIdOf, type Account } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { SearchSelect } from "../../components/SearchSelect";

export type AccountSettings = {
  id: number;
  unbilled_revenue_account: number | null;
  unbilled_receivable_account: number | null;
  transport_cost_account: number | null;
  owner_payable_account: number | null;
  accrued_expense_account: number | null;
  trip_expense_account: number | null;
  /** مهلة السداد الافتراضية بالأيام (تاريخ الاستحقاق = تاريخ الفاتورة + المهلة). */
  default_payment_terms_days?: number;
  /** أقصى خصم بند بيع بلا اعتماد (%) — ما فوقه يحتاج صلاحية الاعتماد. */
  max_line_discount_pct?: string | number;
  /** حد اعتماد صرف النقل — صرف/شطب بهذا المبلغ أو أكثر يحتاج اعتمادًا معتمدًا. */
  logistics_payout_approval_threshold?: string | number;
  /** مخصص الإجازات: حساب الالتزام وحساب المصروف التقديري — مربوطان لا مُنشآن. */
  leave_provision_account?: number | null;
  leave_provision_expense_account?: number | null;
  /** عجز العهدة المحمَّل على الموظف — ذمة مدينة، لا يُنشأ حسابها تلقائيًا. */
  shortage_receivable_account?: number | null;
  /** مكافآت · علاوات · بدل عطلات: مصروف ومستحق لكل نوع باسمه (٢٨/١٢/٢٠٢٦). */
  bonus_expense_account?: number | null;
  bonus_payable_account?: number | null;
  salary_increase_expense_account?: number | null;
  salary_increase_payable_account?: number | null;
  holiday_allowance_expense_account?: number | null;
  holiday_allowance_payable_account?: number | null;
  /** حسابا المراقبة (بند ٤): فارغان = 1100/2000، فلا يتغير سلوك شركة قائمة. */
  customer_control_account?: number | null;
  supplier_control_account?: number | null;
};

/** الربطات التي تعتمدها عمليات النقل — الحساب يأتي من الدليل لا من الكود. */
const LINK_FIELDS: { key: keyof AccountSettings & string; label: string; kind: string }[] = [
  { key: "unbilled_revenue_account", label: "الإيراد غير المفوتر", kind: "revenue" },
  { key: "unbilled_receivable_account", label: "الذمم غير المفوترة", kind: "asset" },
  { key: "transport_cost_account", label: "تكلفة النقل", kind: "expense" },
  { key: "owner_payable_account", label: "مستحق صاحب العربية", kind: "liability" },
  { key: "accrued_expense_account", label: "المصروفات المستحقة", kind: "liability" },
  { key: "trip_expense_account", label: "مصروفات الرحلات", kind: "expense" },
  // مخصص الإجازات وعجز العهدة: تُربط من هنا، والنظام لا ينشئها في الشجرة.
  { key: "leave_provision_account", label: "مخصص الإجازات (الالتزام)", kind: "liability" },
  { key: "leave_provision_expense_account", label: "مصروف مخصص الإجازات", kind: "expense" },
  { key: "shortage_receivable_account", label: "عجز العهدة المحمَّل على الموظف", kind: "asset" },
  // كل نوع من الثلاثة بحساب مصروف وحساب مستحق باسمه: قيد الاستحقاق يقفل على
  // المصروف والمستحق، وقيد الصرف يقفل مستحق النوع نفسه (قرار أحمد ٢٨/١٢).
  { key: "bonus_expense_account", label: "مصروف المكافآت", kind: "expense" },
  { key: "bonus_payable_account", label: "مكافآت مستحقة", kind: "liability" },
  { key: "salary_increase_expense_account", label: "مصروف العلاوات", kind: "expense" },
  { key: "salary_increase_payable_account", label: "علاوات مستحقة", kind: "liability" },
  { key: "holiday_allowance_expense_account", label: "مصروف بدل العطلات", kind: "expense" },
  { key: "holiday_allowance_payable_account", label: "بدل عطلات مستحق", kind: "liability" },
  // حسابا المراقبة (بند ٤): العملاء والموردون. غياب الربط يرجع إلى 1100/2000
  // في شجرة الشركة — الشركات الشغالة الآن لا يتغير قيد واحد عندها.
  { key: "customer_control_account", label: "حساب العملاء الرقابي", kind: "asset" },
  { key: "supplier_control_account", label: "حساب الموردين الرقابي", kind: "liability" },
];

/** ربط الحسابات المحاسبية — إعداد مستقل بدل أن يزاحم دليل الحسابات. */
export default function AccountMappingPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);

  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  const settings = useLoad<AccountSettings>(
    () => apiGet<AccountSettings>(`/accounting/account-settings/?company=${companyId}`),
    [companyId],
  );
  const [links, setLinks] = useState<Record<string, string>>({});
  const [termsDays, setTermsDays] = useState<string | null>(null);
  const [discountLimit, setDiscountLimit] = useState<string | null>(null);
  const [payoutThreshold, setPayoutThreshold] = useState<string | null>(null);
  const [saved, setSaved] = useState("");
  const [saveError, setSaveError] = useState("");
  const missingLinks = LINK_FIELDS.filter((field) => !settings.data?.[field.key as keyof AccountSettings]);
  const linkValue = (key: string) =>
    links[key] ?? String(settings.data?.[key as keyof AccountSettings] ?? "");
  // ربط الحسابات إعداد على مستوى الشركة كلها: الخادم يطلبه بـaccounting:edit
  // (+ مدير على مستوى الشركة)، فلا تعرض الشاشة حقولًا يرفضها.
  const canEditSettings = hasPerm("accounting:edit") && hasPerm("core:branch_all");

  const saveLinks = async () => {
    setSaved("");
    setSaveError("");
    try {
      const body: Record<string, number | null> = {};
      for (const field of LINK_FIELDS) {
        const value = links[field.key];
        if (value !== undefined) body[field.key] = value === "" ? null : Number(value);
      }
      if (termsDays !== null) body.default_payment_terms_days = Number(termsDays);
      if (discountLimit !== null) body.max_line_discount_pct = Number(discountLimit);
      if (payoutThreshold !== null) body.logistics_payout_approval_threshold = Number(payoutThreshold);
      await apiPatch("/accounting/account-settings/", body);
      settings.setData(
        await apiGet<AccountSettings>(`/accounting/account-settings/?company=${companyId}`),
      );
      setLinks({});
      setTermsDays(null);
      setDiscountLimit(null);
      setPayoutThreshold(null);
      setSaved("تم حفظ الربط");
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "تعذّر حفظ الربط");
    }
  };

  return (
    <div>
      <PageHeader title="ربط الحسابات المحاسبية" subtitle="حسابات العمليات: النقل، الذمم غير المفوترة، العملاء والموردون، مخصص الإجازات، عجز العهدة" />
      <div style={{ marginBottom: "0.75rem" }}>
        <Link className="btn btn-outline-secondary" to="/accounting/accounts">
          ← رجوع إلى دليل الحسابات
        </Link>
      </div>
      <Card>
        {settings.data && missingLinks.length > 0 ? (
          <div className="alert alert-warning" role="alert">
            <strong>حسابات غير مربوطة:</strong> {missingLinks.map((field) => field.label).join("، ")} —
            العمليات التي تحتاجها تُرفض برسالة تسمّي الحساب الناقص، ولا يُنشئ النظام حسابًا تلقائيًا.
            اربطها هنا قبل بدء الشغل عليها.
          </div>
        ) : null}
        <p className="muted">
          عمليات النقل تعترف بالإيراد عند التسليم: اربط حساب الإيراد غير المفوتر وحساب الذمم غير
          المفوترة وحساب تكلفة النقل. بدون الربط يرفض النظام تسليم البوليصة برسالة تسمّي الحساب
          الناقص، ولا يُنشأ أي حساب تلقائيًا.
        </p>
        {settings.loading ? (
          <Loading />
        ) : settings.error ? (
          <ErrorBox message={settings.error} />
        ) : (
          <div className="row g-2">
            {LINK_FIELDS.map((field) => (
              <div className="col-md-4" key={field.key}>
                <label className="form-label" htmlFor={`link-${field.key}`}>
                  {field.label}
                </label>
                <SearchSelect
                  bare
                  id={`link-${field.key}`}
                  inputClassName="form-select"
                  ariaLabel={field.label}
                  value={linkValue(field.key)}
                  onChange={(v) => setLinks({ ...links, [field.key]: v })}
                  disabled={!canEditSettings}
                  emptyLabel="— غير مربوط —"
                  placeholder="اكتب كود الحساب أو اسمه"
                  options={(accounts.data ?? [])
                    .filter((a) => a.kind === field.kind)
                    .map((a) => ({ value: String(a.id), label: a.name_ar, code: a.code }))}
                />
              </div>
            ))}
            <div className="col-md-4">
              <label className="form-label" htmlFor="terms-days">
                مهلة السداد الافتراضية (أيام)
              </label>
              <input
                id="terms-days"
                type="number"
                min="0"
                step="1"
                className="form-control"
                disabled={!canEditSettings}
                value={termsDays ?? String(settings.data?.default_payment_terms_days ?? 30)}
                onChange={(e) => setTermsDays(e.target.value)}
                title="تُستخدم في تاريخ استحقاق فواتير البيع والشراء التي لا تحمل شرط سداد ولا مهلة على الشريك."
              />
              <small className="muted">
                تاريخ الاستحقاق = تاريخ الفاتورة + المهلة. مهلة الشريك تسبق هذا الإعداد.
              </small>
            </div>
            <div className="col-md-4">
              <label className="form-label" htmlFor="line-discount-pct">
                أقصى خصم بند بيع بلا اعتماد (%)
              </label>
              <input
                id="line-discount-pct"
                type="number"
                min="0"
                max="100"
                step="0.01"
                className="form-control"
                disabled={!canEditSettings}
                value={discountLimit ?? String(settings.data?.max_line_discount_pct ?? "10")}
                onChange={(e) => setDiscountLimit(e.target.value)}
                title="خصم بند أكبر من هذه النسبة من قيمة البند يحتاج صلاحية اعتماد المبيعات (retail:approve)."
              />
              <small className="muted">
                حتى هذه النسبة يقبل الخادم خصم البند بصلاحية الإنشاء؛ ما فوقها يحتاج اعتمادًا.
              </small>
            </div>
            <div className="col-md-4">
              <label className="form-label" htmlFor="payout-approval-threshold">
                حد اعتماد صرف النقل
              </label>
              <input
                id="payout-approval-threshold"
                type="number"
                min="0"
                step="0.01"
                className="form-control"
                disabled={!canEditSettings}
                value={payoutThreshold ?? String(settings.data?.logistics_payout_approval_threshold ?? "50000")}
                onChange={(e) => setPayoutThreshold(e.target.value)}
                title="تسوية مطالبة (شطب فرق أو صرف من الخزينة) بهذا المبلغ أو أكثر تحتاج طلب اعتماد مالي معتمدًا قبل الترحيل."
              />
              <small className="muted">
                شطب فرق التسوية وصرف التسوية من الخزينة بهذا المبلغ أو أكثر يحتاج اعتمادًا ثانيًا. صفر = البوابة مطفية.
              </small>
            </div>
            <div className="col-12">
              <Button variant="primary" type="button" disabled={!canEditSettings} onClick={() => void saveLinks()}
              >
                حفظ الربط
              </Button>
              {saved ? <span className="ms-2">{saved}</span> : null}
              {saveError ? <span className="ms-2 text-danger">{saveError}</span> : null}
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
