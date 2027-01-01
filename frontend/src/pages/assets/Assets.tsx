import { useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  assetsApi,
  companyIdOf,
  fmtMoney,
  type Account,
  type Asset,
  type AssetCategory,
  type Branch,
  type Partner,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import { AssetCategoryAccounts } from "../../components/CategoryAccountLinks";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { RowActions } from "../../components/RowActions";
import {
  IMPAIRMENT_REVERSAL_STATUS_LABELS,
  estimateChangesApi,
  impairmentReversalsApi,
} from "./api";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { EmptyState } from "../../components/EmptyState";
import { AttachmentsCard } from "../../components/Attachments";
import { TablePrintPreview } from "../../components/TablePrint";
import { SearchSelect } from "../../components/SearchSelect";
import { SectionTabPanel, SectionTabs } from "../../components/SectionTabs";
import { AssetsReportsTabs } from "./AssetsReportsTabs";
import { labelOfStatus } from "../../labels";

/** أقسام سجل الأصول: السجل · الفئات · بطاقة الأصل — بدل شاشة واحدة طويلة. */
const ASSET_TABS = [
  { key: "list", label: "الأصول" },
  { key: "categories", label: "فئات الأصول" },
  { key: "detail", label: "بطاقة الأصل" },
] as const;

type AssetTab = (typeof ASSET_TABS)[number]["key"];

function today(): string {
  return todayISO();
}

const STATUS_LABELS: Record<string, string> = {
  ACTIVE: "نشط",
  DISPOSED: "مستبعد",
};

/** حسابات الأصل الخمسة: الفئة تحدد الافتراضي، والأصل يقدر يتجاوزه.
 *  نفس أدوار السيرفر ونفس أسمائها — كل حقل يُرسل باسمه في الـpayload. */
const ASSET_ACCOUNT_ROLES: { field: string; label: string; kind: string }[] = [
  { field: "asset_account", label: "حساب الأصل", kind: "asset" },
  { field: "accumulated_depreciation_account", label: "مجمع الإهلاك", kind: "asset" },
  { field: "depreciation_expense_account", label: "مصروف الإهلاك", kind: "expense" },
  { field: "disposal_gain_account", label: "أرباح الاستبعاد", kind: "revenue" },
  { field: "disposal_loss_account", label: "خسائر الاستبعاد", kind: "expense" },
];

const ACCOUNT_KIND_LABEL: Record<string, string> = { asset: "أصل", expense: "مصروف", revenue: "إيراد" };

export default function RegisterPage() {
  const [journalFor, setJournalFor] = useState<number | null>(null);

  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const canCreate = hasPerm("assets:create");
  const canPost = hasPerm("assets:post");
  const canEdit = hasPerm("assets:edit");
  const canReverse = hasPerm("assets:reverse");
  const companyId = companyIdOf(user);
  // شاشتان: سجل الأصول، وإنشاء أصل في مسار مستقل.
  const isNew = Boolean(useMatch("/assets/register/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);
  const [saving, setSaving] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  // تاب السجل: القائمة مفتوحة افتراضيًا، وبطاقة الأصل تفتح عند طلب التفاصيل.
  const [assetTab, setAssetTab] = useState<AssetTab>("list");
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [filterStatus, setFilterStatus] = useState("");

  const [distinguisher, setDistinguisher] = useState("");
  const [branch, setBranch] = useState("");
  const [category, setCategory] = useState("");
  const [acqDate, setAcqDate] = useState(today());
  const [cost, setCost] = useState("");
  const [salvage, setSalvage] = useState("0");
  const [life, setLife] = useState("60");
  const [method, setMethod] = useState("STRAIGHT_LINE");
  const [decliningRate, setDecliningRate] = useState("200");
  const [totalUnits, setTotalUnits] = useState("");
  const [insuranceCompany, setInsuranceCompany] = useState("");
  const [insurancePolicy, setInsurancePolicy] = useState("");
  const [insuranceExpiry, setInsuranceExpiry] = useState("");
  // فئة أصل جديدة: POST /assets/categories/ كان بلا أي مدخل في الشاشة.
  // حسابات الأصل: ما يغيّره المستخدم فقط يُرسل، والباقي يرث الفئة على
  // السيرفر — إرسال القيمة الموروثة كان يعلّمها «مخصصة» بلا داعٍ فيتوقف
  // الأصل عن مزامنة الفئة لاحقًا.
  const [accountOverrides, setAccountOverrides] = useState<Record<string, string>>({});
  const [newCatCode, setNewCatCode] = useState("");
  const [newCatName, setNewCatName] = useState("");
  const [savingCategory, setSavingCategory] = useState(false);
  const [categoryError, setCategoryError] = useState<string | null>(null);
  const [location, setLocation] = useState("");
  const [custodian, setCustodian] = useState("");
  // مكوّنات الأصل وقت الإنشاء: الخادم يدعم إضافتها (/assets/components/)
  // وكانت الشاشة تعرض الاستبدال فقط، فلا سبيل لتعريف أصل بمكوناته من البداية.
  // تكلفة المكوّن تقسيم لتكلفة الأصل القائمة (الجزء الأساسي ينقص بها).
  const [componentRows, setComponentRows] = useState<
    { code: string; name_ar: string; cost: string; life: string }[]
  >([]);
  const componentRowsTotal = componentRows.reduce((sum, r) => sum + Number(r.cost || 0), 0);
  const addComponentRow = () =>
    setComponentRows((rows) => [...rows, { code: "", name_ar: "", cost: "", life: "60" }]);
  const updateComponentRow = (
    index: number,
    field: "code" | "name_ar" | "cost" | "life",
    value: string,
  ) =>
    setComponentRows((rows) => rows.map((row, i) => (i === index ? { ...row, [field]: value } : row)));
  const removeComponentRow = (index: number) =>
    setComponentRows((rows) => rows.filter((_, i) => i !== index));

  // اقتناء نقدي / فاتورة
  const [acqTreasury, setAcqTreasury] = useState("");
  const [acqSupplier, setAcqSupplier] = useState("");
  const [acqAmount, setAcqAmount] = useState("");
  const [acqTaxRate, setAcqTaxRate] = useState("");
  const [acqInvoiceDate, setAcqInvoiceDate] = useState(today());
  // معاينة فصل الضريبة قبل الترحيل: الشاشة ترسل الإجمالي ونسبته، والخادم
  // يفصل الصافي (تكلفة الأصل) والضريبة (مدين 2100). العرض هنا للتحقق
  // البصري فقط — لا يُرسل رقم محسوب هنا، بل الإجمالي والنسبة كما هما.
  const acqTaxRateNumber = Number(acqTaxRate);
  const acqAmountNumber = Number(acqAmount);
  const acqTaxSplit =
    acqTaxRateNumber > 0 && acqAmountNumber > 0
      ? (() => {
          const net = Math.round((acqAmountNumber / (1 + acqTaxRateNumber / 100)) * 100) / 100;
          return { net: net.toFixed(2), tax: (acqAmountNumber - net).toFixed(2) };
        })()
      : null;

  // انخفاض قيمة / إعادة تقييم / إنتاج
  const [impairAmount, setImpairAmount] = useState("");
  const [impairDate, setImpairDate] = useState(today());
  const [impairComponent, setImpairComponent] = useState("");
  const [recoverableValue, setRecoverableValue] = useState("");
  const [reversalDate, setReversalDate] = useState(today());
  const [reversalComponent, setReversalComponent] = useState("");
  const [reversalsReloadKey, setReversalsReloadKey] = useState(0);
  const [revalueAmount, setRevalueAmount] = useState("");
  const [revalueDate, setRevalueDate] = useState(today());
  const [revalueComponent, setRevalueComponent] = useState("");
  const [prodUnits, setProdUnits] = useState("");
  const [prodDate, setProdDate] = useState(today());
  // الإنتاج يُسجَّل على الجزء الأساسي أو على مكوّن بعينه، ومعه ملاحظة الوردية.
  const [prodComponent, setProdComponent] = useState("");
  const [prodNotes, setProdNotes] = useState("");
  const [estimateDate, setEstimateDate] = useState(today());
  const [estimateReason, setEstimateReason] = useState("");
  const [estimateComponent, setEstimateComponent] = useState("");
  const [estimateSalvage, setEstimateSalvage] = useState("");
  const [estimateRemainingLife, setEstimateRemainingLife] = useState("");
  const [estimateRate, setEstimateRate] = useState("");
  const [estimateRemainingUnits, setEstimateRemainingUnits] = useState("");
  const [estimatesReloadKey, setEstimatesReloadKey] = useState(0);

  // استبعاد / استبدال
  const [disposalDate, setDisposalDate] = useState(today());
  const [proceeds, setProceeds] = useState("0");
  const [disposalTreasury, setDisposalTreasury] = useState("");
  const [oldComponent, setOldComponent] = useState("");
  const [newCode, setNewCode] = useState("");
  const [newName, setNewName] = useState("");
  const [newCost, setNewCost] = useState("");
  const [newLife, setNewLife] = useState("60");
  const [purchaseSource, setPurchaseSource] = useState("CASH");
  const [replaceTreasury, setReplaceTreasury] = useState("");
  const [replaceSupplier, setReplaceSupplier] = useState("");
  const [isWarranty, setIsWarranty] = useState(false);
  const [valuation, setValuation] = useState("");

  const assetsQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId ?? 0));
    if (filterStatus) q.set("status", filterStatus);
    if (debouncedSearch) q.set("search", debouncedSearch);
    return `/assets/assets/?${q.toString()}`;
  };
  const assets = useLoad<Asset[]>(
    () => apiGet<Asset[]>(assetsQuery()),
    [companyId, filterStatus, debouncedSearch],
  );
  const categories = useLoad<AssetCategory[]>(
    () => assetsApi.categories.list(companyId ?? 0),
    [companyId],
  );

  // شجرة التصنيفات: الجذور أولًا ثم الأبناء بالكود، والعمق لكل عقدة —
  // الفئة اللي ليها فروع تجميع فقط، فبتظهر معطّلة في المنتقي.
  const categoryTree = useMemo(() => {
    const list = categories.data ?? [];
    const byParent = new Map<number | null, AssetCategory[]>();
    for (const c of list) {
      const key = c.parent ?? null;
      const bucket = byParent.get(key) ?? [];
      bucket.push(c);
      byParent.set(key, bucket);
    }
    const rows: { category: AssetCategory; level: number; hasChildren: boolean }[] = [];
    const walk = (parent: number | null, level: number) => {
      const children = (byParent.get(parent) ?? [])
        .slice()
        .sort((a, b) => a.code.localeCompare(b.code, "ar", { numeric: true }));
      for (const child of children) {
        const hasChildren = (byParent.get(child.id) ?? []).length > 0;
        rows.push({ category: child, level, hasChildren });
        if (level < 10) walk(child.id, level + 1);
      }
    };
    walk(null, 0);
    const seen = new Set(rows.map((row) => row.category.id));
    for (const c of list) {
      if (!seen.has(c.id)) rows.push({ category: c, level: 0, hasChildren: false });
    }
    return rows;
  }, [categories.data]);

  const selectedCategory = useMemo(
    () => (categories.data ?? []).find((c) => String(c.id) === category),
    [categories.data, category],
  );
  // دليل حسابات الشركة وحدها: اختيار حساب من دليل شركة أخرى يرفضه
  // السيرفر («تابع لشركة أخرى»)، فلا معنى لعرضه في المنتقي.
  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  // حساب الفئة الفعلي للحقل: المباشر، أو الموروث من فئة أعلى.
  const categoryAccountId = (field: string): number | null => {
    const cat = selectedCategory;
    if (!cat) return null;
    const direct = (cat as unknown as Record<string, number | null | undefined>)[field];
    if (direct) return direct;
    return cat.inherited_accounts?.[field]?.account ?? null;
  };
  const accountName = (id: number | null | undefined): string => {
    const found = (accounts.data ?? []).find((a) => a.id === id);
    return found ? `${found.code} ${found.name_ar}` : "";
  };

  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const treasuryAccounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );
  const suppliers = useLoad<Partner[]>(
    () => apiGet<Partner[]>(`/partners/suppliers/?company=${companyId}`),
    [companyId],
  );
  const schedule = useLoad(
    () =>
      selectedId != null
        ? assetsApi.assets.schedule(selectedId)
        : Promise.resolve(null),
    [selectedId],
  );
  const impairmentReversals = useLoad(
    () =>
      selectedId != null && companyId
        ? impairmentReversalsApi.list(companyId, selectedId)
        : Promise.resolve([]),
    [selectedId, companyId, reversalsReloadKey],
  );

  const estimateChanges = useLoad(
    () =>
      selectedId != null
        ? estimateChangesApi.list(selectedId)
        : Promise.resolve([]),
    [selectedId, estimatesReloadKey],
  );

  // تعديل بيانات الأصل التعريفية (اسم/موقع/عهدة/وصف) — كان الخادم يدعمه
  // بلا أي واجهة، فلا سبيل لتصحيح اسم أو موقع بعد الإنشاء.
  const [editAsset, setEditAsset] = useState<Asset | null>(null);
  const [editForm, setEditForm] = useState({ name_ar: "", location: "", custodian: "", description: "" });
  const [editAccounts, setEditAccounts] = useState<Record<string, string>>({});
  const [editError, setEditError] = useState<string | null>(null);
  const [editSaving, setEditSaving] = useState(false);
  const startEdit = (a: Asset) => {
    setEditAsset(a);
    setEditForm({
      name_ar: a.name_ar ?? "",
      location: a.location ?? "",
      custodian: a.custodian ?? "",
      description: a.description ?? "",
    });
    setEditAccounts(
      Object.fromEntries(
        ASSET_ACCOUNT_ROLES.map((role) => {
          const value = (a as unknown as Record<string, number | null | undefined>)[role.field];
          return [role.field, value ? String(value) : ""];
        }),
      ),
    );
    setEditError(null);
  };
  const saveEdit = async (e: FormEvent) => {
    e.preventDefault();
    if (!editAsset) return;
    if (!editForm.name_ar.trim()) {
      setEditError("اسم الأصل مطلوب.");
      return;
    }
    setEditSaving(true);
    setEditError(null);
    // الحسابات المقفولة بعد الاقتناء لا تُرسل أصلًا: السيرفر يرفضها،
    // وتصحيحها بقيد تسوية لا بتعديل البطاقة.
    const accountChanges = editAsset.is_acquired
      ? {}
      : Object.fromEntries(
          ASSET_ACCOUNT_ROLES.filter((role) => {
            const current = (editAsset as unknown as Record<string, number | null | undefined>)[role.field];
            return (current ? String(current) : "") !== (editAccounts[role.field] ?? "");
          }).map((role) => [role.field, editAccounts[role.field] ? Number(editAccounts[role.field]) : null]),
        );
    try {
      await assetsApi.assets.update(editAsset.id, {
        name_ar: editForm.name_ar.trim(),
        location: editForm.location.trim(),
        custodian: editForm.custodian.trim(),
        description: editForm.description.trim(),
        ...accountChanges,
      });
      setEditAsset(null);
      await refresh();
    } catch (err) {
      setEditError(err instanceof Error ? err.message : "تعذّر حفظ تعديل الأصل.");
    } finally {
      setEditSaving(false);
    }
  };

  const refresh = async () => {
    assets.setData(await apiGet<Asset[]>(assetsQuery()));
  };

  const selected = (assets.data ?? []).find((a) => a.id === selectedId) ?? null;

  // إضافة فئة أصل من نفس الشاشة (كان الـ API بلا مدخل في الواجهة).
  const addCategory = async () => {
    setCategoryError(null);
    setSavingCategory(true);
    try {
      const created = await apiPost<AssetCategory>("/assets/categories/", {
        code: newCatCode.trim(),
        name_ar: newCatName.trim(),
      });
      categories.setData([...(categories.data ?? []), created]);
      setNewCatCode("");
      setNewCatName("");
      setSuccess("تمت إضافة فئة الأصل");
    } catch (err) {
      setCategoryError(err instanceof Error ? err.message : "تعذّر إضافة الفئة");
    } finally {
      setSavingCategory(false);
    }
  };

  const submitAsset = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (Number(salvage || "0") > Number(cost || "0")) {
      setFormError("القيمة التخريدية لا تكون أكبر من تكلفة الأصل.");
      return;
    }
    // سطر مكوّن ببعض البيانات فقط لا يُحفظ صامتًا: إما يُكمل أو يُحذف.
    const filled = componentRows.filter(
      (r) => r.code.trim() || r.name_ar.trim() || r.cost.trim(),
    );
    const incomplete = filled.find(
      (r) =>
        !r.code.trim() ||
        !r.name_ar.trim() ||
        !(Number(r.cost) > 0) ||
        !(Number(r.life) > 0),
    );
    if (incomplete) {
      setFormError("أكمل كل مكوّن: الكود والاسم والتكلفة والعمر بالأشهر (أو احذف السطر).");
      return;
    }
    // المكوّنات جزء من تكلفة الأصل لا زيادة عليها: مجموعها لا يتجاوزها.
    const componentsTotal = filled.reduce((sum, r) => sum + Number(r.cost), 0);
    if (componentsTotal > Number(cost || "0")) {
      setFormError(
        `مجموع تكلفة المكونات (${fmtMoney(componentsTotal)}) أكبر من تكلفة الأصل — المكونات تقسيم للتكلفة القائمة لا تكلفة إضافية.`,
      );
      return;
    }
    setFormError(null);
    setSaving(true);
    try {
      const created = await assetsApi.assets.create({
        company: companyId,
        branch: Number(branch),
        category: Number(category),
        // الاسم مولّد في السيرفر من مسار الفئة + الكود + التمييز.
        distinguisher: distinguisher.trim(),
        acquisition_date: acqDate,
        original_cost: Number(cost),
        salvage_value: Number(salvage || "0"),
        useful_life_months: Number(life),
        depreciation_method: method,
        declining_rate: method === "DECLINING_BALANCE" ? Number(decliningRate || "200") : undefined,
        // null صريح كان يرفضه السيرفر 400 على أصل القسط الثابت/المتناقص
        // (الحقل null=False في الموديل) — الغياب يستخدم default الصفر.
        total_units: method === "UNITS_OF_PRODUCTION" && totalUnits ? Number(totalUnits) : undefined,
        insurance_company: insuranceCompany || "",
        insurance_policy_no: insurancePolicy || "",
        insurance_expiry: insuranceExpiry || null,
        location,
        custodian,
        // الحسابات المخصصة فقط: الباقي يرثه السيرفر من الفئة. إرسال
        // الموروث كان يعلّم الأصل «حسابات مخصصة» فيتوقف عن مزامنة الفئة.
        ...Object.fromEntries(
          Object.entries(accountOverrides)
            .filter(([, value]) => Boolean(value))
            .map(([field, value]) => [field, Number(value)]),
        ),
        // المكوّنات تُنشأ مع الأصل في الطلب نفسه (`components_data`)، لا
        // بطلبات تالية على معرّفه: الخادم يتحقق من مجموعها، يقتطعها من
        // الجزء الأساسي، ويكتبها في المعاملة نفسها — فأصل بمكوّنات ناقصة
        // لا يوجد إطلاقًا (الطلب كله ينجح أو يُرفض برسالة تسمّي السبب).
        ...(filled.length > 0
          ? {
              components_data: filled.map((row) => ({
                code: row.code.trim(),
                name_ar: row.name_ar.trim(),
                original_cost: Number(row.cost),
                useful_life_months: Number(row.life),
              })),
            }
          : {}),
      });
      setSuccess(
        filled.length === 0
          ? `أُنشئ الأصل ${created.code} — سجّل اقتناءه من بطاقته أدناه.`
          : `أُنشئ الأصل ${created.code} بـ${filled.length} مكوّنًا — سجّل اقتناءه من بطاقته أدناه.`,
      );
      setDistinguisher("");
      setAccountOverrides({});
      setCost("");
      setLocation("");
      setCustodian("");
      setComponentRows([]);
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للسجل.
      navigate("/assets/register");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الأصل");
    } finally {
      setSaving(false);
    }
  };

  const runAction = async (
    fn: () => Promise<unknown>,
    okMsg: string,
  ) => {
    setActionError(null);
    setSuccess(null);
    try {
      await fn();
      setSuccess(okMsg);
      setReversalsReloadKey((k) => k + 1);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "أصل ثابت جديد" : "سجل الأصول الثابتة"}
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للسجل تلقائيًا"
            : "الأصول ومكوناتها، الاقتناء نقدًا من أي حساب خزينة أو بنك أو بفاتورة مورّد، والاستبعاد والاستبدال"
        }
      />

      <div className="no-print" style={{ marginBottom: "0.75rem" }}>
        <button
          type="button"
          className="btn btn-outline-secondary"
          onClick={() => {
            // الورقة تُنسخ من الشاشة: نفتح تاب السجل أولًا فلا تُطبع شاشة فارغة.
            setAssetTab("list");
            setShowPrint(true);
          }}
        >
          طباعة / PDF
        </button>
      </div>
      <div ref={printRef}>      {success && <div className="alert alert-success">{success}</div>}

      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/assets/register">← رجوع للسجل</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات الأصل">
          <ErrorBox message={formError} />
          <form onSubmit={submitAsset} className="form-grid">
            <label>
              اسم الأصل (مولّد من الشجرة)
              <output className="form-control" aria-live="polite">
                {selectedCategory?.path_label ?? "— اختر الفئة —"}
                {" — كود تلقائي"}
                {distinguisher.trim() ? ` — ${distinguisher.trim()}` : ""}
              </output>
            </label>
            <label>
              التمييز (لوحة/سيريال) — اختياري
              <input value={distinguisher} onChange={(e) => setDistinguisher(e.target.value)} />
            </label>
            <label>
              الفرع
              <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                <option value="">— اختر —</option>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={b.id}>{b.name}</option>
                ))}
              </select>
            </label>
            <label>
              الفئة (من شجرة التصنيفات)
              <select value={category} onChange={(e) => setCategory(e.target.value)} required>
                <option value="">— اختر —</option>
                {categoryTree.map((node) => (
                  <option key={node.category.id} value={node.category.id} disabled={node.hasChildren}>
                    {`${"\u00A0\u00A0".repeat(node.level)}${node.category.name_ar}`}
                    {node.hasChildren ? " (فئة أعلى)" : ""}
                  </option>
                ))}
              </select>
            </label>
            <div style={{ gridColumn: "1 / -1" }}>
              <h3>حسابات الأصل</h3>
              <p className="muted" style={{ marginTop: 0 }}>
                الفئة تحدد الحسابات والأصل يرثها. غيّر اللي تحبه هنا فيُسجَّل على الأصل نفسه ويصير «مخصص»؛
                ولو تركته «من الفئة» بيتابع الفئة لو اتغيّرت بعد كده.
              </p>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(13rem, 1fr))",
                  gap: "0.5rem 0.75rem",
                }}
              >
                {ASSET_ACCOUNT_ROLES.map((role) => {
                  const inherited = categoryAccountId(role.field);
                  const custom = Boolean(accountOverrides[role.field]);
                  return (
                    <label className="field" key={role.field} title={`${role.label} — ${ACCOUNT_KIND_LABEL[role.kind]}`}>
                      <span>
                        {role.label}{" "}
                        <em className="cell-sub" data-account-source={custom ? "manual" : "category"}>
                          {custom ? "مخصص" : inherited ? "من الفئة" : "غير مربوط في الفئة"}
                        </em>
                      </span>
                      <SearchSelect
                        bare
                        dataTestId={`asset-account-${role.field}`}
                        ariaLabel={role.label}
                        value={accountOverrides[role.field] ?? (inherited ? String(inherited) : "")}
                        onChange={(v) =>
                          setAccountOverrides((current) => {
                            const next = { ...current };
                            if (v) next[role.field] = v;
                            else delete next[role.field];
                            return next;
                          })
                        }
                        emptyLabel={inherited ? `من الفئة — ${accountName(inherited)}` : "— غير مربوط —"}
                        placeholder="كود الحساب أو اسمه"
                        options={(accounts.data ?? [])
                          .filter((account) => !role.kind || account.kind === role.kind)
                          .map((account) => ({
                            value: String(account.id),
                            label: account.name_ar,
                            code: account.code,
                          }))}
                      />
                    </label>
                  );
                })}
              </div>
            </div>
            <label>
              تاريخ الاقتناء
              <DateInput value={acqDate} onChange={setAcqDate} required />
            </label>
            <label>
              التكلفة الأصلية
              <input type="number" min="0" step="0.01" value={cost} onChange={(e) => setCost(e.target.value)} required />
            </label>
            <label>
              القيمة التخريدية
              <input type="number" min="0" step="0.01" value={salvage} onChange={(e) => setSalvage(e.target.value)} />
            </label>
            <label>
              العمر الإنتاجي (شهر)
              <input type="number" min="1" value={life} onChange={(e) => setLife(e.target.value)} required />
            </label>
            <label>
              طريقة الإهلاك
              <select value={method} onChange={(e) => setMethod(e.target.value)}>
                <option value="STRAIGHT_LINE">قسط ثابت</option>
                <option value="DECLINING_BALANCE">متناقص</option>
                <option value="UNITS_OF_PRODUCTION">وحدات الإنتاج</option>
              </select>
            </label>
            {method === "DECLINING_BALANCE" && (
              <label>
                نسبة المتناقص % (200 = ضعف القسط الثابت)
                <input type="number" min="1" max="1000" value={decliningRate} onChange={(e) => setDecliningRate(e.target.value)} />
              </label>
            )}
            {method === "UNITS_OF_PRODUCTION" && (
              <label>
                إجمالي الوحدات المتوقعة
                <input type="number" min="1" step="0.01" value={totalUnits} onChange={(e) => setTotalUnits(e.target.value)} placeholder="مثال: 100000 كم" />
              </label>
            )}
            <label>
              شركة التأمين
              <input value={insuranceCompany} onChange={(e) => setInsuranceCompany(e.target.value)} />
            </label>
            <label>
              رقم وثيقة التأمين
              <input value={insurancePolicy} onChange={(e) => setInsurancePolicy(e.target.value)} />
            </label>
            <label>
              انتهاء التأمين
              <DateInput value={insuranceExpiry} onChange={setInsuranceExpiry} />
            </label>
            <label>
              الموقع
              <input value={location} onChange={(e) => setLocation(e.target.value)} />
            </label>
            <label>
              العهدة / المسؤول
              <input value={custodian} onChange={(e) => setCustodian(e.target.value)} />
            </label>
            <div style={{ gridColumn: "1 / -1" }}>
              <h3>مكوّنات الأصل (اختياري)</h3>
              <p className="muted" style={{ marginTop: 0 }}>
                المكوّن جزء من تكلفة الأصل: مجموع تكاليفه يُقتطع من الجزء الأساسي،
                فالتكلفة الإجمالية تبقى كما كتبتها. عرّف هنا الأجزاء الكبيرة التي
                تُهلَك أو تُستبدل منفصلة (محرك، صندوق، مكيّف).
              </p>
              {componentRows.length > 0 && (
                <div className="table-wrap">
                  <table className="table table--dense">
                    <thead>
                      <tr>
                        <th>الكود</th>
                        <th>الاسم</th>
                        <th>التكلفة</th>
                        <th>العمر (شهر)</th>
                        <th></th>
                      </tr>
                    </thead>
                    <tbody>
                      {componentRows.map((row, i) => (
                        <tr key={i}>
                          <td>
                            <input
                              aria-label={`كود المكوّن ${i + 1}`}
                              value={row.code}
                              onChange={(e) => updateComponentRow(i, "code", e.target.value)}
                            />
                          </td>
                          <td>
                            <input
                              aria-label={`اسم المكوّن ${i + 1}`}
                              value={row.name_ar}
                              onChange={(e) => updateComponentRow(i, "name_ar", e.target.value)}
                            />
                          </td>
                          <td>
                            <input
                              aria-label={`تكلفة المكوّن ${i + 1}`}
                              type="number"
                              min="0"
                              step="0.01"
                              value={row.cost}
                              onChange={(e) => updateComponentRow(i, "cost", e.target.value)}
                            />
                          </td>
                          <td>
                            <input
                              aria-label={`عمر المكوّن ${i + 1}`}
                              type="number"
                              min="1"
                              value={row.life}
                              onChange={(e) => updateComponentRow(i, "life", e.target.value)}
                            />
                          </td>
                          <td>
                            <Button variant="outline-danger" size="sm" type="button" onClick={() => removeComponentRow(i)}>
                              حذف
                            </Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <Button variant="outline-primary" type="button" onClick={addComponentRow}>
                + إضافة مكوّن
              </Button>
              {componentRows.length > 0 && (
                <p className="muted">
                  الموزّع على المكونات: {fmtMoney(componentRowsTotal)} —{" "}
                  {Number(cost || 0) - componentRowsTotal < 0 ? (
                    // الزيادة تُقال صريحة: «الباقي (٥٠٠٫٠٠)» قوسان يقرأهما
                    // المستخدم ٥٠٠ موجبة وهي سالب.
                    <span style={{ color: "var(--danger)" }}>
                      المكونات تزيد {fmtMoney(componentRowsTotal - Number(cost || 0))} عن تكلفة الأصل
                    </span>
                  ) : (
                    <>الباقي للجزء الأساسي: {fmtMoney(Number(cost || 0) - componentRowsTotal)}</>
                  )}
                </p>
              )}
            </div>
            <Button variant="primary" type="submit" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : "إنشاء الأصل"}
            </Button>
            <Link className="btn btn-outline-secondary" to="/assets/register">رجوع للسجل</Link>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <SectionTabs
        tabs={ASSET_TABS}
        active={assetTab}
        onChange={setAssetTab}
        idPrefix="asset-register"
        ariaLabel="أقسام سجل الأصول"
      />
      <SectionTabPanel tab="categories" active={assetTab === "categories"} idPrefix="asset-register">
      <Card title="فئات الأصول">
        <p style={{ marginBottom: "0.5rem" }}>
          فئة الأصل تحدّد حسابات الأصل والإهلاك. الفئات الحالية:{" "}
          {(categories.data ?? []).map((c) => c.name_ar).join("، ") || "—"}
        </p>
        <ErrorBox message={categoryError} />
        {canCreate && (
          <div className="form-grid">
            <label>
              كود الفئة *
              <input value={newCatCode} onChange={(e) => setNewCatCode(e.target.value)} />
            </label>
            <label>
              اسم الفئة *
              <input value={newCatName} onChange={(e) => setNewCatName(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button
                variant="primary"
                type="button"
                disabled={savingCategory || !newCatCode.trim() || !newCatName.trim()}
                onClick={() => void addCategory()}
              >
                {savingCategory ? "جارٍ الحفظ…" : "+ إضافة فئة"}
              </Button>
            </div>
          </div>
        )}
      </Card>

      <Card title="فئات الأصول وحساباتها">
        {/* الربط على مستوى الفئة: الأصل الجديد يرث حسابات فئته، وتغييرها يُزامن أصولها. */}
        <AssetCategoryAccounts companyId={companyId} canEdit={canEdit} />
      </Card>
      </SectionTabPanel>
      <SectionTabPanel tab="list" active={assetTab === "list"} idPrefix="asset-register">
      <Card title="الأصول">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/assets/register/new">+ أصل جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بالكود أو اسم الأصل…"
          statusOptions={Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label }))}
          status={filterStatus}
          onStatusChange={setFilterStatus}
          count={(assets.data ?? []).length}
          onClear={() => {
            setSearch("");
            setFilterStatus("");
          }}
        />
        {assets.loading ? (
          <Loading />
        ) : assets.error ? (
          <ErrorBox message={assets.error} />
        ) : (assets.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد أصول بعد — اضغط «+ أصل جديد» لإنشاء أول أصل." />
        ) : (
          <DataTable
            columns={[
              { key: "c1", header: "الكود", render: (a) => a.code },
              { key: "c2", header: "الاسم", text: true, render: (a) => a.name_ar },
              { key: "c3", header: "الفئة", text: true, render: (a) => a.category_name },
              {
                key: "c6",
                header: "القيمة الدفترية",
                numeric: true,
                render: (a) => fmtMoney(a.net_book_value),
              },
              { key: "c9", header: "الحالة", render: (a) => labelOfStatus(STATUS_LABELS, a.status) },
              {
                key: "actions",
                header: "إجراءات",
                // زرّان ظاهران كانا يخرجان الجدول عن الحاوية عند 1024؛ بقوا في «…»
                render: (a) => (
                  <RowActions compact menuOnly>
                    <Button variant="outline-primary" size="sm" type="button" onClick={() => {
                        setSelectedId(a.id);
                        setAssetTab("detail");
                      }}
                    >
                      التفاصيل
                    </Button>
                    {canEdit && (
                      <Button variant="outline-secondary" size="sm" type="button" onClick={() => startEdit(a)}>
                        تعديل
                      </Button>
                    )}
                  </RowActions>
                ),
              },
            ]}
            rows={assets.data ?? []}
            rowKey={(a) => a.id}
            rowClassName={(a) => selectedId === a.id ? "row-selected" : ""}
            tableClassName="table--mobile-cards"
          />
        )}
      </Card>

      {editAsset && canEdit && (
        <Card title={`تعديل الأصل ${editAsset.code}`}>
          <form className="form-grid" onSubmit={saveEdit}>
            <label className="field">
              <span>اسم الأصل *</span>
              <input value={editForm.name_ar} onChange={(e) => setEditForm({ ...editForm, name_ar: e.target.value })} required />
            </label>
            <label className="field">
              <span>الموقع</span>
              <input value={editForm.location} onChange={(e) => setEditForm({ ...editForm, location: e.target.value })} />
            </label>
            <label className="field">
              <span>العهدة (المسؤول)</span>
              <input value={editForm.custodian} onChange={(e) => setEditForm({ ...editForm, custodian: e.target.value })} />
            </label>
            <label className="field">
              <span>الوصف</span>
              <input value={editForm.description} onChange={(e) => setEditForm({ ...editForm, description: e.target.value })} />
            </label>
            <div style={{ gridColumn: "1 / -1" }}>
              <h3>حسابات الأصل</h3>
              <p className="muted" style={{ marginTop: 0 }}>
                {editAsset.is_acquired
                  ? "الحسابات مقفولة بعد الاقتناء — القيد مرحّل بالفعل؛ صحّح بقيد تسوية."
                  : editAsset.accounts_source === "MANUAL"
                    ? "حسابات مخصصة على الأصل: لا تتبع الفئة."
                    : "حسابات موروثة من الفئة — أي تغيير هنا يجعلها مخصصة على الأصل."}
              </p>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(13rem, 1fr))",
                  gap: "0.5rem 0.75rem",
                }}
              >
                {ASSET_ACCOUNT_ROLES.map((role) => (
                  <label className="field" key={role.field} title={`${role.label} — ${ACCOUNT_KIND_LABEL[role.kind]}`}>
                    <span>
                      {role.label}{" "}
                      <em className="cell-sub" data-account-source={editAsset.accounts_source === "MANUAL" ? "manual" : "category"}>
                        {editAsset.accounts_source === "MANUAL" ? "مخصص" : "من الفئة"}
                      </em>
                    </span>
                    <SearchSelect
                      bare
                      dataTestId={`asset-edit-account-${role.field}`}
                      ariaLabel={role.label}
                      value={editAccounts[role.field] ?? ""}
                      onChange={(v) =>
                        setEditAccounts((current) => ({ ...current, [role.field]: v }))
                      }
                      disabled={editAsset.is_acquired}
                      emptyLabel="— غير مربوط —"
                      placeholder="كود الحساب أو اسمه"
                      options={(accounts.data ?? [])
                        .filter((account) => !role.kind || account.kind === role.kind)
                        .map((account) => ({
                          value: String(account.id),
                          label: account.name_ar,
                          code: account.code,
                        }))}
                    />
                  </label>
                ))}
              </div>
            </div>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={editSaving}>
                {editSaving ? "جارٍ الحفظ…" : "حفظ التعديل"}
              </Button>
              <Button variant="outline-secondary" type="button" onClick={() => setEditAsset(null)}>
                إلغاء
              </Button>
            </div>
            <ErrorBox message={editError} />
          </form>
        </Card>
      )}

      </SectionTabPanel>
      <SectionTabPanel tab="detail" active={assetTab === "detail"} idPrefix="asset-register">
      {!selected && <EmptyState title="اختر أصلًا من السجل (زر «التفاصيل») لعرض بطاقته ومرفقاته." />}
      {selected && (
        <AttachmentsCard model="assets.asset" objectId={selected.id} title="مرفقات الأصل (فاتورة الشراء، مستندات)" />
      )}
      {selected && (
        <Card title={`بطاقة الأصل ${selected.code} — ${selected.name_ar}`}>
          <ErrorBox message={actionError} />
          <p className="muted">
            المكونات:{" "}
            {(selected.components ?? []).length === 0
              ? "بلا مكونات (التكلفة كلها في الجزء الأساسي)"
              : (selected.components ?? [])
                  .map((c) => `${c.code} — ${c.name_ar} (${fmtMoney(c.original_cost)}، ${c.status === "ACTIVE" ? "نشط" : "مستبعد/مستبدَل"})`)
                  .join("، ")}
          </p>

          {canPost && !selected.is_acquired && (
            <div className="form-grid">
              <h3>تسجيل الاقتناء</h3>
              <label>
                حساب الخزينة / البنك (اقتناء نقدي — أي حساب نشط)
                <select value={acqTreasury} onChange={(e) => setAcqTreasury(e.target.value)}>
                  <option value="">— اختر —</option>
                  {(treasuryAccounts.data ?? []).map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name} ({t.kind === "BANK" ? "بنك" : "صندوق"}) — {fmtMoney(t.current_balance)}
                      </option>
                    ))}
                </select>
              </label>
              <Button variant="primary" type="button" disabled={!acqTreasury} onClick={() =>
                  runAction(
                    () =>
                      assetsApi.assets.acquireCash(selected.id, {
                        treasury_account: Number(acqTreasury),
                      }),
                    "تم تسجيل الاقتناء النقدي: مدين الأصول الثابتة / دائن الخزينة.",
                  )
                }
              >
                اقتناء نقدي
              </Button>
              <label>
                المورّد (اقتناء بفاتورة آجلة)
                <SearchSelect
                  bare
                  ariaLabel="المورّد (اقتناء بفاتورة آجلة)"
                  value={acqSupplier}
                  onChange={setAcqSupplier}
                  emptyLabel="— اختر —"
                  placeholder="اكتب الاسم أو الموبايل"
                  options={(suppliers.data ?? []).map((s) => ({
                    value: String(s.id),
                    label: s.name,
                    extra: [s.phone, s.tax_number].filter(Boolean).join(" "),
                  }))}
                />
              </label>
              <label>
                إجمالي الفاتورة (شامل الضريبة)
                <input type="number" min="0" step="0.01" value={acqAmount} onChange={(e) => setAcqAmount(e.target.value)} />
              </label>
              <label>
                نسبة الضريبة %
                <input
                  type="number"
                  min="0"
                  max="100"
                  step="0.01"
                  placeholder="0 — بلا ضريبة"
                  value={acqTaxRate}
                  onChange={(e) => setAcqTaxRate(e.target.value)}
                />
              </label>
              <label>
                تاريخ الفاتورة
                <DateInput value={acqInvoiceDate} onChange={setAcqInvoiceDate} />
              </label>
              {acqTaxSplit && (
                <p className="muted small" style={{ gridColumn: "1 / -1", margin: 0 }}>
                  الصافي {fmtMoney(acqTaxSplit.net)} — الضريبة {fmtMoney(acqTaxSplit.tax)} (مدين 2100)
                </p>
              )}
              <Button variant="primary" type="button" disabled={!acqSupplier || !acqAmount} onClick={() =>
                  runAction(
                    () =>
                      assetsApi.assets.acquireInvoice(selected.id, {
                        supplier: Number(acqSupplier),
                        amount: Number(acqAmount),
                        tax_rate: acqTaxRate === "" ? null : Number(acqTaxRate),
                        invoice_date: acqInvoiceDate,
                      }),
                    "تم ترحيل فاتورة المورّد: مدين الأصول الثابتة / دائن الموردين.",
                  )
                }
              >
                اقتناء بفاتورة مورّد
              </Button>
            </div>
          )}

          {canPost && selected.is_acquired && selected.status === "ACTIVE" && selected.acquisition_source === "CASH" && (
            <div className="form-grid">
              <h3>إلغاء الاقتناء النقدي</h3>
              <p className="muted">
                يعكس حركة الخزينة وقيد الشراء ويلغي الأصل — للأصل المشترى نقدًا قبل أي إهلاك أو
                استبعاد. الاقتناء بفاتورة مورّد يُلغى من فاتورته (إشعار دائن).
              </p>
              <Button
                variant="outline-danger"
                type="button"
                onClick={() => {
                  if (
                    !window.confirm(
                      `إلغاء اقتناء الأصل ${selected.code}؟ سيُعكس القيد ورُدّ النقد للخزينة ويُوسم الأصل ملغى.`,
                    )
                  )
                    return;
                  void runAction(
                    () => assetsApi.assets.cancelAcquisition(selected.id),
                    "أُلغي اقتناء الأصل: عُكس القيد ورُدّ النقد، والأصل موسوم ملغى.",
                  );
                }}
              >
                إلغاء الاقتناء
              </Button>
            </div>
          )}

          {canPost && selected.is_acquired && selected.status === "ACTIVE" && (
            <div className="form-grid">
              <h3>استبعاد الأصل كله</h3>
              <p className="muted">
                يُرحَّل أولًا القسط الجزئي حتى تاريخ الاستبعاد، ثم قيد الاستبعاد
                (مجمع الإهلاك + ربح/خسارة مقابل التكلفة).
              </p>
              <label>
                تاريخ الاستبعاد
                <DateInput value={disposalDate} onChange={setDisposalDate} />
              </label>
              <label>
                متحصلات البيع (0 = إتلاف بلا مقابل)
                <input type="number" min="0" step="0.01" value={proceeds} onChange={(e) => setProceeds(e.target.value)} />
              </label>
              <label>
                حساب الخزينة للمتحصلات
                <select value={disposalTreasury} onChange={(e) => setDisposalTreasury(e.target.value)}>
                  <option value="">— بلا متحصلات —</option>
                  {(treasuryAccounts.data ?? []).map((t) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </select>
              </label>
              <Button variant="danger" type="button" onClick={() =>
                  runAction(
                    () =>
                      assetsApi.assets.dispose(selected.id, {
                        disposal_date: disposalDate,
                        proceeds: Number(proceeds || "0"),
                        treasury_account: disposalTreasury
                          ? Number(disposalTreasury)
                          : null,
                      }),
                    "تم استبعاد الأصل وترحيل قيده.",
                  )
                }
              >
                استبعاد الأصل
              </Button>

              {(selected.components ?? []).some((c) => c.status === "ACTIVE") && (
                <>
                  <h3>استبدال مكوّن</h3>
                  <p className="muted">
                    يُرحَّل قسط المكوّن القديم الجزئي، ثم رجل الشراء (نقدي أو
                    فاتورة مورّد أو ضمان بتقييم صريح)، ثم تقاعد القديم.
                  </p>
                  <label>
                    المكوّن القديم
                    <select value={oldComponent} onChange={(e) => setOldComponent(e.target.value)}>
                      <option value="">— اختر —</option>
                      {(selected.components ?? [])
                        .filter((c) => c.status === "ACTIVE")
                        .map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.code} — {c.name_ar}
                          </option>
                        ))}
                    </select>
                  </label>
                  <label>
                    كود المكوّن الجديد
                    <input value={newCode} onChange={(e) => setNewCode(e.target.value)} />
                  </label>
                  <label>
                    اسم المكوّن الجديد
                    <input value={newName} onChange={(e) => setNewName(e.target.value)} />
                  </label>
                  <label>
                    تكلفة المكوّن الجديد
                    <input
                      type="number"
                      min="0"
                      step="0.01"
                      value={newCost}
                      onChange={(e) => setNewCost(e.target.value)}
                      disabled={isWarranty}
                    />
                  </label>
                  <label>
                    العمر (شهر)
                    <input type="number" min="1" value={newLife} onChange={(e) => setNewLife(e.target.value)} />
                  </label>
                  <label>
                    مصدر الشراء
                    <select value={purchaseSource} onChange={(e) => setPurchaseSource(e.target.value)}>
                      <option value="CASH">نقدي (خزينة/بنك)</option>
                      <option value="SUPPLIER_INVOICE">فاتورة مورّد</option>
                      <option value="WARRANTY">ضمان</option>
                    </select>
                  </label>
                  {purchaseSource === "CASH" && (
                    <label>
                      حساب الخزينة
                      <select value={replaceTreasury} onChange={(e) => setReplaceTreasury(e.target.value)}>
                        <option value="">— اختر —</option>
                        {(treasuryAccounts.data ?? []).map((t) => (
                          <option key={t.id} value={t.id}>{t.name}</option>
                        ))}
                      </select>
                    </label>
                  )}
                  {purchaseSource === "SUPPLIER_INVOICE" && (
                    <label>
                      المورّد
                      <SearchSelect
                        bare
                        ariaLabel="المورّد"
                        value={replaceSupplier}
                        onChange={setReplaceSupplier}
                        emptyLabel="— اختر —"
                        placeholder="اكتب الاسم أو الموبايل"
                        options={(suppliers.data ?? []).map((s) => ({
                          value: String(s.id),
                          label: s.name,
                          extra: [s.phone, s.tax_number].filter(Boolean).join(" "),
                        }))}
                      />
                    </label>
                  )}
                  {purchaseSource === "WARRANTY" && (
                    <>
                      <label>
                        <input
                          type="checkbox"
                          checked={isWarranty}
                          onChange={(e) => setIsWarranty(e.target.checked)}
                        />{" "}
                        استبدال ضمان (بلا مقابل نقدي)
                      </label>
                      <label>
                        قيمة التقييم الصريحة (إلزامية للضمان)
                        <input type="number" min="0" step="0.01" value={valuation} onChange={(e) => setValuation(e.target.value)} />
                      </label>
                    </>
                  )}
                  <Button variant="primary" type="button" disabled={!oldComponent || !newCode || !newName} onClick={() =>
                      runAction(
                        () =>
                          assetsApi.assets.replaceComponent(selected.id, {
                            old_component: Number(oldComponent),
                            replacement_date: today(),
                            new_code: newCode,
                            new_name: newName,
                            new_cost: Number(newCost || "0"),
                            new_life_months: Number(newLife),
                            purchase_source: purchaseSource,
                            treasury_account: replaceTreasury
                              ? Number(replaceTreasury)
                              : undefined,
                            supplier: replaceSupplier
                              ? Number(replaceSupplier)
                              : undefined,
                            is_warranty: purchaseSource === "WARRANTY" && isWarranty,
                            valuation_amount: valuation ? Number(valuation) : undefined,
                          }),
                        "تم استبدال المكوّن وترحيل قيدي الشراء والتقاعد.",
                      )
                    }
                  >
                    استبدال المكوّن
                  </Button>
                </>
              )}
            </div>
          )}

          {schedule.loading ? (
            <Loading />
          ) : schedule.data ? (
            <div>
              <h3>جدول الإهلاك</h3>
              <p className="muted">
                الطريقة:{" "}
                {selected.depreciation_method === "DECLINING_BALANCE"
                  ? `متناقص (${selected.declining_rate ?? 200}%)`
                  : selected.depreciation_method === "UNITS_OF_PRODUCTION"
                    ? `وحدات الإنتاج (قسط الوحدة = القسط الشهري المعروض)`
                    : "قسط ثابت"}
                {selected.insurance_expiry ? ` — انتهاء التأمين: ${fmtDateDMY(selected.insurance_expiry)}` : ""}
              </p>
              <DataTable
                columns={[
                  { key: "c1", header: "الوحدة", render: (u) => u.component_name },
                  { key: "c2", header: "التكلفة", numeric: true, render: (u) => fmtMoney(u.cost) },
                  {
                    key: "c3",
                    header: "القسط الشهري",
                    numeric: true,
                    render: (u) => fmtMoney(u.monthly_amount),
                  },
                  { key: "c4", header: "المجمع", numeric: true, render: (u) => fmtMoney(u.accumulated) },
                  {
                    key: "c5",
                    header: "المتبقي للإهلاك",
                    numeric: true,
                    render: (u) => fmtMoney(u.remaining_depreciable),
                  },
                ]}
                rows={schedule.data.units}
                rowKey={(u) => u.component ?? "base"}
  tableClassName="table--mobile-cards"
/>
            </div>
          ) : null}

          {(canPost || canCreate || canReverse || (impairmentReversals.data ?? []).length > 0) && selected.is_acquired && selected.status === "ACTIVE" && (
            <div className="form-grid">
              {canPost && <>
              <h3>تغيير تقدير الإهلاك</h3>
              <p className="muted">
                التخريدية والعمر المتبقي والمعدل لا تُعدَّل مباشرة بعد
                الاقتناء؛ يُسجَّل تغيير مؤرخ بسبب إلزامي وأثره مستقبلي
                فقط من تاريخ السريان، دون مساس بالأقساط المرحّلة.
              </p>
              <label>
                الوحدة
                <select value={estimateComponent} onChange={(e) => setEstimateComponent(e.target.value)}>
                  <option value="">الجزء الأساسي</option>
                  {(selected.components ?? [])
                    .filter((c) => c.status === "ACTIVE")
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.code} — {c.name_ar}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                تاريخ السريان
                <DateInput value={estimateDate} onChange={setEstimateDate} />
              </label>
              <label>
                سبب التغيير (إلزامي)
                <input type="text" value={estimateReason} onChange={(e) => setEstimateReason(e.target.value)} />
              </label>
              <label>
                القيمة التخريدية الجديدة (اختياري)
                <input type="number" min="0" step="0.01" value={estimateSalvage} onChange={(e) => setEstimateSalvage(e.target.value)} />
              </label>
              <label>
                العمر المتبقي الجديد بالشهور (اختياري)
                <input type="number" min="1" step="1" value={estimateRemainingLife} onChange={(e) => setEstimateRemainingLife(e.target.value)} />
              </label>
              {selected.depreciation_method === "DECLINING_BALANCE" && (
                <label>
                  معدل المتناقص الجديد % (اختياري)
                  <input type="number" min="0" step="0.01" value={estimateRate} onChange={(e) => setEstimateRate(e.target.value)} />
                </label>
              )}
              {selected.depreciation_method === "UNITS_OF_PRODUCTION" && (
                <label>
                  الوحدات المتبقية الجديدة (اختياري)
                  <input type="number" min="0" step="0.01" value={estimateRemainingUnits} onChange={(e) => setEstimateRemainingUnits(e.target.value)} />
                </label>
              )}
              <Button variant="primary" type="button" disabled={!estimateReason.trim()} onClick={() =>
                  runAction(
                    async () => {
                      const record = await estimateChangesApi.create(selected.id, {
                        component: estimateComponent ? Number(estimateComponent) : null,
                        effective_date: estimateDate,
                        reason: estimateReason.trim(),
                        new_salvage_value: estimateSalvage ? Number(estimateSalvage) : undefined,
                        new_remaining_life_months: estimateRemainingLife ? Number(estimateRemainingLife) : undefined,
                        new_declining_rate: estimateRate ? Number(estimateRate) : undefined,
                        new_remaining_units: estimateRemainingUnits ? Number(estimateRemainingUnits) : undefined,
                      });
                      setEstimatesReloadKey((k) => k + 1);
                      return record;
                    },
                    "تم تسجيل تغيير التقدير — يسري مستقبليًا من تاريخه.",
                  )
                }
              >
                تسجيل تغيير التقدير
              </Button>
              {(estimateChanges.data ?? []).length > 0 && (
                <DataTable
                  columns={[
                             {
                      key: "c1",
                      header: "السريان",
                      className: "nowrap",
                      render: (r) => fmtDateDMY(r.effective_date),
                    },
                             { key: "c2", header: "الوحدة", render: (r) => r.component_code ?? "الجزء الأساسي" },
                             { key: "c3", header: "السبب", render: (r) => r.reason },
                             {
                      key: "c4",
                      header: "التخريدية قبل/بعد",
                      numeric: true,
                      render: (r) => <>{fmtMoney(r.old_salvage_value)} ← {fmtMoney(r.new_salvage_value)}</>,
                    },
                             {
                      key: "c6",
                      header: "القيمة الدفترية",
                      numeric: true,
                      render: (r) => fmtMoney(r.book_value_at_effective),
                    },
                             {
                      key: "c7",
                      header: "القسط قبل/بعد",
                      numeric: true,
                      render: (r) => <>{fmtMoney(r.previous_monthly_amount)} ← {fmtMoney(r.new_monthly_amount)}</>,
                    },
                    {
                      key: "actions",
                      header: "إجراءات",
                      render: (r) => (
                        <Button
                          variant="outline-secondary"
                          size="sm"
                          type="button"
                          onClick={() => setExpandedId(expandedId === r.id ? null : r.id)}
                        >
                          {expandedId === r.id ? "إخفاء التفاصيل" : "التفاصيل"}
                        </Button>
                      ),
                    },
                           ]}
                  rows={estimateChanges.data ?? []}
        renderDetailRow={(r) =>
          expandedId === r.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>المتبقي قبل/بعد: <strong>{<>{r.old_remaining_life_months ?? "—"} ← {r.new_remaining_life_months} شهر</>}</strong></span>
            <span>سجّلها: <strong>{r.created_by_name ?? "—"}</strong></span>
          </div>
          ) : null
        }
                  rowKey={(r) => r.id}
  tableClassName="table--mobile-cards"
/>
              )}

              <h3>انخفاض قيمة (اضمحلال)</h3>
              <p className="muted">
                قيد: مدين مصروف الإهلاك / دائن مجمع الإهلاك — يخفض القيمة
                الدفترية دون تغيير التكلفة.
              </p>
              <label>
                الوحدة
                <select value={impairComponent} onChange={(e) => setImpairComponent(e.target.value)}>
                  <option value="">الجزء الأساسي</option>
                  {(selected.components ?? [])
                    .filter((c) => c.status === "ACTIVE")
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.code} — {c.name_ar}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                مبلغ الانخفاض
                <input type="number" min="0" step="0.01" value={impairAmount} onChange={(e) => setImpairAmount(e.target.value)} />
              </label>
              <label>
                التاريخ
                <DateInput value={impairDate} onChange={setImpairDate} />
              </label>
              <Button variant="outline-danger" type="button" disabled={!impairAmount} onClick={() =>
                  runAction(
                    () =>
                      assetsApi.assets.impair(selected.id, {
                        amount: Number(impairAmount),
                        event_date: impairDate,
                        component: impairComponent ? Number(impairComponent) : null,
                      }),
                    "تم تسجيل انخفاض القيمة وترحيل قيده.",
                  )
                }
              >
                تسجيل الانخفاض
              </Button>

              </>}
              {(canCreate || (impairmentReversals.data ?? []).length > 0) && <h3>عكس الاضمحلال</h3>}
              {canCreate && <>
              <p className="muted">
                أنشئ مسودة بالقيمة القابلة للاسترداد، فيحسب النظام القيمة
                الدفترية الافتراضية لو لم يحدث الاضمحلال أصلًا ويقصّ العكس
                عندها — لا تتجاوز القيمة بعد العكس تلك الافتراضية أبدًا.
                الترحيل يرحّل إهلاك الوحدة حتى التاريخ أولًا ثم قيد الدخل:
                مدين مجمع الإهلاك / دائن إيرادات أخرى (4200).
              </p>
              <label>
                الوحدة
                <select value={reversalComponent} onChange={(e) => setReversalComponent(e.target.value)}>
                  <option value="">الجزء الأساسي</option>
                  {(selected.components ?? [])
                    .filter((c) => c.status === "ACTIVE")
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.code} — {c.name_ar}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                القيمة القابلة للاسترداد
                <input type="number" min="0" step="0.01" value={recoverableValue} onChange={(e) => setRecoverableValue(e.target.value)} />
              </label>
              <label>
                تاريخ العكس
                <DateInput value={reversalDate} onChange={setReversalDate} />
              </label>
              <Button variant="outline-primary" type="button" disabled={!recoverableValue} onClick={() =>
                  runAction(
                    () =>
                      impairmentReversalsApi.create({
                        asset: selected.id,
                        component: reversalComponent ? Number(reversalComponent) : null,
                        recoverable_value: Number(recoverableValue),
                        event_date: reversalDate,
                      }),
                    "أُنشئت مسودة عكس الاضمحلال — راجع مبلغها المسقوف ثم رحّلها من الجدول.",
                  )
                }
              >
                إنشاء مسودة عكس
              </Button>
              </>}
              {(impairmentReversals.data ?? []).length > 0 && (
                <DataTable
                  columns={[
                             {
                      key: "c1",
                      header: "التاريخ",
                      className: "nowrap",
                      render: (r) => fmtDateDMY(r.event_date),
                    },
                             { key: "c2", header: "الوحدة", render: (r) => r.component_code ?? "الجزء الأساسي" },
                             {
                      key: "c3",
                      header: "القابلة للاسترداد",
                      numeric: true,
                      render: (r) => fmtMoney(r.recoverable_value),
                    },
                             {
                      key: "c4",
                      header: "قبل العكس",
                      numeric: true,
                      render: (r) => fmtMoney(r.carrying_amount_before),
                    },
                             {
                      key: "c8",
                      header: "الحالة",
                      render: (r) => r.status_label ?? labelOfStatus(IMPAIRMENT_REVERSAL_STATUS_LABELS, r.status),
                    },
                             {
                      key: "actions",
                      header: "إجراءات",
                      render: (r) => (
                        <>{r.status === "DRAFT" && canPost && (
                          <Button variant="primary" size="sm" type="button" onClick={() => {
                              if (
                                !window.confirm(
                                  `ترحيل عكس الاضمحلال للأصل ${r.asset_code ?? r.asset} (${fmtDateDMY(r.event_date)})` +
                                    ` بمبلغ ${fmtMoney(r.reversal_amount)}؟ سيُرحَّل قيد دخل بعكس الاضمحلال.`,
                                )
                              )
                                return;
                              runAction(
                                () => impairmentReversalsApi.post(r.id),
                                "تم ترحيل عكس الاضمحلال وقيد دخله.",
                              );
                            }}
                          >
                            ترحيل
                          </Button>
                        )}{r.status === "POSTED" && canReverse && (
                          <Button variant="outline-danger" size="sm" type="button" onClick={() => {
                              if (
                                !window.confirm(
                                  `إلغاء عكس الاضمحلال للأصل ${r.asset_code ?? r.asset} (${fmtDateDMY(r.event_date)})` +
                                    ` بمبلغ ${fmtMoney(r.reversal_amount)}` +
                                    (r.reversal_journal_number ? ` — القيد ${r.reversal_journal_number}` : "") +
                                    "؟ سيُرحَّل قيد عكسي.",
                                )
                              )
                                return;
                              runAction(
                                () => impairmentReversalsApi.reverse(r.id),
                                "أُلغي عكس الاضمحلال بقيد عكسي.",
                              );
                            }}
                          >
                            إلغاء العكس
                          </Button>
                        )}{" "}
                        <Button
                          variant="outline-secondary"
                          size="sm"
                          type="button"
                          onClick={() => setExpandedId(expandedId === r.id ? null : r.id)}
                        >
                          {expandedId === r.id ? "إخفاء التفاصيل" : "التفاصيل"}
                        </Button>
                      </>
                      ),
                    },
                           ]}
                  rows={impairmentReversals.data ?? []}
        renderDetailRow={(r) =>
          expandedId === r.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>الافتراضية بلا اضمحلال: <strong>{<>{fmtMoney(r.hypothetical_book_value)}{r.is_capped ? " (سقف)" : ""}</>}</strong></span>
            <span>مبلغ العكس: <strong>{fmtMoney(r.reversal_amount)}</strong></span>
            <span>بعد العكس: <strong>{fmtMoney(r.carrying_amount_after)}</strong></span>
            <span>
              القيد:{" "}
              {r.reversal_journal || r.journal_entry ? (
                <JournalInlineLink
                  number={r.reversal_journal_number ?? r.journal_number}
                  onClick={() => setJournalFor(Number(r.reversal_journal ?? r.journal_entry))}
                />
              ) : (
                "—"
              )}
            </span>
          </div>
          ) : null
        }
                  rowKey={(r) => r.id}
  tableClassName="table--mobile-cards"
/>
              )}

              {canPost && <>
              <h3>إعادة تقييم</h3>
              <p className="muted">
                الزيادة: مدين الأصل / دائن احتياطي إعادة التقييم (3210).
                النقص: من الاحتياطي أولًا ثم مصروف الإهلاك.
              </p>
              <label>
                الوحدة
                <select value={revalueComponent} onChange={(e) => setRevalueComponent(e.target.value)}>
                  <option value="">الجزء الأساسي</option>
                  {(selected.components ?? [])
                    .filter((c) => c.status === "ACTIVE")
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.code} — {c.name_ar}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                القيمة الدفترية الجديدة
                <input type="number" min="0" step="0.01" value={revalueAmount} onChange={(e) => setRevalueAmount(e.target.value)} />
              </label>
              <label>
                التاريخ
                <DateInput value={revalueDate} onChange={setRevalueDate} />
              </label>
              <Button variant="primary" type="button" disabled={!revalueAmount} onClick={() =>
                  runAction(
                    () =>
                      assetsApi.assets.revalue(selected.id, {
                        new_book_value: Number(revalueAmount),
                        event_date: revalueDate,
                        component: revalueComponent ? Number(revalueComponent) : null,
                      }),
                    "تمت إعادة التقييم وترحيل قيدها.",
                  )
                }
              >
                إعادة التقييم
              </Button>

              {selected.depreciation_method === "UNITS_OF_PRODUCTION" && (
                <>
                  <h3>تسجيل إنتاج</h3>
                  <p className="muted">
                    الإنتاج الفعلي يجمعه الإهلاك الشهري ويحسب قسطه من قسط
                    الوحدة الواحدة.
                  </p>
                  <label>
                    الوحدة
                    <select value={prodComponent} onChange={(e) => setProdComponent(e.target.value)}>
                      <option value="">الجزء الأساسي</option>
                      {(selected.components ?? [])
                        .filter((c) => c.status === "ACTIVE")
                        .map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.code} — {c.name_ar}
                          </option>
                        ))}
                    </select>
                  </label>
                  <label>
                    الوحدات المنتَجة
                    <input type="number" min="0" step="0.01" value={prodUnits} onChange={(e) => setProdUnits(e.target.value)} />
                  </label>
                  <label>
                    التاريخ
                    <DateInput value={prodDate} onChange={setProdDate} />
                  </label>
                  <label>
                    ملاحظات
                    <input value={prodNotes} onChange={(e) => setProdNotes(e.target.value)} placeholder="وردية، ماكينة، سبب التوقف" />
                  </label>
                  <Button variant="primary" type="button" disabled={!prodUnits} onClick={() =>
                      runAction(
                        () =>
                          assetsApi.assets.recordProduction(selected.id, {
                            units: Number(prodUnits),
                            production_date: prodDate,
                            component: prodComponent ? Number(prodComponent) : null,
                            notes: prodNotes.trim(),
                          }),
                        "تم تسجيل الإنتاج.",
                      )
                    }
                  >
                    تسجيل الإنتاج
                  </Button>
                </>
              )}
              </>}
            </div>
          )}
        </Card>
      )}

      </SectionTabPanel>
        </>
      )}
      </div>
      {/* تقارير الأصول (٢٧/١٢): سجل الأصول · الاستبعادات · استبدالات
          المكونات — كانت شاشة /assets/reports منفصلة، وبقت تابّات هنا. */}
      <AssetsReportsTabs
        onShowSchedule={(assetId) => {
          setSelectedId(assetId);
          setAssetTab("detail");
        }}
      />
      {showPrint && (
        <TablePrintPreview
          source={printRef}
          docType="assets_register"
          title="سجل الأصول الثابتة"
          onClose={() => setShowPrint(false)}
        />
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد الأصل" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}

export function AssetCountCard({ companyId, canCreate, canPost }: { companyId: number; canCreate: boolean; canPost: boolean }) {
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const counts = useLoad(
    () => assetsApi.counts.list(companyId),
    [companyId, reloadKey],
  );
  const [countDate, setCountDate] = useState(today());
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [openId, setOpenId] = useState<number | null>(null);

  const createCount = async () => {
    if (!canCreate) return;
    setError(null);
    setBusy(true);
    try {
      const c = await assetsApi.counts.create({ count_date: countDate });
      setOpenId(c.id);
      setReloadKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إنشاء الجرد");
    } finally {
      setBusy(false);
    }
  };

  const mark = async (countId: number, lineId: number, found: boolean) => {
    if (!canPost) return;
    setError(null);
    try {
      await assetsApi.counts.markLine(countId, lineId, { found });
      setReloadKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر التحديث");
    }
  };

  const complete = async (countId: number) => {
    setError(null);
    setBusy(true);
    try {
      await assetsApi.counts.complete(countId);
      setReloadKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إتمام الجرد");
    } finally {
      setBusy(false);
    }
  };

  const open = (counts.data ?? []).find((c) => c.id === openId) ?? null;

  return (
    <Card title="جرد سريع (موجود / مفقود)">
      <p className="muted small">
        للجرد الكامل بالتسوية استخدم{" "}
        <Link to="/assets/physical-counts">جرد الأصول الفعلي</Link>.
      </p>
      <p className="muted">
        الجرد تقرير فقط: يُقارن السجل بالموجود الفعلي ويُظهر المفقود — لا
        يغيّر السجل ولا يرحّل قيودًا. الأصل المفقود يُستبعد يدويًا من بطاقته.
      </p>
      <ErrorBox message={error} />
      {canCreate && (
        <div className="form-grid">
          <label>
            تاريخ الجرد
            <DateInput value={countDate} onChange={setCountDate} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" disabled={busy} onClick={() => void createCount()}>
              إنشاء جرد جديد
            </Button>
          </div>
        </div>
      )}
      {counts.loading ? (
        <Loading />
      ) : counts.error ? (
        <ErrorBox message={counts.error} />
      ) : (counts.data ?? []).length === 0 ? (
        <EmptyState title="لا توجد جردات بعد." />
      ) : (
        <DataTable
          columns={[
            { key: "c1", header: "التاريخ", className: "nowrap", render: (c) => fmtDateDMY(c.count_date) },
            { key: "c2", header: "الحالة", render: (c) => c.status === "COMPLETED" ? "مكتمل" : "مسودة" },
            { key: "c3", header: "الإجمالي", render: (c) => (c.lines ?? []).length },
            {
              key: "c4",
              header: "المفقود",
              render: (c) => c.missing_count ?? (c.lines ?? []).filter((l) => !l.found).length,
            },
            {
              key: "actions",
              header: "إجراءات",
              render: (c) => (
                <Button variant="outline-secondary" size="sm" type="button" onClick={() => setOpenId(openId === c.id ? null : c.id)}
                >
                  {openId === c.id ? "إخفاء الأسطر" : "الأسطر"}
                </Button>
              ),
            },
          ]}
          rows={counts.data ?? []}
          rowKey={(c) => c.id}
  tableClassName="table--mobile-cards"
/>
      )}
      {open && (
        <div style={{ marginTop: "1rem" }}>
          <h3 className="card-subtitle">أسطر الجرد — {fmtDateDMY(open.count_date)}</h3>
          <div className="table-wrap">
            <DataTable
              columns={[
                { key: "c1", header: "الكود", className: "nowrap", render: (line) => line.asset_code },
                { key: "c2", header: "الأصل", text: true, render: (line) => line.asset_name },
                { key: "c3", header: "موجود؟", render: (line) => (line.found ? "نعم" : "مفقود") },
                ...(open.status === "DRAFT" && canPost
                  ? [{
                      key: "actions",
                      header: "إجراءات",
                      render: (line: (typeof open.lines)[number]) => (
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => void mark(open.id, line.id, !line.found)}
                        >
                          {line.found ? "تعليم كمفقود" : "تعليم كموجود"}
                        </Button>
                      ),
                    }]
                  : []),
              ]}
              rows={open.lines ?? []}
              rowKey={(line) => line.id}
              tableClassName="table--mobile-cards"
            />
          </div>
          {open.status === "DRAFT" && canPost && (
            <div className="form-actions">
              <Button variant="primary" type="button" disabled={busy} onClick={() => void complete(open.id)}>
                إتمام الجرد
              </Button>
            </div>
          )}
        </div>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد الأصل" onClose={() => setJournalFor(null)} />
      )}
    </Card>
  );
}
