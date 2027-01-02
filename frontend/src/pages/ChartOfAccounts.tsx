import { useMemo, useState } from "react";
import { apiGet, apiPatch, apiPost, companyIdOf, type Account } from "../api";
import { useAuth } from "../auth";
import { searchParam } from "../deepLink";
import { usePermissions } from "../permissions";
import { Link } from "react-router-dom";
import { DataTable, Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../components/ui";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";

type AccountSettings = {
  id: number;
  unbilled_revenue_account: number | null;
  unbilled_receivable_account: number | null;
  transport_cost_account: number | null;
  owner_payable_account: number | null;
  accrued_expense_account: number | null;
  trip_expense_account: number | null;
};

/** الربطات التي تعتمدها عمليات النقل — الحساب يأتي من الدليل لا من الكود. */
const LINK_FIELDS: { key: keyof AccountSettings & string; label: string; kind: string }[] = [
  { key: "unbilled_revenue_account", label: "الإيراد غير المفوتر", kind: "revenue" },
  { key: "unbilled_receivable_account", label: "الذمم غير المفوترة", kind: "asset" },
  { key: "transport_cost_account", label: "تكلفة النقل", kind: "expense" },
  { key: "owner_payable_account", label: "مستحق صاحب العربية", kind: "liability" },
  { key: "accrued_expense_account", label: "المصروفات المستحقة", kind: "liability" },
  { key: "trip_expense_account", label: "مصروفات الرحلات", kind: "expense" },
];

const KIND_LABELS: Record<string, string> = {
  asset: "أصول",
  liability: "خصوم",
  equity: "حقوق ملكية",
  revenue: "إيرادات",
  expense: "مصروفات",
};

const KIND_OPTIONS = Object.entries(KIND_LABELS);

/** حساب مع موضعه في الشجرة: العمق والأبناء (بعد ترتيبهم بالكود). */
type TreeNode = {
  account: Account;
  depth: number;
  children: TreeNode[];
};

/** مقارنة الأكواد كأرقام حين تكون رقمية، وإلا نصًّا — 1001 قبل 1010 قبل 2a. */
function byCode(a: Account, b: Account): number {
  return a.code.localeCompare(b.code, "en", { numeric: true });
}

/**
 * يبني الشجرة من القائمة المسطّحة التي يعيدها الخادم.
 * حساب أبوه غير موجود في القائمة (أو أبوه نفسه) يُعامل كجذر، فلا يختفي
 * أي حساب من الشاشة مهما كان الأب.
 */
function buildTree(accounts: Account[]): { roots: TreeNode[]; byId: Map<number, Account> } {
  const byId = new Map(accounts.map((a) => [a.id, a]));
  const childrenOf = new Map<number, Account[]>();
  const roots: Account[] = [];
  for (const account of accounts) {
    const parentId = account.parent ?? null;
    if (parentId === null || parentId === account.id || !byId.has(parentId)) {
      roots.push(account);
      continue;
    }
    const bucket = childrenOf.get(parentId) ?? [];
    bucket.push(account);
    childrenOf.set(parentId, bucket);
  }
  const sortRec = (list: Account[], depth: number): TreeNode[] =>
    [...list].sort(byCode).map((account) => ({
      account,
      depth,
      children: sortRec(childrenOf.get(account.id) ?? [], depth + 1),
    }));
  return { roots: sortRec(roots, 0), byId };
}

/** مسار الحساب من الجذر حتى نفسه: أصول > أصول متداولة > نقدية > صندوق. */
function pathOf(account: Account, byId: Map<number, Account>): string {
  const names: string[] = [];
  const seen = new Set<number>();
  let node: Account | undefined = account;
  while (node && !seen.has(node.id)) {
    seen.add(node.id);
    names.unshift(node.name_ar);
    node = node.parent ? byId.get(node.parent) : undefined;
  }
  return names.join(" > ");
}

/** معرّفات الحساب وأبنائه وأحفاده — تُستثنى من قائمة اختيار الأب عند التعديل. */
function subtreeIds(account: Account, childrenOf: Map<number, Account[]>): Set<number> {
  const out = new Set<number>([account.id]);
  const stack = [account.id];
  while (stack.length) {
    const id = stack.pop() as number;
    for (const child of childrenOf.get(id) ?? []) {
      if (out.has(child.id)) continue;
      out.add(child.id);
      stack.push(child.id);
    }
  }
  return out;
}

type FormMode = { kind: "create"; parentId: number | null } | { kind: "edit"; account: Account };

/** نموذج إضافة حساب فرعي أو تعديل حساب: الأب من قائمة، لا كتابة كود. */
function AccountForm({
  mode,
  accounts,
  companyId,
  onClose,
  onSaved,
}: {
  mode: FormMode;
  accounts: Account[];
  companyId: number | null;
  onClose: () => void;
  onSaved: () => Promise<void> | void;
}) {
  const editing = mode.kind === "edit" ? mode.account : null;
  const [parentId, setParentId] = useState<string>(
    mode.kind === "edit" ? String(mode.account.parent ?? "") : mode.parentId ? String(mode.parentId) : "",
  );
  // التعديل يفتح على بيانات الحساب: كانت الحقول تبدأ فارغة فتُمسح الأسماء
  // إن حفظ المستخدم دون إعادة كتابتها.
  const [code, setCode] = useState(editing?.code ?? "");
  const [nameAr, setNameAr] = useState(editing?.name_ar ?? "");
  const [nameEn, setNameEn] = useState(editing?.name_en ?? "");
  const [kind, setKind] = useState(editing?.kind ?? "");
  const [isActive, setIsActive] = useState(editing?.is_active !== false);
  // تصنيف القوائم: يختاره المستخدم بنفسه فيمسح علامة «تقديري» على الخادم.
  const [statementClass, setStatementClass] = useState(editing?.statement_class ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const byId = useMemo(() => new Map(accounts.map((a) => [a.id, a])), [accounts]);
  const childrenOf = useMemo(() => {
    const map = new Map<number, Account[]>();
    for (const a of accounts) {
      if (a.parent) {
        const bucket = map.get(a.parent) ?? [];
        bucket.push(a);
        map.set(a.parent, bucket);
      }
    }
    return map;
  }, [accounts]);
  // عند التعديل: الحساب نفسه وكل أبنائه وأحفاده لا يصلحون أبًا له (دوران).
  const blocked = useMemo(() => (editing ? subtreeIds(editing, childrenOf) : new Set<number>()), [editing, childrenOf]);
  const parent = parentId ? byId.get(Number(parentId)) : undefined;
  // الحساب الفرعي تحت «النقدية» أو «البنك» يصبح خزينة/بنكًا تلقائيًا،
  // فنقولها للمستخدم في مكان الإدخال بدل أن يبحث عنه في شاشة أخرى.
  const treasuryRoot = (() => {
    let node = parent;
    const seen = new Set<number>();
    while (node && !seen.has(node.id)) {
      seen.add(node.id);
      if (node.code === "1000" || node.code === "1010") return node.code;
      node = node.parent ? byId.get(node.parent) : undefined;
    }
    return "";
  })();
  // نوع الحساب الفرعي هو نوع أبيه — لا يُختار يدويًا حين يوجد أب.
  const effectiveKind = parent ? parent.kind ?? "" : kind;

  const parentOptions = useMemo(() => {
    const { roots } = buildTree(accounts.filter((a) => !blocked.has(a.id)));
    const flat: { account: Account; depth: number }[] = [];
    const walk = (nodes: TreeNode[]) => {
      for (const node of nodes) {
        flat.push({ account: node.account, depth: node.depth });
        walk(node.children);
      }
    };
    walk(roots);
    return flat;
  }, [accounts, blocked]);

  const submit = async () => {
    setError("");
    if (!code.trim() && !editing) {
      setError("كود الحساب مطلوب.");
      return;
    }
    if (!nameAr.trim()) {
      setError("اسم الحساب مطلوب.");
      return;
    }
    if (!effectiveKind) {
      setError("اختر نوع الحساب.");
      return;
    }
    setSaving(true);
    try {
      const body = {
        name_ar: nameAr.trim(),
        name_en: nameEn.trim(),
        kind: effectiveKind,
        parent: parentId ? Number(parentId) : null,
        // «تصنيف تلقائي» يعني تفريغ التصنيف، لا حذف الحقل من الطلب: الحقل
        // المحذوف يُبقي التصنيف القديم في PATCH فلا يتحقق ما اختاره المستخدم.
        // null يمسحه فيرجع الحساب لقاعدة الاستنتاج الافتراضية.
        statement_class: statementClass || null,
      };
      if (editing) {
        await apiPatch(`/accounting/accounts/${editing.id}/?company=${companyId}`, { ...body, is_active: isActive });
      } else {
        await apiPost(`/accounting/accounts/?company=${companyId}`, { ...body, code: code.trim() });
      }
      await onSaved();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر حفظ الحساب");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="card" style={{ border: "1px solid var(--border)" }}>
      <h2 className="card-title">
        {editing ? `تعديل الحساب ${editing.code} — ${editing.name_ar}` : "إضافة حساب فرعي"}
      </h2>
      <div className="row g-2">
        <div className="col-md-4">
          <label className="form-label" htmlFor="account-parent">الحساب الأب</label>
          <select
            id="account-parent"
            className="form-select"
            value={parentId}
            onChange={(e) => setParentId(e.target.value)}
          >
            <option value="">— حساب رئيسي (بلا أب) —</option>
            {parentOptions.map(({ account: a, depth }) => (
              <option key={a.id} value={a.id}>
                {"— ".repeat(depth)}
                {a.code} — {a.name_ar}
              </option>
            ))}
          </select>
        </div>
        {editing ? (
          <div className="col-md-2">
            <label className="form-label" htmlFor="account-code">الكود</label>
            <input id="account-code" className="form-control" value={editing.code} readOnly disabled />
          </div>
        ) : (
          <div className="col-md-2">
            <label className="form-label" htmlFor="account-code">الكود *</label>
            <input
              id="account-code"
              className="form-control"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              placeholder="1101"
            />
          </div>
        )}
        <div className="col-md-3">
          <label className="form-label" htmlFor="account-name-ar">الاسم بالعربية *</label>
          <input
            id="account-name-ar"
            className="form-control"
            value={nameAr}
            onChange={(e) => setNameAr(e.target.value)}
          />
        </div>
        <div className="col-md-3">
          <label className="form-label" htmlFor="account-name-en">الاسم بالإنجليزية</label>
          <input
            id="account-name-en"
            className="form-control"
            value={nameEn}
            onChange={(e) => setNameEn(e.target.value)}
            dir="ltr"
          />
        </div>
        <div className="col-md-4">
          <label className="form-label" htmlFor="account-kind">نوع الحساب</label>
          {parent || editing ? (
            <input
              id="account-kind"
              className="form-control"
              value={KIND_LABELS[effectiveKind] ?? effectiveKind ?? "—"}
              readOnly
              disabled
            />
          ) : (
            <select id="account-kind" className="form-select" value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="">— اختر النوع —</option>
              {KIND_OPTIONS.map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          )}
          {parent ? <small className="muted">يأخذ نوع الحساب الأب تلقائيًا.</small> : null}
          {effectiveKind === "asset" || effectiveKind === "liability" ? (
            <div className="mt-2">
              <label className="form-label" htmlFor="account-statement-class">
                التصنيف في القوائم
              </label>
              <select
                id="account-statement-class"
                className="form-select"
                value={statementClass}
                onChange={(e) => setStatementClass(e.target.value)}
              >
                <option value="">— تصنيف تلقائي —</option>
                {effectiveKind === "asset" ? (
                  <>
                    <option value="CURRENT_ASSET">أصول متداولة</option>
                    <option value="NON_CURRENT_ASSET">أصول غير متداولة</option>
                  </>
                ) : (
                  <>
                    <option value="CURRENT_LIABILITY">خصوم متداولة</option>
                    <option value="NON_CURRENT_LIABILITY">خصوم طويلة الأجل</option>
                  </>
                )}
              </select>
              {editing?.statement_class_estimated ? (
                <small className="muted">
                  التصنيف الحالي مستنتج من اسم الحساب — اختيارك هنا يثبّته ويمسح علامة «تقديري».
                </small>
              ) : null}
            </div>
          ) : null}
          {treasuryRoot ? (
            <small className="muted">
              سيُنشأ له سجل {treasuryRoot === "1010" ? "بنك" : "خزينة"} تلقائيًا ويظهر في شاشة الخزينة والبنوك ومطابقة البنك.
            </small>
          ) : null}
        </div>
        {editing ? (
          <div className="col-md-3 d-flex align-items-end">
            <div className="form-check">
              <input
                id="account-active"
                className="form-check-input"
                type="checkbox"
                checked={isActive}
                onChange={(e) => setIsActive(e.target.checked)}
              />
              <label className="form-check-label" htmlFor="account-active">نشط</label>
            </div>
          </div>
        ) : null}
      </div>
      <div className="mt-3 d-flex gap-2 align-items-center">
        <Button variant="primary" type="button" disabled={saving} onClick={() => void submit()}>
          {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "إضافة الحساب"}
        </Button>
        <Button variant="outline-secondary" type="button" onClick={onClose}>
          إلغاء
        </Button>
        {error ? <span className="text-danger">{error}</span> : null}
      </div>
    </div>
  );
}

/** دليل الحسابات — شجرة حقيقية: فتح/طي، مسار كامل، وإضافة فرعي من الشاشة. */
export default function ChartOfAccountsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm } = usePermissions();
  // فلتر جاهز من رابط البحث العام (Ctrl+K).
  const [query, setQuery] = useState(() => searchParam());
  const [kind, setKind] = useState("");
  // المطوي فقط هو ما يُخزَّن: الشجرة مفتوحة افتراضيًا على كل مستوياتها.
  const [collapsed, setCollapsed] = useState<Set<number>>(new Set());
  const [form, setForm] = useState<FormMode | null>(null);
  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  // ربط حسابات النقل يخص الشركات اللي نشاطها نقل بضائع: البطاقة
  // كانت تظهر لكل شركة (حتى التجارة) فتبدأ الشاشة ببلوك لا يخصها.
  const modules = useLoad<{ code: string; is_active: boolean }[]>(
    () => apiGet<{ code: string; is_active: boolean }[]>(`/modules/available/?company=${companyId}`),
    [companyId],
  );
  const hasLogistics =
    modules.error != null ||
    (modules.data ?? []).some((m) => m.code === "logistics" && m.is_active);
  // عمود «مربوط بفئة» (قراءة فقط): أي فئة أصول أو تصنيف منتجات يربط
  // هذا الحساب وبأي دور — العلاقة كانت مخفية في شاشة الفئات وحدها.
  const categoryLinks = useLoad<Record<number, { label: string; to: string }[]>>(async () => {
    const [assetCats, productCats] = await Promise.all([
      apiGet<Record<string, unknown>[]>(`/assets/categories/?company=${companyId}`).catch(() => []),
      apiGet<Record<string, unknown>[]>(`/retail/categories/?company=${companyId}`).catch(() => []),
    ]);
    const map: Record<number, { label: string; to: string }[]> = {};
    const add = (accountId: unknown, label: string, to: string) => {
      if (typeof accountId !== "number") return;
      (map[accountId] ??= []).push({ label, to });
    };
    const ASSET_ROLES: [string, string][] = [
      ["asset_account", "حساب الأصل"],
      ["accumulated_depreciation_account", "مجمع الإهلاك"],
      ["depreciation_expense_account", "مصروف الإهلاك"],
      ["disposal_gain_account", "أرباح الاستبعاد"],
      ["disposal_loss_account", "خسائر الاستبعاد"],
    ];
    const PRODUCT_ROLES: [string, string][] = [
      ["inventory_account", "حساب المخزون"],
      ["cogs_account", "تكلفة المبيعات"],
      ["revenue_account", "حساب الإيراد"],
    ];
    for (const cat of assetCats ?? []) {
      for (const [field, role] of ASSET_ROLES) {
        add(cat[field], `فئة أصول «${String(cat.name_ar ?? "")}» — ${role}`, "/assets/register");
      }
    }
    for (const cat of productCats ?? []) {
      for (const [field, role] of PRODUCT_ROLES) {
        add(cat[field], `تصنيف «${String(cat.name ?? "")}» — ${role}`, "/retail/products");
      }
    }
    return map;
  }, [companyId]);

  const settings = useLoad<AccountSettings>(
    () => apiGet<AccountSettings>(`/accounting/account-settings/?company=${companyId}`),
    [companyId],
  );
  const [links, setLinks] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState("");
  const [saveError, setSaveError] = useState("");
  const linkValue = (key: string) => links[key] ?? String(settings.data?.[key as keyof AccountSettings] ?? "");
  // ربط الحسابات إعداد على مستوى الشركة كلها: الخادم يطلبه بـaccounting:edit
  // (+ مدير على مستوى الشركة)، فلا تعرض الشاشة حقولًا يرفضها.
  const canEditSettings = hasPerm("accounting:edit") && hasPerm("core:branch_all");
  const canCreate = hasPerm("accounting:create");
  const canEdit = hasPerm("accounting:edit");
  const saveLinks = async () => {
    setSaved("");
    setSaveError("");
    try {
      const body: Record<string, number | null> = {};
      for (const field of LINK_FIELDS) {
        const value = links[field.key];
        if (value !== undefined) body[field.key] = value === "" ? null : Number(value);
      }
      await apiPatch("/accounting/account-settings/", body);
      settings.setData(await apiGet<AccountSettings>(`/accounting/account-settings/?company=${companyId}`));
      setLinks({});
      setSaved("تم حفظ الربط");
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "تعذّر حفظ الربط");
    }
  };

  const all = useMemo(() => accounts.data ?? [], [accounts.data]);
  const tree = useMemo(() => buildTree(all), [all]);
  // الحسابات اللي تصنيفها جه من تخمين الاسم (كلمات تمويل مثل «مرابحة»
  // أو «تمويل»). المستخدم مش هيعرف إن التصنيف تقديري إلا لو البرنامج
  // قاله، فيتعرضوا في قائمة تحتاج تأكيدًا.
  const estimated = useMemo(() => all.filter((a) => a.statement_class_estimated), [all]);

  const reload = async () => {
    accounts.setData(await apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`));
  };

  // البحث والفلتر يشتغلان على الشجرة: النتيجة تُظهر الحساب وأسلافه،
  // وتُفتح فروعه تلقائيًا حتى لا تبقى النتيجة مخفية تحت أب مطوي.
  const { visible, forcedOpen, total } = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const matched = all.filter(
      (a) =>
        (!kind || a.kind === kind) &&
        (!needle ||
          a.code.includes(needle) ||
          a.name_ar.toLowerCase().includes(needle) ||
          (a.name_en ?? "").toLowerCase().includes(needle)),
    );
    const filtered = Boolean(needle) || Boolean(kind);
    if (!filtered) {
      return { visible: null as Set<number> | null, forcedOpen: new Set<number>(), total: all.length };
    }
    const show = new Set<number>();
    const open = new Set<number>();
    for (const account of matched) {
      show.add(account.id);
      let parent = account.parent ? tree.byId.get(account.parent) : undefined;
      while (parent) {
        show.add(parent.id);
        open.add(parent.id);
        parent = parent.parent ? tree.byId.get(parent.parent) : undefined;
      }
    }
    return { visible: show, forcedOpen: open, total: all.length };
  }, [all, kind, query, tree]);

  const rows = useMemo(() => {
    const out: { account: Account; depth: number; hasChildren: boolean }[] = [];
    const walk = (nodes: TreeNode[]) => {
      for (const node of nodes) {
        if (visible && !visible.has(node.account.id)) continue;
        out.push({ account: node.account, depth: node.depth, hasChildren: node.children.length > 0 });
        const open = forcedOpen.has(node.account.id) || !collapsed.has(node.account.id);
        if (open) walk(node.children);
      }
    };
    walk(tree.roots);
    return out;
  }, [tree, visible, forcedOpen, collapsed]);

  const parentIds = useMemo(() => {
    const ids: number[] = [];
    const walk = (nodes: TreeNode[]) => {
      for (const node of nodes) {
        if (node.children.length) ids.push(node.account.id);
        walk(node.children);
      }
    };
    walk(tree.roots);
    return ids;
  }, [tree]);

  const toggle = (id: number) => {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  return (
    <div>
      <PageHeader title="دليل الحسابات" subtitle="شجرة الحسابات: افتح الفرع لترى حساباته الفرعية، وأضف فرعًا جديدًا تحت أي حساب" />
      {estimated.length > 0 && (
        <Card title={`تصنيف تقديري — أكّده (${estimated.length})`}>
          <p className="muted">
            تصنيف الحسابات دي (متداول/غير متداول) مستنتج من اسمها، مش من كود ولا من اختيارك. كلمات التمويل زي «مرابحة»
            و«تسهيلات» و«تمويل» ممكن تكون قصيرة الأجل، فافتح الحساب وأكّد تصنيفه.
          </p>
          <div className="list-group">
            {estimated.map((a) => (
              <div key={a.id} className="list-group-item d-flex justify-content-between align-items-center gap-2">
                <span>
                  <strong>{a.code}</strong> — {a.name_ar}{" "}
                  <StatusBadge tone="amber">تقديري</StatusBadge>
                </span>
                <Button variant="outline-secondary" size="sm" type="button" onClick={() => setForm({ kind: "edit", account: a })}>
                  افتح الحساب
                </Button>
              </div>
            ))}
          </div>
        </Card>
      )}
      {hasLogistics && (
      <Card title="ربط الحسابات المحاسبية">
        <p className="muted">
          عمليات النقل تعترف بالإيراد عند التسليم: اربط حساب الإيراد غير المفوتر وحساب الذمم غير المفوترة وحساب تكلفة
          النقل. بدون الربط يرفض النظام تسليم البوليصة برسالة تسمّي الحساب الناقص، ولا يُنشأ أي حساب تلقائيًا.
        </p>
        {settings.loading ? (
          <Loading />
        ) : settings.error ? (
          <ErrorBox message={settings.error} />
        ) : (
          <div className="row g-2">
            {LINK_FIELDS.map((field) => (
              <div className="col-md-4" key={field.key}>
                <label className="form-label" htmlFor={`link-${field.key}`}>{field.label}</label>
                <select
                  id={`link-${field.key}`}
                  className="form-select"
                  value={linkValue(field.key)}
                  disabled={!canEditSettings}
                  onChange={(e) => setLinks({ ...links, [field.key]: e.target.value })}
                >
                  <option value="">— غير مربوط —</option>
                  {all
                    .filter((a) => a.kind === field.kind)
                    .map((a) => (
                      <option key={a.id} value={a.id}>{a.code} — {a.name_ar}</option>
                    ))}
                </select>
              </div>
            ))}
            <div className="col-12">
              <Button variant="primary" type="button" disabled={!canEditSettings} onClick={() => void saveLinks()}>
                حفظ الربط
              </Button>
              {saved ? <span className="ms-2">{saved}</span> : null}
              {saveError ? <span className="ms-2 text-danger">{saveError}</span> : null}
            </div>
          </div>
        )}
      </Card>
      )}
      <Card title={`الحسابات (${rows.length} من ${total})`}>
        <div className="row g-2 mb-3 align-items-end">
          <div className="col-md-5">
            <label className="form-label" htmlFor="accounts-search">بحث بالكود أو الاسم</label>
            <input
              id="accounts-search"
              className="form-control"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="مثال: 1200 أو مخزون"
            />
          </div>
          <div className="col-md-3">
            <label className="form-label" htmlFor="accounts-kind">النوع</label>
            <select
              id="accounts-kind"
              className="form-select"
              value={kind}
              onChange={(e) => setKind(e.target.value)}
            >
              <option value="">كل الأنواع</option>
              {KIND_OPTIONS.map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </div>
          <div className="col-md-4 d-flex gap-2 justify-content-md-end">
            <Button variant="outline-secondary" type="button" onClick={() => setCollapsed(new Set())}>
              توسيع الكل
            </Button>
            <Button variant="outline-secondary" type="button" onClick={() => setCollapsed(new Set(parentIds))}
            >
              طي الكل
            </Button>
            {canCreate ? (
              <Button variant="primary" type="button" onClick={() => setForm({ kind: "create", parentId: null })}>
                + حساب
              </Button>
            ) : null}
          </div>
        </div>
        {form ? (
          <AccountForm
            key={form.kind === "edit" ? `edit-${form.account.id}` : `create-${form.parentId ?? "root"}`}
            mode={form}
            accounts={all}
            companyId={companyId}
            onClose={() => setForm(null)}
            onSaved={reload}
          />
        ) : null}
        {accounts.loading ? (
          <Loading />
        ) : accounts.error ? (
          <ErrorBox message={accounts.error} />
        ) : rows.length === 0 ? (
          <EmptyState
            title={all.length === 0 ? "لا توجد حسابات بعد." : "لا توجد حسابات مطابقة."}
            description={
              all.length === 0
                ? "ابدأ بإضافة الحسابات الرئيسية من زر «+ حساب»."
                : "جرّب كودًا أو اسمًا آخر، أو امسح الفلاتر."
            }
            action={
              all.length === 0 ? undefined : (
                <Button
                  variant="outline-secondary"
                  type="button"
                  onClick={() => {
                    setQuery("");
                    setKind("");
                  }}
                >
                  مسح الفلاتر
                </Button>
              )
            }
          />
        ) : (
          <DataTable
            wrapClassName="page-height"
            rowClassName={({ hasChildren }) => (hasChildren ? "account-parent-row" : "account-leaf-row")}
            columns={[
              {
                key: "name_ar",
                header: "الحساب",
                emphasis: "name",
                render: ({ account: a, depth, hasChildren }) => {
                  const open = forcedOpen.has(a.id) || !collapsed.has(a.id);
                  return (
                    <span style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", paddingInlineStart: `${0.4 + depth * 1.1}rem` }}>
                      <Button
                        plain
                        type="button"
                        className={`tree-toggle${hasChildren ? "" : " is-leaf"}`}
                        aria-expanded={hasChildren ? open : undefined}
                        aria-label={hasChildren ? (open ? "طي الفروع" : "فتح الفروع") : undefined}
                        tabIndex={hasChildren ? 0 : -1}
                        onClick={() => hasChildren && toggle(a.id)}
                      >
                        {hasChildren ? (open ? "▾" : "▸") : "•"}
                      </Button>
                      {a.name_ar}
                    </span>
                  );
                },
              },
              {
                key: "code",
                header: "الكود",
                numeric: true,
                width: "6.5rem",
                render: ({ account: a }) => a.code,
              },

              {
                key: "nature",
                header: "طبيعة الحساب",
                width: "8.5rem",
                render: ({ hasChildren }) => (
                  <span
                    className={`badge account-node-badge ${hasChildren ? "is-parent" : "is-leaf"}`}
                    title={hasChildren ? "حساب أب: يجمع أبناءه ولا يُرحَّل عليه" : "حساب فرعي قابل للترحيل"}
                  >
                    {hasChildren ? "تجميعي" : "قابل للترحيل"}
                  </span>
                ),
              },
              {
                key: "kind",
                header: "النوع",
                width: "6rem",
                render: ({ account: a }) => KIND_LABELS[a.kind ?? ""] ?? a.kind ?? "—",
              },
              {
                key: "category",
                header: "مربوط بفئة",
                width: "7rem",
                render: ({ account: a }) =>
                  (categoryLinks.data?.[a.id] ?? []).length === 0 ? (
                    <span className="muted">—</span>
                  ) : (
                    (categoryLinks.data?.[a.id] ?? []).map((link) => (
                      <Link key={link.label} to={link.to} className="cell-sub" title={link.label}>
                        {link.label}
                      </Link>
                    ))
                  ),
              },
              {
                key: "is_active",
                header: "الحالة",
                width: "6.5rem",
                render: ({ account: a }) => (
                  <StatusBadge tone={a.is_active === false ? "grey" : "green"}>
                    {a.is_active === false ? "غير نشط" : "نشط"}
                  </StatusBadge>
                ),
              },
              {
                key: "actions",
                header: "إجراءات",
                width: "9.5rem",
                render: ({ account: a }) => (
                  <div className="d-flex gap-2">
                    {canCreate ? (
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        type="button"
                        onClick={() => setForm({ kind: "create", parentId: a.id })}
                      >
                        + فرعي
                      </Button>
                    ) : null}
                    {canEdit ? (
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        type="button"
                        onClick={() => setForm({ kind: "edit", account: a })}
                      >
                        تعديل
                      </Button>
                    ) : null}
                  </div>
                ),
              },
            ]}
            rows={rows}
              renderDetailRow={(row) => (
                <div className="report-detail-row">
                  <span><span className="muted">المسار: </span>{pathOf(row.account, tree.byId)}</span>
                </div>
              )}
            rowKey={({ account: a }) => a.id}
            searchable={false}
          />
        )}
      </Card>
    </div>
  );
}
