// المخازن ومواقع التخزين: إنشاء/تعديل مخزن + تعيين الافتراضي + إدارة المواقع الهرمية.
import { useState, type FormEvent } from "react";
import { useBusyGuard } from "../../hooks/useBusyGuard";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  type Branch,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { CreatePermissionNotice, DataTable, Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { useLookups } from "../commercial";
import {
  KIND_AR,
  warehousesApi,
  type StorageLocation,
  type Warehouse,
} from "./api";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { RowActions } from "../../components/RowActions";
import { StatusBadge } from "../../components/ui";

export default function WarehousesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("warehouses:create");
  const canEdit = hasPerm("warehouses:edit");
  const canDelete = hasPerm("warehouses:delete");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/warehouses/warehouses/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [branchFilter, setBranchFilter] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [branch, setBranch] = useDefaultBranch();
  const [isTransit, setIsTransit] = useState(false);
  const [isDefault, setIsDefault] = useState(false);
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [locCode, setLocCode] = useState("");
  const [locName, setLocName] = useState("");
  const [locKind, setLocKind] = useState<"ZONE" | "SHELF" | "BIN">("SHELF");
  const [locParent, setLocParent] = useState("");
  const [locError, setLocError] = useState<string | null>(null);
  // بند ٦٦: موقع المخزن كان يُنشأ مرتين بضغطتين.
  const { busy: locBusy, guard: guardLoc } = useBusyGuard();

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (branchFilter) q.set("branch", branchFilter);
    return `/warehouses/warehouses/?${q.toString()}`;
  };
  const warehouses = useLoad<Warehouse[]>(() => apiGet<Warehouse[]>(listUrl()), [
    companyId,
    debouncedSearch,
    branchFilter,
  ], listUrl());
  const reload = async () => {
    warehouses.setData(await apiGet<Warehouse[]>(listUrl()));
  };

  const locations = useLoad<StorageLocation[]>(
    () =>
      expandedId == null
        ? Promise.resolve([])
        : warehousesApi.locations(companyId, expandedId),
    [companyId, expandedId],
  );
  const reloadLocations = async () => {
    if (expandedId == null) return;
    locations.setData(await warehousesApi.locations(companyId, expandedId));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!code.trim() || !name.trim() || !branch) {
      return setFormError("أدخل كود المخزن واسمه والفرع.");
    }
    setFormError(null);
    setSaving(true);
    try {
      // is_default للقراءة فقط في الـAPI: يُعيَّن بأكشن set-default
      // بعد الإنشاء، لا بحقل يُرسل مع الطلب.
      const created = await warehousesApi.create({
        company: companyId,
        branch: Number(branch),
        code: code.trim(),
        name: name.trim(),
        is_transit: isTransit,
      });
      if (isDefault && created?.id) {
        await warehousesApi.setDefault(created.id);
      }
      setCode("");
      setName("");
      setIsTransit(false);
      setIsDefault(false);
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/warehouses/warehouses");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر إنشاء المخزن.");
    } finally {
      setSaving(false);
    }
  };

  const submitLocation = async (e: FormEvent) => {
    e.preventDefault();
    if (expandedId == null || !companyId) return;
    if (!locCode.trim() || !locName.trim()) {
      return setLocError("أدخل كود الموقع واسمه.");
    }
    setLocError(null);
    await guardLoc(async () => {
    try {
      await warehousesApi.createLocation({
        company: companyId,
        warehouse: expandedId,
        parent: locParent ? Number(locParent) : null,
        code: locCode.trim(),
        name: locName.trim(),
        kind: locKind,
      });
      setLocCode("");
      setLocName("");
      setLocParent("");
      await reloadLocations();
      await reload();
    } catch (err) {
      setLocError(err instanceof Error ? err.message : "تعذر إنشاء الموقع.");
    }
    });
  };

  const branches = (lookups.branches.data ?? []) as Branch[];

  return (
    <div>
      <PageHeader
        title={isNew ? "مخزن جديد" : "المخازن"}
        subtitle={
          isNew
            ? canCreate
              ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
              : undefined
            : "مخازن كل فرع ومواقع التخزين داخلها — المخزن الافتراضي يستقبل كل الحركات بلا مخزن محدد"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/warehouses/warehouses">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && !canCreate && (
        <CreatePermissionNotice
          subject="مخازن"
          permission="warehouses:create"
          returnTo="/warehouses/warehouses"
        />
      )}
      {isNew && canCreate && (
        <Card title="بيانات المخزن">
          <form onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>الفرع</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)}>
                  <option value="">— اختر الفرع —</option>
                  {branches.map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>الكود</span>
                <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="مثال: MAIN" />
              </label>
              <label className="field">
                <span>الاسم</span>
                <input value={name} onChange={(e) => setName(e.target.value)} placeholder="مثال: المخزن الرئيسي" />
              </label>
              <label className="field">
                <span>مخزن عابر (ترانزيت)</span>
                <input type="checkbox" checked={isTransit} onChange={(e) => setIsTransit(e.target.checked)} />
              </label>
              <label className="field">
                <span>افتراضي للفرع</span>
                <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
              </label>
            </div>
            {formError && <ErrorBox message={formError} />}
            <Button variant="primary" type="submit" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : "إنشاء المخزن"}
            </Button>
              <Link className="btn btn-outline-secondary" to="/warehouses/warehouses">رجوع للقائمة</Link>
          </form>
        </Card>
      )}
      {!isNew && (
        <>
      <Card title="المخازن">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/warehouses/warehouses/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بالكود أو الاسم…"
          count={(warehouses.data ?? []).length}
          onClear={() => {
            setSearch("");
            setBranchFilter("");
          }}
        />
        <div className="form-grid">
          <label className="field">
            <span>الفرع</span>
            <select value={branchFilter} onChange={(e) => setBranchFilter(e.target.value)}>
              <option value="">— كل الفروع —</option>
              {branches.map((b) => (
                <option key={b.id} value={String(b.id)}>
                  {b.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        {warehouses.loading ? (
          <Loading />
        ) : warehouses.error ? (
          <ErrorBox message={warehouses.error} />
        ) : (warehouses.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد مخازن بعد — أنشئ المخزن الرئيسي لكل فرع." />
        ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rows={warehouses.data ?? []}
            rowKey={(r) => r.id}
            columns={[
              { key: "c0", header: "الكود", width: "6rem", render: (r) => r.code },
              {
                // «الفرع» و«عابر» و«افتراضي» كانوا ثلاثة أعمدة (20rem) تخرج
                // الجدول عن الحاوية عند 1024؛ بقوا سطرًا ثانويًا تحت الاسم.
                key: "c1",
                header: "الاسم",
                emphasis: "name",
                render: (r) => (
                  <>
                    {r.name}
                    {r.is_default ? <StatusBadge tone="green">افتراضي</StatusBadge> : null}
                    {r.is_transit ? <StatusBadge tone="blue">عابر</StatusBadge> : null}
                  </>
                ),
                secondary: (r) => r.branch_name ?? "—",
              },
              { key: "c5", header: "المواقع", numeric: true, width: "5rem", render: (r) => r.locations_count ?? 0 },
              {
                key: "actions",
                header: "إجراءات",
                render: (r) => (
                  <>
<RowActions
                          primary={
                            <Button variant="outline-secondary" size="sm" type="button" onClick={() => setExpandedId(expandedId === r.id ? null : r.id)}
                            >
                              {expandedId === r.id ? "إخفاء المواقع" : "المواقع"}
                            </Button>
                          }
                        >
                          {canEdit && !r.is_default && (
                            <Button variant="outline-secondary" size="sm" type="button" onClick={async () => {
                                await warehousesApi.setDefault(r.id);
                                await reload();
                              }}
                            >
                              تعيين افتراضيًا
                            </Button>
                          )}
                          {canDelete && (
                            <Button variant="outline-danger" size="sm" type="button" onClick={async () => {
                                if (!window.confirm(`حذف المخزن ${r.name}؟`)) return;
                                await warehousesApi.remove(r.id);
                                await reload();
                              }}
                            >
                              حذف
                            </Button>
                          )}
                        </RowActions>
                  </>
                ),
              },
            ]}
            renderDetailRow={(r) =>
              expandedId === r.id ? (
                <>
<div style={{ whiteSpace: "normal", maxWidth: "100%" }}>
<h4>مواقع التخزين — {r.name}</h4>
                          {locations.loading ? (
                            <Loading />
                          ) : locations.error ? (
                            <ErrorBox message={locations.error} />
                          ) : (locations.data ?? []).length === 0 ? (
                            <EmptyState title="لا توجد مواقع بعد." />
                          ) : (
                            <div>
                              {(locations.data ?? []).map((loc) => (
                                <div key={loc.id} style={{ padding: "0.3rem 0", overflowWrap: "anywhere" }}>
                                  <div>{loc.full_path ?? loc.code}</div>
                                  <div className="muted">
                                    {loc.name} · {KIND_AR[loc.kind] ?? loc.kind}
                                  </div>
                                </div>
                              ))}
                            </div>
                          )}
                          {canCreate && (
                            <form onSubmit={submitLocation}>
                              <div className="form-grid">
                                <label className="field">
                                  <span>كود الموقع</span>
                                  <input value={locCode} onChange={(e) => setLocCode(e.target.value)} />
                                </label>
                                <label className="field">
                                  <span>اسم الموقع</span>
                                  <input value={locName} onChange={(e) => setLocName(e.target.value)} />
                                </label>
                                <label className="field">
                                  <span>النوع</span>
                                  <select
                                    value={locKind}
                                    onChange={(e) =>
                                      setLocKind(e.target.value as "ZONE" | "SHELF" | "BIN")
                                    }
                                  >
                                    <option value="ZONE">منطقة</option>
                                    <option value="SHELF">رف</option>
                                    <option value="BIN">خانة</option>
                                  </select>
                                </label>
                                <label className="field">
                                  <span>الموقع الأب (اختياري)</span>
                                  <select value={locParent} onChange={(e) => setLocParent(e.target.value)}>
                                    <option value="">— بلا أب —</option>
                                    {(locations.data ?? []).map((loc) => (
                                      <option key={loc.id} value={String(loc.id)}>
                                        {loc.code} — {loc.name}
                                      </option>
                                    ))}
                                  </select>
                                </label>
                              </div>
                              {locError && <ErrorBox message={locError} />}
                              <Button variant="primary" type="submit" disabled={locBusy}>
                                {locBusy ? "جارٍ الإضافة…" : "إضافة الموقع"}
                              </Button>
                            </form>
                          )}
                </div>
</>
              ) : null
            }
          />
        )}
      </Card>
        </>
      )}
    </div>
  );
}
