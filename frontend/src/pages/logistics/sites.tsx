// شاشة «المحافظات»: شجرة المواقع بثلاثة مستويات — محافظة ← مركز ← بلد.
//
// المستويات كلها من الخادم (/logistics/locations/tree/) في رد واحد، والإضافة
// والتعديل والحذف من نفس الشاشة على أي مستوى. الحذف محمي في الخادم: محافظة
// عليها مراكز أو مركز عليه بلاد أو بلد مستخدم في مستند لا يُحذف — والشاشة
// تعرض رسالة الخادم كما هي بدل ما تخمّن.
import { Fragment, useState } from "react";
import { apiDelete, apiGet, apiPatch, apiPost, companyIdOf } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { usePermissions } from "../../permissions";

type Node = { id: number; name: string; is_active: boolean };
type CenterNode = Node & { cities: Node[] };
type GovNode = Node & { centers: CenterNode[] };
type Tree = { governorates: GovNode[]; unassigned_cities: Node[] };

type AddTarget = { level: "center" | "city"; parent: number } | null;
type EditTarget = { level: "governorate" | "center" | "city"; id: number } | null;

const LEVEL_TITLE: Record<string, string> = {
  governorate: "محافظة",
  center: "مركز",
  city: "بلد",
};

export function SitesPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("logistics:create");
  const canEdit = hasPerm("logistics:edit");
  const canDelete = hasPerm("logistics:delete");

  const tree = useLoad<Tree>(
    () => apiGet<Tree>(`/logistics/locations/tree/?company=${companyId ?? 0}`),
    [companyId],
  );
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [govName, setGovName] = useState("");
  const [add, setAdd] = useState<AddTarget>(null);
  const [addName, setAddName] = useState("");
  const [edit, setEdit] = useState<EditTarget>(null);
  const [editName, setEditName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = async () => tree.setData(await apiGet<Tree>(`/logistics/locations/tree/?company=${companyId ?? 0}`));

  const run = async (fn: () => Promise<unknown>, message: string) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await fn();
      await reload();
      setNotice(message);
      setAdd(null);
      setAddName("");
      setEdit(null);
      setEditName("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "تعذّر الحفظ");
    } finally {
      setBusy(false);
    }
  };

  const addGovernorate = () =>
    run(() => apiPost("/logistics/governorates/", { name: govName.trim() }), `تمت إضافة المحافظة «${govName.trim()}»`).then(
      () => setGovName(""),
    );

  const addChild = () =>
    add &&
    run(
      () =>
        add.level === "center"
          ? apiPost("/logistics/centers/", { governorate: add.parent, name: addName.trim() })
          : apiPost("/logistics/cities/", { center: add.parent, name: addName.trim() }),
      add.level === "center" ? `تمت إضافة المركز «${addName.trim()}»` : `تمت إضافة البلد «${addName.trim()}»`,
    );

  const rename = () =>
    edit &&
    run(
      () =>
        apiPatch(`/logistics/${edit.level === "governorate" ? "governorates" : edit.level === "center" ? "centers" : "cities"}/${edit.id}/`, {
          name: editName.trim(),
        }),
      "تم حفظ الاسم",
    );

  const remove = (level: "governorate" | "center" | "city", node: Node) => {
    if (!window.confirm(`حذف ${LEVEL_TITLE[level]} «${node.name}»؟`)) return;
    const path = level === "governorate" ? "governorates" : level === "center" ? "centers" : "cities";
    void run(() => apiDelete(`/logistics/${path}/${node.id}/`), `تم حذف «${node.name}»`);
  };

  const toggle = (key: string) => setExpanded((current) => ({ ...current, [key]: !current[key] }));
  const isOpen = (key: string, forced = false) => forced || Boolean(expanded[key]);

  const nameCell = (node: Node, level: "governorate" | "center" | "city") => {
    if (edit && edit.id === node.id && edit.level === level) {
      return (
        <span className="tree-edit">
          <input
            autoFocus
            value={editName}
            onChange={(e) => setEditName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void rename();
              if (e.key === "Escape") setEdit(null);
            }}
          />
          <Button size="sm" variant="primary" onClick={() => void rename()} disabled={busy}>
            حفظ
          </Button>
          <Button size="sm" variant="secondary" onClick={() => setEdit(null)}>
            إلغاء
          </Button>
        </span>
      );
    }
    return <span className={`tree-name tree-name--${level}`}>{node.name}</span>;
  };

  const actions = (level: "governorate" | "center" | "city", node: Node) => (
    <span className="tree-actions">
      {level === "governorate" && canCreate && (
        <Button size="sm" variant="secondary" onClick={() => { setAdd({ level: "center", parent: node.id }); setAddName(""); }}>
          + مركز
        </Button>
      )}
      {level === "center" && canCreate && (
        <Button size="sm" variant="secondary" onClick={() => { setAdd({ level: "city", parent: node.id }); setAddName(""); }}>
          + بلد
        </Button>
      )}
      {canEdit && (
        <Button
          size="sm"
          variant="secondary"
          onClick={() => {
            setEdit({ level, id: node.id });
            setEditName(node.name);
          }}
        >
          تعديل
        </Button>
      )}
      {canDelete && (
        <Button size="sm" variant="outline-danger" onClick={() => remove(level, node)} disabled={busy}>
          حذف
        </Button>
      )}
    </span>
  );

  const addRow = (level: "center" | "city", parent: number) =>
    add && add.parent === parent && add.level === level ? (
      <tr className="tree-add-row">
        <td colSpan={3}>
          <span className="tree-edit">
            <span className="muted small">{level === "center" ? "مركز جديد داخل هذه المحافظة" : "بلد جديد داخل هذا المركز"}</span>
            <input
              autoFocus
              value={addName}
              placeholder={level === "center" ? "اسم المركز" : "اسم البلد"}
              onChange={(e) => setAddName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void addChild();
                if (e.key === "Escape") setAdd(null);
              }}
            />
            <Button size="sm" variant="primary" onClick={() => void addChild()} disabled={busy}>
              حفظ
            </Button>
            <Button size="sm" variant="secondary" onClick={() => setAdd(null)}>
              إلغاء
            </Button>
          </span>
        </td>
      </tr>
    ) : null;

  if (tree.loading && !tree.data) return <Loading />;

  const governorates = tree.data?.governorates ?? [];
  const unassigned = tree.data?.unassigned_cities ?? [];

  return (
    <div>
      <PageHeader
        title="المحافظات"
        subtitle="شجرة المواقع: محافظة ← مركز ← بلد. الإضافة والتعديل والحذف من هنا على أي مستوى، والبلد المستخدم في مستند لا يُحذف."
      />
      <ErrorBox message={error ?? tree.error ?? null} />
      {notice && <div className="success-box">{notice}</div>}

      <Card title="إضافة محافظة">
        <form
          className="form-grid"
          onSubmit={(e) => {
            e.preventDefault();
            void addGovernorate();
          }}
        >
          <label>
            اسم المحافظة
            <input required value={govName} onChange={(e) => setGovName(e.target.value)} placeholder="مثال: الغربية" />
          </label>
          <div className="form-actions">
            <Button type="submit" variant="primary" disabled={busy || !govName.trim()}>
              إضافة محافظة
            </Button>
          </div>
        </form>
      </Card>

      <Card title="شجرة المواقع">
        <div className="tree-wrap">
          <table className="table tree-table">
            <thead>
              <tr>
                <th>الموقع</th>
                <th className="tree-count-col">داخلها</th>
                <th className="tree-actions-col">إجراءات</th>
              </tr>
            </thead>
            <tbody>
              {governorates.length === 0 && unassigned.length === 0 && (
                <tr>
                  <td colSpan={3} className="muted">
                    لا مواقع بعد — أضف أول محافظة من الأعلى.
                  </td>
                </tr>
              )}
              {governorates.map((gov) => {
                const open = isOpen(`gov-${gov.id}`);
                return (
                  <Fragment key={`gov-${gov.id}`}>
                    <tr className="tree-row tree-row--governorate">
                      <td>
                        <button type="button" className="tree-toggle" onClick={() => toggle(`gov-${gov.id}`)} aria-label="فتح/طي">
                          {open ? "▾" : "◂"}
                        </button>
                        {nameCell(gov, "governorate")}
                      </td>
                      <td className="tree-count-col">{gov.centers.length} مركز</td>
                      <td className="tree-actions-col">{actions("governorate", gov)}</td>
                    </tr>
                    {open &&
                      gov.centers.map((center) => {
                        const centerOpen = isOpen(`center-${center.id}`);
                        return (
                          <Fragment key={`center-${center.id}`}>
                            <tr className="tree-row tree-row--center">
                              <td>
                                <span className="tree-indent" />
                                <button
                                  type="button"
                                  className="tree-toggle"
                                  onClick={() => toggle(`center-${center.id}`)}
                                  aria-label="فتح/طي"
                                >
                                  {centerOpen ? "▾" : "◂"}
                                </button>
                                {nameCell(center, "center")}
                              </td>
                              <td className="tree-count-col">{center.cities.length} بلد</td>
                              <td className="tree-actions-col">{actions("center", center)}</td>
                            </tr>
                            {centerOpen &&
                              center.cities.map((city) => (
                                <tr key={`city-${city.id}`} className="tree-row tree-row--city">
                                  <td>
                                    <span className="tree-indent tree-indent--two" />
                                    {nameCell(city, "city")}
                                  </td>
                                  <td className="tree-count-col" />
                                  <td className="tree-actions-col">{actions("city", city)}</td>
                                </tr>
                              ))}
                            {centerOpen && addRow("city", center.id)}
                          </Fragment>
                        );
                      })}
                    {open && addRow("center", gov.id)}
                  </Fragment>
                );
              })}
              {unassigned.length > 0 && (
                <>
                  <tr className="tree-row tree-row--orphans">
                    <td colSpan={3}>
                      <span className="tree-name tree-name--governorate">بلاد بلا مركز</span>
                      <span className="muted small"> — بلاد مسجَّلة قبل الشجرة، اربطها بمركز أو احذفها</span>
                    </td>
                  </tr>
                  {unassigned.map((city) => (
                    <tr key={`orphan-${city.id}`} className="tree-row tree-row--city">
                      <td>
                        <span className="tree-indent" />
                        {nameCell(city, "city")}
                      </td>
                      <td className="tree-count-col" />
                      <td className="tree-actions-col">{actions("city", city)}</td>
                    </tr>
                  ))}
                </>
              )}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
