import { useEffect, useState } from "react";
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

/** صف ربط واحد كما يرجّعه الخادم: كل حقول الحسابات في كل موديلات الإعدادات. */
type LinkRow = {
  source: string;
  source_label: string;
  field: string;
  label_ar: string;
  account: { id: number; code: string; name_ar: string } | null;
  required_kind: string | null;
  configured: boolean;
  /** مكان التعديل الوحيد: الصف اللي ليه شاشة خاصة يظهر هنا للعرض فقط. */
  editable: boolean;
  own_screen_path: string | null;
  own_screen_label: string | null;
};

type LinkSection = { key: string; label_ar: string; rows: LinkRow[] };

/** اقتراح ربط من الخادم — عرض فقط، ولا يُحفظ إلا بموافقة صريحة. */
type LinkSuggestion = {
  source: string;
  source_label: string;
  field: string;
  label_ar: string;
  account: { id: number; code: string; name_ar: string } | null;
  reason: string;
  confidence: number;
  needs_review: boolean;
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

/** نوع الحساب المتوقع لكل ربط (من القائمة القديمة) — الخادم يفرض النوع
 *  لحسابي المراقبة، والباقي يبقى الترشيح في الشاشة كما كان. */
const KIND_BY_FIELD: Record<string, string> = Object.fromEntries(
  LINK_FIELDS.map((field) => [field.key as string, field.kind]),
);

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
  // الشاشة الموحّدة: كل روابط الشركة من الخادم (إعدادات محاسبية + شركة +
  // عمولات + غرامات + تعجيل تقسيط)، فالربط الجديد يظهر تلقائيًا بلا كود هنا.
  const [sections, setSections] = useState<LinkSection[]>([]);
  const [rowError, setRowError] = useState("");
  const [termsDays, setTermsDays] = useState<string | null>(null);
  const [discountLimit, setDiscountLimit] = useState<string | null>(null);
  const [payoutThreshold, setPayoutThreshold] = useState<string | null>(null);
  // شريط التصفية: بحث بالاسم أو الكود أو اسم الحقل، وعرض غير المربوط وحده.
  const [query, setQuery] = useState("");
  const [onlyUnlinked, setOnlyUnlinked] = useState(false);
  // الأقسام قابلة للفتح والقفل — الشاشة طويلة و«عام» وحده يشغل معظمها.
  const [closedSections, setClosedSections] = useState<Record<string, boolean>>({});
  // اقتراحات الربط التلقائي: تُعرض فقط، ولا تتحول إلى ربط إلا بموافقة
  // صريحة (صفًا صفًا أو الكل)، والحفظ يبقى بزرار «حفظ الربط».
  const [suggestions, setSuggestions] = useState<LinkSuggestion[] | null>(null);
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const [suggestError, setSuggestError] = useState("");
  const [suggestLoading, setSuggestLoading] = useState(false);
  const [saved, setSaved] = useState("");
  const [saveError, setSaveError] = useState("");
  const loadLinks = async () => {
    try {
      const payload = await apiGet<{ sections: LinkSection[] }>(
        `/accounting/account-links/?company=${companyId}`,
      );
      setSections(payload.sections ?? []);
    } catch (e) {
      setRowError(e instanceof Error ? e.message : "تعذّر تحميل روابط الحسابات");
    }
  };
  useEffect(() => {
    if (companyId) void loadLinks();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId]);
  const allRows = sections.flatMap((section) => section.rows);
  // «حسابات غير مربوطة» من نفس بيانات الروابط الموحّدة — لا من قائمة مكتوبة
  // بالإيد، وإلا ناقض الصندوقُ الجدولَ تحته.
  const missingLinks = allRows.filter((row) => !row.configured);
  const linkedCount = allRows.length - missingLinks.length;
  const needle = query.trim().toLowerCase();
  const rowMatches = (row: LinkRow) => {
    if (onlyUnlinked && row.configured) return false;
    if (!needle) return true;
    const haystack = [
      row.label_ar,
      row.field,
      row.source_label,
      row.account?.code ?? "",
      row.account?.name_ar ?? "",
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(needle);
  };
  // قسم بلا صفوف مطابقة يختفي أثناء البحث/الفلترة، ويبقى ظاهرًا في العرض
  // الكامل حتى لا يبدو أنه حُذف.
  const filtering = Boolean(needle) || onlyUnlinked;
  const visibleSections = sections
    .map((section) => ({ ...section, rows: section.rows.filter(rowMatches) }))
    .filter((section) => section.rows.length > 0 || !filtering);
  const rowKey = (row: LinkRow) => `${row.source}:${row.field}`;
  const rowValue = (row: LinkRow) =>
    links[rowKey(row)] ?? (row.account ? String(row.account.id) : "");
  // ربط الحسابات إعداد على مستوى الشركة كلها: الخادم يطلبه بـaccounting:edit
  // (+ مدير على مستوى الشركة)، فلا تعرض الشاشة حقولًا يرفضها.
  const canEditSettings = hasPerm("accounting:edit") && hasPerm("core:branch_all");

  const loadSuggestions = async () => {
    setSuggestError("");
    setSuggestLoading(true);
    try {
      const payload = await apiGet<{ suggestions: LinkSuggestion[] }>(
        `/accounting/account-links/suggestions/?company=${companyId}`,
      );
      const rows = payload.suggestions ?? [];
      setSuggestions(rows);
      // الاقتراح القوي فقط يبدأ محدَّدًا؛ «محتاج مراجعة» يبدأ فاضيًا دائمًا.
      setPicked(
        Object.fromEntries(
          rows
            .filter((row) => row.account && !row.needs_review)
            .map((row) => [`${row.source}:${row.field}`, true]),
        ),
      );
    } catch (e) {
      setSuggestError(e instanceof Error ? e.message : "تعذّر جلب اقتراحات الربط");
    } finally {
      setSuggestLoading(false);
    }
  };

  const applySuggestions = () => {
    const next = { ...links };
    for (const row of suggestions ?? []) {
      if (!row.account) continue;
      const key = `${row.source}:${row.field}`;
      if (!picked[key]) continue;
      next[key] = String(row.account.id);
    }
    setLinks(next);
    setSuggestions(null);
    setPicked({});
    setSaved("");
  };

  const saveLinks = async () => {
    setSaved("");
    setSaveError("");
    setRowError("");
    try {
      // الروابط: كل صف تغيّر يُحفظ على مسار الروابط الموحّد، فيُفحص على
      // الخادم (شركة/نشاط/نوع) ويُرفض تعديل ما له شاشة خاصة.
      for (const row of allRows) {
        if (!row.editable) continue;
        const value = links[rowKey(row)];
        const current = row.account ? String(row.account.id) : "";
        if (value === undefined || value === current) continue;
        await apiPatch("/accounting/account-links/", {
          source: row.source,
          field: row.field,
          account: value === "" ? null : Number(value),
        });
      }
      const body: Record<string, number | null> = {};
      if (termsDays !== null) body.default_payment_terms_days = Number(termsDays);
      if (discountLimit !== null) body.max_line_discount_pct = Number(discountLimit);
      if (payoutThreshold !== null) body.logistics_payout_approval_threshold = Number(payoutThreshold);
      await apiPatch("/accounting/account-settings/", body);
      settings.setData(
        await apiGet<AccountSettings>(`/accounting/account-settings/?company=${companyId}`),
      );
      setLinks({});
      await loadLinks();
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
            <strong>حسابات غير مربوطة:</strong> {missingLinks.map((row) => row.label_ar).join("، ")} —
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
            {rowError ? (
              <div className="col-12">
                <ErrorBox message={rowError} />
              </div>
            ) : null}
            <div className="col-12">
              <div className="d-flex flex-wrap gap-2 align-items-end" style={{ marginBottom: "0.5rem" }}>
                <label className="field" style={{ minWidth: "18rem", flex: "1 1 18rem" }}>
                  <span>بحث في الربط</span>
                  <input
                    type="search"
                    className="form-control"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="اسم الحقل أو كود الحساب أو اسمه…"
                    aria-label="بحث في ربط الحسابات"
                  />
                </label>
                <Button
                  variant={onlyUnlinked ? "primary" : "outline-secondary"}
                  type="button"
                  aria-pressed={onlyUnlinked}
                  onClick={() => setOnlyUnlinked((prev) => !prev)}
                >
                  {onlyUnlinked ? "عرض الكل" : "وريني غير المربوط بس"}
                </Button>
                <Button variant="outline-primary" type="button" disabled={suggestLoading} onClick={() => void loadSuggestions()}>
                  {suggestLoading ? "جارٍ الاقتراح…" : "ربط تلقائي (اقتراحات)"}
                </Button>
                <span className="muted" aria-live="polite">
                  مربوط <strong>{linkedCount}</strong> من <strong>{allRows.length}</strong>
                  {missingLinks.length > 0 ? ` — فاضل ${missingLinks.length}` : " — كله مربوط"}
                </span>
              </div>
              {filtering && visibleSections.every((section) => section.rows.length === 0) ? (
                <p className="muted">مفيش صف مطابق للبحث/الفلتر الحالي.</p>
              ) : null}
              {suggestError ? <ErrorBox message={suggestError} /> : null}
              {suggestions ? (
                <div className="border rounded p-2" style={{ marginTop: "0.5rem" }}>
                  <div className="d-flex flex-wrap align-items-center gap-2">
                    <strong>اقتراحات الربط</strong>
                    <span className="muted small">
                      مفيش حفظ لحد ما توافق — الموافقة تحط القيم في الشاشة، والحفظ بزرار «حفظ الربط».
                    </span>
                    <Button variant="primary" size="sm" type="button" onClick={applySuggestions}>
                      موافقة على المحدد
                    </Button>
                    <Button variant="outline-secondary" size="sm" type="button" onClick={() => { setSuggestions(null); setPicked({}); }}>
                      إلغاء
                    </Button>
                  </div>
                  {(() => {
                    const strong = suggestions.filter((row) => row.account && !row.needs_review);
                    const weak = suggestions.filter((row) => !row.account || row.needs_review);
                    const renderRow = (row: LinkSuggestion) => {
                      const key = `${row.source}:${row.field}`;
                      return (
                        <tr key={key}>
                          <td>
                            <input
                              type="checkbox"
                              aria-label={`اختيار اقتراح ${row.label_ar}`}
                              checked={Boolean(picked[key])}
                              disabled={!row.account}
                              onChange={(e) => setPicked({ ...picked, [key]: e.target.checked })}
                            />
                          </td>
                          <td>{row.label_ar}</td>
                          <td>{row.account ? `${row.account.code} — ${row.account.name_ar}` : "— لا اقتراح —"}</td>
                          <td className="muted">{row.reason || "—"}</td>
                          <td>{row.account ? `${Math.round(row.confidence * 100)}%` : "—"}</td>
                        </tr>
                      );
                    };
                    return (
                      <>
                        <p className="muted small" style={{ margin: "0.5rem 0 0.25rem" }}>
                          مقترحات واضحة ({strong.length})
                        </p>
                        {strong.length === 0 ? (
                          <p className="muted small">مفيش اقتراح واضح للأدوار غير المربوطة.</p>
                        ) : (
                          <table className="table table-sm">
                            <thead>
                              <tr>
                                <th>اختيار</th>
                                <th>الدور</th>
                                <th>الحساب المقترح</th>
                                <th>السبب</th>
                                <th>الثقة</th>
                              </tr>
                            </thead>
                            <tbody>{strong.map(renderRow)}</tbody>
                          </table>
                        )}
                        <p className="muted small" style={{ margin: "0.5rem 0 0.25rem" }}>
                          محتاج مراجعة ({weak.length}) — مش محدَّد تلقائيًا
                        </p>
                        {weak.length === 0 ? (
                          <p className="muted small">مفيش صفوف محتاجة مراجعة.</p>
                        ) : (
                          <table className="table table-sm">
                            <thead>
                              <tr>
                                <th>اختيار</th>
                                <th>الدور</th>
                                <th>الحساب المقترح</th>
                                <th>السبب</th>
                                <th>الثقة</th>
                              </tr>
                            </thead>
                            <tbody>{weak.map(renderRow)}</tbody>
                          </table>
                        )}
                      </>
                    );
                  })()}
                </div>
              ) : null}
            </div>
            {visibleSections.map((section) => (
              <div className="col-12" key={section.key}>
                <div
                  className="d-flex flex-wrap align-items-center gap-2"
                  style={{ marginTop: "0.75rem" }}
                >
                  <h3 className="section-title" style={{ margin: 0 }}>
                    {section.label_ar}
                  </h3>
                  <span className="muted small">
                    {section.rows.filter((row) => row.configured).length}/{section.rows.length}
                  </span>
                  <Button
                    plain
                    type="button"
                    className="btn btn-link p-0 text-decoration-none small"
                    aria-expanded={filtering || !closedSections[section.key]}
                    onClick={() =>
                      setClosedSections((prev) => ({ ...prev, [section.key]: !prev[section.key] }))
                    }
                  >
                    {filtering || !closedSections[section.key] ? "إخفاء ▾" : "إظهار ▸"}
                  </Button>
                </div>
                {!filtering && closedSections[section.key] ? null : section.rows.length === 0 ? (
                  <p className="muted small">
                    لا روابط في هذا القسم بعد — تظهر هنا تلقائيًا أول ما تُضاف إلى إعدادات الشركة.
                  </p>
                ) : (
                  <div className="row g-2">
                    {section.rows.map((row) => {
                      const key = rowKey(row);
                      if (!row.editable) {
                        // مكان تعديل واحد: الحقل ده بيتعدّل من شاشته الأصلية،
                        // فالشاشة الموحّدة تعرضه وتوصّل لها ولا تكرّر التعديل.
                        return (
                          <div className="col-md-4" key={key}>
                            <label className="form-label" htmlFor={`link-${key}`}>
                              {row.label_ar}
                            </label>
                            <div
                              id={`link-${key}`}
                              className="form-control bg-light text-muted"
                              aria-readonly="true"
                              data-readonly="true"
                            >
                              {row.account ? `${row.account.code} — ${row.account.name_ar}` : "— غير مربوط —"}
                            </div>
                            {row.own_screen_path ? (
                              <small className="muted d-block mt-1">
                                <span className="badge text-bg-light border me-1">للعرض فقط</span>
                                التعديل من{" "}
                                <Link to={row.own_screen_path}>«{row.own_screen_label}» ←</Link>
                              </small>
                            ) : null}
                          </div>
                        );
                      }
                      return (
                        <div className="col-md-4" key={key}>
                          <label className="form-label" htmlFor={`link-${key}`}>
                            {row.label_ar}
                          </label>
                          <SearchSelect
                            bare
                            id={`link-${key}`}
                            inputClassName="form-select"
                            ariaLabel={row.label_ar}
                            value={rowValue(row)}
                            onChange={(v) => setLinks({ ...links, [key]: v })}
                            disabled={!canEditSettings}
                            emptyLabel="— غير مربوط —"
                            placeholder="اكتب كود الحساب أو اسمه"
                            options={(accounts.data ?? [])
                              .filter((a) => a.is_active !== false)
                              .filter((a) => {
                                const kind = row.required_kind ?? KIND_BY_FIELD[row.field];
                                return !kind || a.kind === kind;
                              })
                              .map((a) => ({ value: String(a.id), label: a.name_ar, code: a.code }))}
                          />
                          {row.required_kind ? (
                            <small className="muted">
                              يقبل حسابات{" "}
                              {row.required_kind === "asset"
                                ? "الأصول"
                                : row.required_kind === "liability"
                                  ? "الخصوم"
                                  : row.required_kind}{" "}
                              فقط.
                            </small>
                          ) : null}
                        </div>
                      );
                    })}
                  </div>
                )}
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
