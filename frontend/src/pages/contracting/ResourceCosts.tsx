import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { contractingApi, fmtMoney, type ProjectResourceCost } from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import { fmtDateDMY } from "../../dates";
import { POSTED_STATUS_AR, StatusPill, today, useContractingLookups, useRowFilter } from "./shared";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { DocumentChatter } from "../../components/DocumentChatter";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { fmtQty } from "../reports/format";

const KIND_AR: Record<string, string> = { LABOR: "عمالة", EQUIPMENT: "معدات" };

/**
 * تكاليف العمالة والمعدات على المشروع (M-024/ب).
 *
 * الساعات × سعر الساعة = الإجمالي، ويُصرف من الخزينة مقابل تكاليف
 * المشاريع (6300). الإجمالي يظهر محسوبًا قبل الحفظ حتى يرى المستخدم
 * الرقم الذي سيُصرف فعلًا.
 */
export default function ResourceCostsPage() {
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const canCreate = hasPerm("contracting:create");
  const canPost = hasPerm("contracting:post");
  const canReverse = hasPerm("contracting:reverse");
  const canDelete = hasPerm("contracting:delete");
  const { companyId, projects, branches, treasury } = useContractingLookups();
  const isNew = Boolean(useMatch("/contracting/resource-costs/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [historyFor, setHistoryFor] = useState<{ id: number; number?: string | null } | null>(null);

  const [branch, setBranch, defaultBranch] = useDefaultBranch();
  const [project, setProject] = useState("");
  const [kind, setKind] = useState("LABOR");
  const [description, setDescription] = useState("");
  const [hours, setHours] = useState("");
  const [rate, setRate] = useState("");
  const [costDate, setCostDate] = useState(today());
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [notes, setNotes] = useState("");
  const [projectFilter, setProjectFilter] = useState("");

  const list = useLoad<ProjectResourceCost[]>(
    () =>
      contractingApi.resourceCosts.list(companyId ?? 0, {
        project: projectFilter ? Number(projectFilter) : undefined,
      }),
    [companyId, projectFilter],
  );
  const { search, setSearch, filtered } = useRowFilter(list.data ?? []);
  const total = Number(hours || 0) * Number(rate || 0);

  const refresh = async () => {
    list.setData(
      await contractingApi.resourceCosts.list(companyId ?? 0, {
        project: projectFilter ? Number(projectFilter) : undefined,
      }),
    );
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      await contractingApi.resourceCosts.create({
        branch: Number(branch),
        project: Number(project),
        kind,
        description,
        hours: Number(hours),
        rate: Number(rate),
        cost_date: costDate,
        treasury_account: Number(treasuryAccount),
        notes: notes || "",
      });
      setBranch(defaultBranch);
      setProject("");
      setKind("LABOR");
      setDescription("");
      setHours("");
      setRate("");
      setCostDate(today());
      setTreasuryAccount("");
      setNotes("");
      await refresh();
      navigate("/contracting/resource-costs");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تسجيل التكلفة");
    } finally {
      setSaving(false);
    }
  };

  const act = async (it: ProjectResourceCost, action: "post" | "reverse") => {
    if (
      !window.confirm(
        action === "post"
          ? `ترحيل ${it.kind_display ?? KIND_AR[it.kind] ?? it.kind} ${it.number ?? it.id}: ` +
              `${it.description ?? "—"} — ${fmtMoney(it.amount)}؟ سيُصرف المبلغ من الخزينة على تكاليف المشروع.`
          : `عكس التكلفة ${it.number ?? it.id}؟ ستعود الحركة عكسية إلى الخزينة.`,
      )
    )
      return;
    setActionError(null);
    setBusyId(it.id);
    setBusyAction(action);
    try {
      if (action === "post") await contractingApi.resourceCosts.post(it.id);
      else await contractingApi.resourceCosts.reverse(it.id);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setBusyId(null);
      setBusyAction(null);
    }
  };

  const busy = (id: number, action: string) => busyId === id && busyAction === action;

  const remove = async (it: ProjectResourceCost) => {
    if (!window.confirm(`حذف التكلفة ${it.number ?? it.id}؟`)) return;
    try {
      await contractingApi.resourceCosts.remove(it.id);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر حذف التكلفة");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "تكلفة عمالة/معدات جديدة" : "تكاليف العمالة والمعدات"}
        subtitle={
          isNew
            ? "الساعات × سعر الساعة = الإجمالي — يُصرف من الخزينة على المشروع"
            : "عمالة ومعدات المشاريع بالساعات — تُحمَّل على تكاليف المشروع وتظهر في تقرير التكلفة"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/resource-costs">
            ← رجوع للقائمة
          </Link>
        </div>
      )}

      {isNew && canCreate && (
        <Card title="بيانات التكلفة">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>الفرع *</span>
              <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                <option value="">— اختر الفرع —</option>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={String(b.id)}>
                    {b.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>المشروع *</span>
              <select value={project} onChange={(e) => setProject(e.target.value)} required>
                <option value="">— اختر المشروع —</option>
                {(projects.data ?? []).map((p) => (
                  <option key={p.id} value={String(p.id)}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>النوع *</span>
              <select value={kind} onChange={(e) => setKind(e.target.value)} required>
                {Object.entries(KIND_AR).map(([code, label]) => (
                  <option key={code} value={code}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>البيان *</span>
              <input
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="مثال: نجار مسلح — ٢ عمال"
                required
              />
            </label>
            <label className="field">
              <span>الساعات *</span>
              <input
                type="number"
                step="0.01"
                min="0"
                value={hours}
                onChange={(e) => setHours(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>سعر الساعة *</span>
              <input
                type="number"
                step="0.0001"
                min="0"
                value={rate}
                onChange={(e) => setRate(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>الإجمالي</span>
              <input value={fmtMoney(total)} readOnly />
            </label>
            <label className="field">
              <span>التاريخ *</span>
              <DateInput value={costDate} onChange={(v) => setCostDate(v)} required />
            </label>
            <label className="field">
              <span>حساب الخزينة *</span>
              <select
                value={treasuryAccount}
                onChange={(e) => setTreasuryAccount(e.target.value)}
                required
              >
                <option value="">— اختر الحساب —</option>
                {(treasury.data ?? []).map((t) => (
                  <option key={t.id} value={String(t.id)}>
                    {t.name} — {fmtMoney(t.current_balance)}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={notes} onChange={(e) => setNotes(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "تسجيل التكلفة (مسودة)"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/resource-costs">
                رجوع للقائمة
              </Link>
            </div>
          </form>
          <ErrorBox message={formError} />
          <p className="muted small">
            الترحيل يصرف المبلغ من الخزينة على حساب تكاليف المشاريع (6300)، ويظهر في تقرير تكلفة المشروع
            كبند عمالة أو معدات منفصل.
          </p>
        </Card>
      )}

      {!isNew && (
        <>
          <Card>
            <div style={{ marginBottom: "0.75rem" }}>
              <CreateLink className="btn btn-primary" to="/contracting/resource-costs/new">
                + تكلفة عمالة/معدات
              </CreateLink>
            </div>
            <ErrorBox message={actionError} />
            <form
              className="form-grid"
              onSubmit={(e) => {
                e.preventDefault();
                void refresh();
              }}
            >
              <label className="field">
                <span>المشروع</span>
                <select value={projectFilter} onChange={(e) => setProjectFilter(e.target.value)}>
                  <option value="">— كل المشاريع —</option>
                  {(projects.data ?? []).map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
            </form>
            <ListFilters
              search={search}
              onSearchChange={setSearch}
              searchPlaceholder="ابحث بالرقم أو البيان أو المشروع…"
              count={filtered.length}
              onClear={() => setSearch("")}
            />
            {list.loading ? (
              <Loading />
            ) : list.error ? (
              <ErrorBox message={list.error} />
            ) : filtered.length === 0 ? (
              <EmptyState
                title={search.trim() ? "لا نتائج مطابقة للبحث." : "لا توجد تكاليف عمالة أو معدات بعد."}
              />
            ) : (
              <DataTable
                columns={[
                           { key: "c1", header: "الرقم", render: (it) => it.number ?? "—" },
                           {
                    key: "c2",
                    header: "النوع",
                    render: (it) => it.kind_display ?? KIND_AR[it.kind] ?? it.kind,
                  },
                           { key: "c7", header: "الإجمالي", numeric: true, render: (it) => fmtMoney(it.amount) },
                           {
                    key: "c8",
                    header: "التاريخ",
                    className: "nowrap",
                    render: (it) => fmtDateDMY(it.cost_date),
                  },
                           {
                    key: "c9",
                    header: "الحالة",
                    render: (it) => <StatusPill status={it.status} labels={POSTED_STATUS_AR} />,
                  },
                           {
                    key: "actions",
                    header: "إجراءات",
                    render: (it) => (
                      <RowActions
                        primary={
                          <>
                            {it.status === "DRAFT" && canPost && (
                              <Button
                                variant="outline-primary"
                                size="sm"
                                type="button"
                                disabled={busy(it.id, "post")}
                                onClick={() => void act(it, "post")}
                              >
                                {busy(it.id, "post") ? "جارٍ…" : "ترحيل"}
                              </Button>
                            )}
                            {it.status === "POSTED" && canReverse && (
                              <Button
                                variant="outline-danger"
                                size="sm"
                                type="button"
                                disabled={busy(it.id, "reverse")}
                                onClick={() => void act(it, "reverse")}
                              >
                                {busy(it.id, "reverse") ? "جارٍ…" : "عكس"}
                              </Button>
                            )}
                          </>
                        }
                      >
                        {it.status === "DRAFT" && canDelete && (
                          <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(it)}>
                            حذف
                          </Button>
                        )}
                        <Button
                          variant="outline-secondary"
                          size="sm"
                          type="button"
                          onClick={() => setHistoryFor(historyFor?.id === it.id ? null : it)}
                        >
                          {historyFor?.id === it.id ? "إخفاء السجل" : "سجل"}
                        </Button>
                        <Button
                          variant="outline-secondary"
                          size="sm"
                          type="button"
                          onClick={() => setExpandedId(expandedId === it.id ? null : it.id)}
                        >
                          {expandedId === it.id ? "إخفاء التفاصيل" : "التفاصيل"}
                        </Button>
                      </RowActions>
                    ),
                  },
                         ]}
                rows={filtered}
        renderDetailRow={(it) =>
          expandedId === it.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>البيان: <strong>{it.description}</strong></span>
            <span>المشروع: <strong>{it.project_name ?? "—"}</strong></span>
            <span>الساعات: <strong>{fmtQty(it.hours ?? 0)}</strong></span>
            <span>سعر الساعة: <strong>{fmtMoney(it.rate)}</strong></span>
          </div>
          ) : null
        }
                rowKey={(it) => it.id}
  tableClassName="table--mobile-cards"
/>
            )}
          </Card>
          {historyFor && (
            <Card title={`سجل التكلفة ${historyFor.number ?? historyFor.id}`}>
              <DocumentChatter endpoint={`/contracting/project-resource-costs/${historyFor.id}/history/`} />
            </Card>
          )}
        </>
      )}
    </div>
  );
}
