import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { contractingApi, fmtMoney, type MaterialLoss } from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import { fmtDateDMY } from "../../dates";
import { POSTED_STATUS_AR, StatusPill, today, useContractingLookups, useRowFilter } from "./shared";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { RowActions } from "../../components/RowActions";
import { DocumentChatter } from "../../components/DocumentChatter";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { fmtQty } from "../reports/format";
import { SearchSelect } from "../../components/SearchSelect";

/** أسباب الإتلاف/الفاقد — مطابقة لـ MaterialLoss.Reason في الخادم. */
const REASON_AR: Record<string, string> = {
  DAMAGE: "تلف",
  LOSS: "فاقد",
  THEFT: "سرقة",
  EXPIRY: "انتهاء صلاحية",
};

/**
 * إتلاف وفاقد مواد (M-024/أ).
 *
 * الخروج من المخزون له سبب مكتوب، والقيد يذهب إلى 6300 لو الفاقد على
 * مشروع أو 5200 «فروقات جرد المخزون» لو مستودع عام — الشاشة تقول ذلك
 * صراحةً قبل الترحيل حتى لا يختار المستخدم مشروعًا بلا قصد.
 */
export default function MaterialLossesPage() {
  const [journalFor, setJournalFor] = useState<number | null>(null);

  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const canCreate = hasPerm("contracting:create");
  const canPost = hasPerm("contracting:post");
  const canReverse = hasPerm("contracting:reverse");
  const canDelete = hasPerm("contracting:delete");
  const { companyId, projects, branches, products } = useContractingLookups();
  const isNew = Boolean(useMatch("/contracting/material-losses/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [historyFor, setHistoryFor] = useState<{ id: number; number?: string | null } | null>(null);

  const [branch, setBranch, defaultBranch] = useDefaultBranch();
  const [project, setProject] = useState("");
  const [product, setProduct] = useState("");
  const [quantity, setQuantity] = useState("");
  const [reason, setReason] = useState("DAMAGE");
  const [lossDate, setLossDate] = useState(today());
  const [notes, setNotes] = useState("");
  const [projectFilter, setProjectFilter] = useState("");

  const list = useLoad<MaterialLoss[]>(
    () =>
      contractingApi.materialLosses.list(companyId ?? 0, {
        project: projectFilter ? Number(projectFilter) : undefined,
      }),
    [companyId, projectFilter],
  );
  const { search, setSearch, filtered } = useRowFilter(list.data ?? []);

  const refresh = async () => {
    list.setData(
      await contractingApi.materialLosses.list(companyId ?? 0, {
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
      await contractingApi.materialLosses.create({
        branch: Number(branch),
        project: project ? Number(project) : null,
        product: Number(product),
        quantity: Number(quantity),
        reason,
        loss_date: lossDate,
        notes: notes || "",
      });
      setBranch(defaultBranch);
      setProject("");
      setProduct("");
      setQuantity("");
      setReason("DAMAGE");
      setLossDate(today());
      setNotes("");
      await refresh();
      navigate("/contracting/material-losses");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تسجيل المستند");
    } finally {
      setSaving(false);
    }
  };

  const act = async (it: MaterialLoss, action: "post" | "reverse") => {
    const onProject = Boolean(it.project);
    if (
      !window.confirm(
        action === "post"
          ? `ترحيل ${it.reason_display ?? REASON_AR[it.reason] ?? it.reason} ${it.number ?? it.id}: ` +
              `${it.product_name ?? "الصنف"} × ${it.quantity}؟ ` +
              (onProject
                ? "سيخرج المخزون وتُحمَّل التكلفة على المشروع (6300)."
                : "سيخرج المخزون على فروقات جرد المخزون (5200).")
          : `عكس المستند ${it.number ?? it.id}؟ سيعود المخزون ويُعكس القيد.`,
      )
    )
      return;
    setActionError(null);
    setBusyId(it.id);
    setBusyAction(action);
    try {
      if (action === "post") await contractingApi.materialLosses.post(it.id);
      else await contractingApi.materialLosses.reverse(it.id);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setBusyId(null);
      setBusyAction(null);
    }
  };

  const busy = (id: number, action: string) => busyId === id && busyAction === action;

  const remove = async (it: MaterialLoss) => {
    if (!window.confirm(`حذف المستند ${it.number ?? it.id}؟`)) return;
    try {
      await contractingApi.materialLosses.remove(it.id);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر حذف المستند");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "إتلاف/فاقد مواد جديد" : "إتلاف وفاقد المواد"}
        subtitle={
          isNew
            ? "سبب مكتوب + صنف وكمية — التكلفة تُحسب من المخزون عند الترحيل"
            : "خروج مخزون بتكلفته بسبب مصنَّف: تلف · فاقد · سرقة · انتهاء صلاحية"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/material-losses">
            ← رجوع للقائمة
          </Link>
        </div>
      )}

      {isNew && canCreate && (
        <Card title="بيانات المستند">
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
              <span>المشروع (اختياري)</span>
              <select value={project} onChange={(e) => setProject(e.target.value)}>
                <option value="">— مستودع عام —</option>
                {(projects.data ?? []).map((p) => (
                  <option key={p.id} value={String(p.id)}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الصنف *</span>
              <SearchSelect
                bare
                required
                ariaLabel="الصنف"
                value={product}
                onChange={setProduct}
                emptyLabel="— اختر الصنف —"
                placeholder="اسم الصنف أو كوده"
                options={(products.data ?? []).map((p) => ({
                  value: String(p.id),
                  label: p.name,
                  code: p.sku,
                }))}
              />
            </label>
            <label className="field">
              <span>الكمية *</span>
              <input
                type="number"
                step="0.001"
                min="0"
                value={quantity}
                onChange={(e) => setQuantity(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>السبب *</span>
              <select value={reason} onChange={(e) => setReason(e.target.value)} required>
                {Object.entries(REASON_AR).map(([code, label]) => (
                  <option key={code} value={code}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>التاريخ *</span>
              <DateInput value={lossDate} onChange={(v) => setLossDate(v)} required />
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={notes} onChange={(e) => setNotes(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "تسجيل المستند (مسودة)"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/material-losses">
                رجوع للقائمة
              </Link>
            </div>
          </form>
          <ErrorBox message={formError} />
          <p className="muted small">
            التكلفة تُحسب من طبقات المخزون عند الترحيل. الفاقد على مشروع يُحمَّل على تكاليف المشاريع (6300)،
            والفاقد في مستودع عام على فروقات جرد المخزون (5200).
          </p>
        </Card>
      )}

      {!isNew && (
        <>
          <Card>
            <div style={{ marginBottom: "0.75rem" }}>
              <CreateLink className="btn btn-primary" to="/contracting/material-losses/new">
                + إتلاف/فاقد جديد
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
              searchPlaceholder="ابحث بالرقم أو الصنف أو السبب…"
              count={filtered.length}
              onClear={() => setSearch("")}
            />
            {list.loading ? (
              <Loading />
            ) : list.error ? (
              <ErrorBox message={list.error} />
            ) : filtered.length === 0 ? (
              <EmptyState title={search.trim() ? "لا نتائج مطابقة للبحث." : "لا توجد مستندات إتلاف/فاقد بعد."} />
            ) : (
              <DataTable
                columns={[
                           { key: "c1", header: "الرقم", render: (it) => it.number ?? "—" },
                           {
                    key: "c2",
                    header: "السبب",
                    render: (it) => it.reason_display ?? REASON_AR[it.reason] ?? it.reason,
                  },
                           {
                    key: "c5",
                    header: "إجمالي التكلفة",
                    numeric: true,
                    render: (it) => fmtMoney(it.total_cost),
                  },
                           {
                    key: "c7",
                    header: "التاريخ",
                    className: "nowrap",
                    render: (it) => fmtDateDMY(it.loss_date),
                  },
                           {
                    key: "c8",
                    header: "الحالة",
                    render: (it) => (
                      <>
                        <StatusPill status={it.status} labels={POSTED_STATUS_AR} />
                        {it.journal_entry ? (
                          <div>
                            <JournalInlineLink
                              number={it.journal_number}
                              onClick={() => setJournalFor(Number(it.journal_entry))}
                            />
                          </div>
                        ) : null}
                      </>
                    ),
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
            <span>الصنف: <strong>{it.product_name ?? it.product}</strong></span>
            <span>الكمية: <strong>{fmtQty(it.quantity ?? 0)}</strong></span>
            <span>المشروع: <strong>{it.project_name ?? "مستودع عام"}</strong></span>
          </div>
          ) : null
        }
                rowKey={(it) => it.id}
  tableClassName="table--mobile-cards"
/>
            )}
          </Card>
          {historyFor && (
            <Card title={`سجل المستند ${historyFor.number ?? historyFor.id}`}>
              <DocumentChatter endpoint={`/contracting/material-losses/${historyFor.id}/history/`} />
            </Card>
          )}
        </>
      )}
      {/* كارت القيد شقيق للـCard مش جوّه بلوك السجل: اللينك لازم يفتح القيد
          لوحده من غير ما المستخدم يفتح السجل الأول. */}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد فاقد المواد" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}
