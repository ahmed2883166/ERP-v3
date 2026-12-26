// قسم «فئات وحساباتها»: ربط حسابات الدليل بالفئات بدل كتابة كود الحساب
// داخل مسار الترحيل. الفئة هي مكان الربط (لا الأصل/الصنف): كل أصل أو
// صنف جديد تحتها ياخد الحساب تلقائيًا، والصنف/الأصل يقدر يخالف فئته.
//
// البانر فوق القسم يكتشف حسابات الدليل التي أنشأها المستخدم ولا تصلها أي
// فئة، فيربطها بضغطة بدل أن تبقى القيود على الحساب الافتراضي بلا أن يعلم.
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, apiPatch, apiPost, type Account, type AssetCategory, type Category } from "../api";
import { Button } from "./Button";
import { DataTable, ErrorBox, Loading } from "./ui";
import { AccountLinkBanner, type UnlinkedAccount } from "./AccountLinkBanner";

/** الحساب الافتراضي لكل دور — يُعرض بخط باهت حين تكون الخلية غير مربوطة
 *  حتى يعرف المستخدم أي حساب ستستخدمه القيود فعلًا. عرض فقط، بلا كتابة. */
const FALLBACK_CODE: Record<string, string> = {
  inventory_account: "1200",
  cogs_account: "5000",
  revenue_account: "4000",
  asset_account: "1400",
  accumulated_depreciation_account: "1410",
  depreciation_expense_account: "6400",
  disposal_gain_account: "4210",
  disposal_loss_account: "6401",
};

const ACCOUNT_KIND_LABEL: Record<string, string> = {
  asset: "أصل",
  expense: "مصروف",
  revenue: "إيراد",
};

type Role = {
  field: string;
  label: string;
  kind: string;
};

/** أدوار حسابات فئة الأصل الخمسة — الفئة تربطها كلها والأصل يرثها. */
const ASSET_ROLES: Role[] = [
  { field: "asset_account", label: "حساب الأصل", kind: "asset" },
  { field: "accumulated_depreciation_account", label: "مجمع الإهلاك", kind: "asset" },
  { field: "depreciation_expense_account", label: "مصروف الإهلاك", kind: "expense" },
  { field: "disposal_gain_account", label: "أرباح الاستبعاد", kind: "revenue" },
  { field: "disposal_loss_account", label: "خسائر الاستبعاد", kind: "expense" },
];

/** أدوار حسابات فئة المنتج الثلاثة. */
const PRODUCT_ROLES: Role[] = [
  { field: "inventory_account", label: "حساب المخزون", kind: "asset" },
  { field: "cogs_account", label: "تكلفة المبيعات", kind: "expense" },
  { field: "revenue_account", label: "حساب الإيراد", kind: "revenue" },
];

type UnlinkedRow = UnlinkedAccount & { field: string };

/** حسابات الدليل الداخلة شجرة الدور وما ربطتها أي فئة — من الخادم
 *  (الانتماء بالشجرة لا ببادئة الكود). */
function useUnlinked(companyId: number | null, path: string) {
  const [rows, setRows] = useState<UnlinkedRow[]>([]);
  const reload = async () => {
    if (!companyId) return;
    try {
      const data = await apiGet<UnlinkedRow[]>(`${path}/unlinked/?company=${companyId}`);
      setRows(Array.isArray(data) ? data : ((data as { results?: UnlinkedRow[] }).results ?? []));
    } catch {
      setRows([]);
    }
  };
  useEffect(() => {
    void reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId]);
  return { rows, reload };
}

function AccountSelect({
  accounts,
  role,
  value,
  disabled,
  onChange,
  inherited,
  warnInline = true,
}: {
  accounts: Account[];
  role: Role;
  value: number | null | undefined;
  disabled: boolean;
  onChange: (value: string) => void;
  /** الحساب الموروث من فئة أعلى (لو الفرع مش مربوط). */
  inherited?: { code: string; name_ar: string; from_name: string } | null;
  /** التحذير الأحمر داخل الخلية؛ يُطفأ حين يُعرض مرة واحدة بجانب اسم الفئة. */
  warnInline?: boolean;
}) {
  const options = accounts.filter((account) => account.kind === role.kind);
  const fallback = FALLBACK_CODE[role.field];
  return (
    <span style={{ display: "inline-flex", flexWrap: "wrap", alignItems: "center", gap: "0.35rem", width: "100%" }}>
    <select
      className={`cell-select${value ? "" : " is-empty"}`}
      value={value ? String(value) : ""}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value)}
      title={value ? `${role.label} — ${ACCOUNT_KIND_LABEL[role.kind] ?? role.kind}` : `${role.label} — غير مربوط`}
    >
      <option value="">—</option>
      {options.map((account) => (
        <option key={account.id} value={String(account.id)}>
          {account.code} {account.name_ar}
        </option>
      ))}
    </select>
      {!value && inherited ? (
        <span className="cell-sub" style={{ flex: "1 1 100%", whiteSpace: "normal" }} title={`${inherited.code} ${inherited.name_ar}`}>
          موروث من: {inherited.from_name}
        </span>
      ) : null}
      {!value && !inherited && fallback && warnInline ? (
        <span
          className="cell-sub"
          style={{ flex: "1 1 100%", whiteSpace: "normal", color: "var(--danger, #b42318)" }}
          title="الحساب مش مربوط على الفئة ولا موروث من فئة أعلى — تسجيل أصل تحتها هيترفض"
        >
          ⚠ غير مربوط — يمنع تسجيل أصل
        </span>
      ) : null}
    </span>
  );
}

function useAccountRows<T extends { id: number }>(
  companyId: number | null,
  path: string,
  initial: (row: T) => Record<string, string>,
) {
  const [rows, setRows] = useState<T[]>([]);
  const [drafts, setDrafts] = useState<Record<number, Record<string, string>>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const reload = async () => {
    setLoading(true);
    try {
      const data = await apiGet<T[]>(`${path}?company=${companyId}`);
      const list = Array.isArray(data) ? data : ((data as { results?: T[] }).results ?? []);
      setRows(list);
      setDrafts(Object.fromEntries(list.map((row) => [row.id, initial(row)])));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحميل الفئات");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (companyId) void reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId]);

  return { rows, drafts, setDrafts, loading, error, notice, setNotice, busy, setBusy, reload };
}

/** قيم الصف كما هي محفوظة على الخادم (للمقارنة قبل إظهار زر الحفظ). */
function rowDraft(row: Category): Record<string, string> {
  return {
    inventory_account: row.inventory_account ? String(row.inventory_account) : "",
    cogs_account: row.cogs_account ? String(row.cogs_account) : "",
    revenue_account: row.revenue_account ? String(row.revenue_account) : "",
  };
}

function assetRowDraft(row: AssetCategory): Record<string, string> {
  return {
    asset_account: row.asset_account ? String(row.asset_account) : "",
    accumulated_depreciation_account: row.accumulated_depreciation_account
      ? String(row.accumulated_depreciation_account)
      : "",
    depreciation_expense_account: row.depreciation_expense_account
      ? String(row.depreciation_expense_account)
      : "",
    disposal_gain_account: row.disposal_gain_account ? String(row.disposal_gain_account) : "",
    disposal_loss_account: row.disposal_loss_account ? String(row.disposal_loss_account) : "",
  };
}

/** هل تغيّر الصف عن قيمه المحفوظة؟ الزر لا يظهر إلا حين يوجد تغيير. */
function isDirty(draft: Record<string, string> | undefined, saved: Record<string, string>): boolean {
  if (!draft) return false;
  return Object.keys(saved).some((field) => (draft[field] ?? "") !== (saved[field] ?? ""));
}


/** تحذير واحد لكل صف بدل تكراره في كل خانة. */
function MissingBadge({ what }: { what: string }) {
  return (
    <span
      className="cell-sub"
      style={{ display: "block", whiteSpace: "normal", color: "var(--danger, #b42318)" }}
      title={`حساب واحد أو أكثر غير مربوط — تسجيل ${what} تحت هذه الفئة هيترفض`}
    >
      ⚠ غير مربوط
    </span>
  );
}

/** هل الفئة ناقصة ربطًا في أي دور؟ يُعرض التحذير مرة واحدة بجانب اسم الفئة. */
function missingRoles(roles: Role[], draft: Record<string, string> | undefined, row: Record<string, unknown>): Role[] {
  return roles.filter((role) => {
    const value = draft?.[role.field] ?? (row[role.field] == null ? "" : String(row[role.field]));
    return !value;
  });
}

/** بلوك حسابات الفئة: كل الأدوار في شبكة واحدة داخل صف واحد — بلا حقول
 *  تتفرّش على صفوف الجدول، ومع تحذير واحد بدل تكراره في كل خانة. */
function RoleGrid({
  roles,
  draft,
  accounts,
  disabled,
  inheritedOf,
  onChange,
}: {
  roles: Role[];
  draft: Record<string, string> | undefined;
  accounts: Account[];
  disabled: boolean;
  inheritedOf?: (field: string) => { code: string; name_ar: string; from_name: string } | null;
  onChange: (field: string, value: string) => void;
}) {
  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(8.5rem, 1fr))", gap: "0.5rem 0.75rem", alignItems: "start" }}>
      {roles.map((role) => (
        <label className="field" key={role.field} style={{ minWidth: 0 }}>
          <span>{role.label}</span>
          <AccountSelect
            accounts={accounts}
            role={role}
            value={Number(draft?.[role.field] ?? "") || null}
            disabled={disabled}
            warnInline={false}
            inherited={inheritedOf ? inheritedOf(role.field) : null}
            onChange={(value) => onChange(role.field, value)}
          />
        </label>
      ))}
    </div>
  );
}

/** ملخّص ربط الحسابات في الصف: عدد المربوط من الإجمالي + زر يفتح
 *  الحسابات في صف تفاصيل تحت السجل. القوائم المكدسة في الصف كانت تجعل
 *  الصف ٢٠٠–٣٥٠px طويلًا (معيار الجداول: التفاصيل تحت السجل). */
function LinkedSummary({
  roles,
  draft,
  open,
  onToggle,
}: {
  roles: Role[];
  draft: Record<string, string> | undefined;
  open: boolean;
  onToggle: () => void;
}) {
  const linked = roles.filter((role) => Number(draft?.[role.field] ?? 0) > 0).length;
  return (
    <div className="linked-summary">
      <span className={`badge ${linked === roles.length ? "badge-ok" : "badge-warn"}`}>
        {linked} من {roles.length} مربوط
      </span>
      <Button variant="outline-secondary" size="sm" type="button" onClick={onToggle}>
        {open ? "إخفاء الحسابات" : "ربط الحسابات"}
      </Button>
    </div>
  );
}

export function ProductCategoryAccounts({ companyId, canEdit }: { companyId: number | null; canEdit: boolean }) {
  const accounts = useLoadAccounts(companyId);
  const state = useAccountRows<Category>(companyId, "/retail/categories/", rowDraft);
  const [openId, setOpenId] = useState<number | null>(null);

  const save = async (row: Category) => {
    const draft = state.drafts[row.id] ?? {};
    state.setBusy(true);
    state.setNotice("");
    try {
      await apiPatch(`/retail/categories/${row.id}/?company=${companyId}`, {
        inventory_account: draft.inventory_account ? Number(draft.inventory_account) : null,
        cogs_account: draft.cogs_account ? Number(draft.cogs_account) : null,
        revenue_account: draft.revenue_account ? Number(draft.revenue_account) : null,
      });
      state.setNotice(`تم حفظ حسابات الفئة «${row.name}» — كل صنف تحتها يرثها فورًا.`);
      await state.reload();
    } catch (err) {
      state.setNotice(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      state.setBusy(false);
    }
  };

  const unlinkedState = useUnlinked(companyId, "/retail/categories");
  const unlinked = canEdit ? unlinkedState.rows : [];

  const adopt = async (payload: { account?: number; field?: string; all?: boolean }) => {
    state.setBusy(true);
    state.setNotice("");
    try {
      await apiPost(`/retail/categories/adopt/?company=${companyId}`, { company: companyId, ...payload });
      state.setNotice("تم ربط الحساب بتصنيف جديد — أي صنف تحته ياخده تلقائيًا.");
      await state.reload();
      await unlinkedState.reload();
    } catch (err) {
      state.setNotice(err instanceof Error ? err.message : "تعذّر ربط الحساب");
    } finally {
      state.setBusy(false);
    }
  };

  if (state.loading || accounts.loading) return <Loading />;

  return (
    <div>
      <AccountLinkBanner
        title="حسابات في دليل الحسابات مش مربوطة بأي تصنيف منتجات"
        hint="التصنيف هو مكان الربط: كل صنف جديد تحته ياخد حساب المخزون والتكلفة والإيراد تلقائيًا، والصنف يقدر يخالف تصنيفه."
        accounts={unlinked}
        onAdd={(account) => adopt({ account: account.id, field: (account as UnlinkedRow).field })}
        onAddAll={() => adopt({ all: true })}
        busy={state.busy}
      />
      <ErrorBox message={state.error} />
      {state.notice ? <p className="muted">{state.notice}</p> : null}
      {state.rows.length === 0 ? (
        <p className="muted">لا توجد تصنيفات بعد.</p>
      ) : (
        <DataTable<Category>
          columns={[
            {
              key: "name",
              header: "التصنيف",
              emphasis: "name",
              text: true,
              render: (row) => {
                const missing = missingRoles(PRODUCT_ROLES, state.drafts[row.id], row as unknown as Record<string, unknown>);
                return (
                  <>
                    {row.name}
                    {missing.length ? <MissingBadge what="صنف" /> : null}
                  </>
                );
              },
            },
            {
              key: "accounts",
              header: "حسابات التصنيف",
              render: (row) => (
                <LinkedSummary
                  roles={PRODUCT_ROLES}
                  draft={state.drafts[row.id] ?? rowDraft(row)}
                  open={openId === row.id}
                  onToggle={() => setOpenId(openId === row.id ? null : row.id)}
                />
              ),
            },
            ...(canEdit
              ? [{
                  key: "actions",
                  header: "إجراء",
                  render: (row: Category) =>
                    isDirty(state.drafts[row.id], rowDraft(row)) ? (
                      <>
                        <span className="dirty-dot" title="فيه تغيير غير محفوظ" />
                        <Button variant="primary" size="sm" type="button" disabled={state.busy} onClick={() => void save(row)}>
                          حفظ
                        </Button>
                      </>
                    ) : null,
                }]
              : []),
          ]}
          renderDetailRow={(row) =>
            openId === row.id ? (
              <RoleGrid
                roles={PRODUCT_ROLES}
                draft={state.drafts[row.id]}
                accounts={accounts.data ?? []}
                disabled={!canEdit || state.busy}
                onChange={(field, value) => state.setDrafts((current) => ({
                  ...current,
                  [row.id]: { ...(current[row.id] ?? {}), [field]: value },
                }))}
              />
            ) : null
          }
          rows={state.rows}
          rowKey={(row) => row.id}
          rowClassName={(row) => isDirty(state.drafts[row.id], rowDraft(row)) ? "row-dirty" : undefined}
          searchText={(row) => [row.name, ...PRODUCT_ROLES.map((role) => String(row[role.field as keyof Category] ?? ""))].join(" ")}
          tableClassName="table--mobile-cards"
        />
      )}
    </div>
  );
}

export function AssetCategoryAccounts({ companyId, canEdit }: { companyId: number | null; canEdit: boolean }) {
  const accounts = useLoadAccounts(companyId);
  const state = useAccountRows<AssetCategory>(companyId, "/assets/categories/", assetRowDraft);
  const [openId, setOpenId] = useState<number | null>(null);
  // نتيجة الحفظ تُعرض في صف الفئة نفسه لا فوق الكارت: رسالة النجاح أو سبب
  // الرفض بعيدة عن الصف اللي المستخدم واقف عليه تُقرأ كأن الحفظ ضاع.
  const [noticeRow, setNoticeRow] = useState<number | null>(null);

  const save = async (row: AssetCategory) => {
    const draft = state.drafts[row.id] ?? {};
    state.setBusy(true);
    state.setNotice("");
    setNoticeRow(row.id);
    try {
      const result = await apiPatch<AssetCategory & { accounts_sync?: { updated: number; skipped: number } }>(
        `/assets/categories/${row.id}/?company=${companyId}`,
        Object.fromEntries(
          ASSET_ROLES.map((role) => [role.field, draft[role.field] ? Number(draft[role.field]) : null]),
        ),
      );
      const sync = result?.accounts_sync;
      state.setNotice(
        sync
          ? `تم الحفظ — تحدّث ${sync.updated} أصل على حسابات الفئة` +
              (sync.skipped ? `، و${sync.skipped} أصل محدد يدويًا لم يُمسّ.` : ".")
          : `تم حفظ حسابات الفئة «${row.name_ar}».`,
      );
      await state.reload();
    } catch (err) {
      state.setNotice(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      state.setBusy(false);
    }
  };

  const unlinkedState = useUnlinked(companyId, "/assets/categories");
  const unlinked = canEdit ? unlinkedState.rows : [];

  const adopt = async (payload: { account?: number; field?: string; all?: boolean }) => {
    state.setBusy(true);
    state.setNotice("");
    try {
      await apiPost(`/assets/categories/adopt/?company=${companyId}`, { company: companyId, ...payload });
      state.setNotice("تم ربط الحساب بفئة أصول جديدة — أي أصل تحتها ياخد الحساب تلقائيًا.");
      await state.reload();
      await unlinkedState.reload();
    } catch (err) {
      state.setNotice(err instanceof Error ? err.message : "تعذّر ربط الحساب");
    } finally {
      state.setBusy(false);
    }
  };

  // عمود الحفظ يظهر فقط لما يبقى فيه صف متغيّر: عمود «إجراءات» فاضي في كل
  // الصفوف كان بيترسم كصندوق أبيض فاضي على حافة الجدول (شكوى ٢٦/١٢).
  const anyDirty = state.rows.some((row) => isDirty(state.drafts[row.id], assetRowDraft(row)));

  if (state.loading || accounts.loading) return <Loading />;

  return (
    <div>
      <AccountLinkBanner
        title="حسابات أصول في دليل الحسابات مش مربوطة بأي فئة أصول"
        hint="الربط على مستوى الفئة: كل أصل جديد تحتها ياخد حساب الأصل ومجمع الإهلاك ومصروف الإهلاك وحسابي الاستبعاد تلقائيًا."
        accounts={unlinked}
        onAdd={(account) => adopt({ account: account.id, field: (account as UnlinkedRow).field })}
        onAddAll={() => adopt({ all: true })}
        busy={state.busy}
      />
      <ErrorBox message={state.error} />
      <DataTable<AssetCategory>
        columns={[
          {
            key: "name",
            header: "الفئة",
            text: true,
            render: (row) => {
              const missing = missingRoles(ASSET_ROLES, state.drafts[row.id], row as unknown as Record<string, unknown>);
              return (
                <>
                  <strong>{row.name_ar}</strong>
                  {missing.length ? <MissingBadge what="أصل" /> : null}
                  <span className="cell-sub">{row.code}</span>
                </>
              );
            },
          },
          {
            key: "accounts",
            header: "حسابات الفئة",
            render: (row) => (
              <LinkedSummary
                roles={ASSET_ROLES}
                draft={state.drafts[row.id] ?? assetRowDraft(row)}
                open={openId === row.id}
                onToggle={() => setOpenId(openId === row.id ? null : row.id)}
              />
            ),
          },
          ...(canEdit && anyDirty
            ? [{
                key: "actions",
                header: "إجراءات",
                render: (row: AssetCategory) =>
                  isDirty(state.drafts[row.id], assetRowDraft(row)) ? (
                    <>
                      <span className="dirty-dot" title="فيه تغيير غير محفوظ" />
                      <Button variant="primary" size="sm" type="button" disabled={state.busy} onClick={() => void save(row)}>
                        حفظ
                      </Button>
                    </>
                  ) : null,
              }]
            : []),
        ]}
        renderDetailRow={(row) =>
          openId === row.id ? (
            <>
              {noticeRow === row.id && state.notice ? (
                <p
                  className="muted"
                  data-testid={`asset-category-notice-${row.id}`}
                  style={{ margin: "0 0 0.5rem", whiteSpace: "normal" }}
                >
                  {state.notice}
                </p>
              ) : null}
              <p className="cell-sub" style={{ margin: "0 0 0.5rem", whiteSpace: "normal" }}>
                حسابات الأصل بتتحدد على الأصل <strong>قبل اقتنائه</strong>؛ بعد الاقتناء القيد مرحّل بالفعل،
                فالتصحيح بقيد إعادة تصنيف من{" "}
                <Link to="/accounting/journals/new">شاشة القيود</Link>.
              </p>
              <RoleGrid
              roles={ASSET_ROLES}
              draft={state.drafts[row.id]}
              accounts={accounts.data ?? []}
              disabled={!canEdit || state.busy}
              inheritedOf={(field) => (row as unknown as AssetCategory & { inherited_accounts?: Record<string, { code: string; name_ar: string; from_name: string }> }).inherited_accounts?.[field] ?? null}
              onChange={(field, value) => state.setDrafts((current) => ({
                ...current,
                [row.id]: { ...(current[row.id] ?? {}), [field]: value },
              }))}
              />
            </>
          ) : null
        }
        rows={state.rows}
        rowKey={(row) => row.id}
        rowClassName={(row) => isDirty(state.drafts[row.id], assetRowDraft(row)) ? "row-dirty" : undefined}
        searchText={(row) => [row.name_ar, row.code, ...ASSET_ROLES.map((role) => String(state.drafts[row.id]?.[role.field] ?? row[role.field as keyof AssetCategory] ?? ""))].join(" ")}
        tableClassName="table--mobile-cards"
      />
    </div>
  );
}

function useLoadAccounts(companyId: number | null) {
  const [data, setData] = useState<Account[] | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    if (!companyId) return;
    setLoading(true);
    apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`)
      .then((rows) => setData(Array.isArray(rows) ? rows : ((rows as { results?: Account[] }).results ?? [])))
      .catch(() => setData([]))
      .finally(() => setLoading(false));
  }, [companyId]);
  return { data, loading };
}
