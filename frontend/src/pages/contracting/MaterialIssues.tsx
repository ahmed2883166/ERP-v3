import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  contractingApi,
  fmtMoney,
  type MaterialIssue,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import { fmtDateDMY } from "../../dates";
import {
  POSTED_STATUS_AR,
  StatusPill,
  today,
  useContractingLookups,
  useRowFilter,
} from "./shared";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { RowActions } from "../../components/RowActions";
import { DocumentChatter } from "../../components/DocumentChatter";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { fmtQty } from "../reports/format";
import { SearchSelect } from "../../components/SearchSelect";

export default function MaterialIssuesPage() {
  const [journalFor, setJournalFor] = useState<number | null>(null);

  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const canCreate = hasPerm("contracting:create");
  const canPost = hasPerm("contracting:post");
  const canReverse = hasPerm("contracting:reverse");
  const canDelete = hasPerm("contracting:delete");
  const { companyId, projects, branches, products } = useContractingLookups();
  // شاشتان: قائمة الصرفيات ومسار تسجيل صرفية.
  const isNew = Boolean(useMatch("/contracting/material-issues/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  // المستند المعروض سجله — السجل يُفتح تحت القائمة بنفس نمط شاشة الفواتير.
  const [historyFor, setHistoryFor] = useState<{ id: number; number?: string | null } | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [branch, setBranch, defaultBranch] = useDefaultBranch();
  const [project, setProject] = useState("");
  const [product, setProduct] = useState("");
  const [quantity, setQuantity] = useState("");
  // مخزن الصرف: اختياري — بلا اختيار يُصرف من المخزن الافتراضي للفرع.
  const [warehouse, setWarehouse] = useState("");
  const [issueDate, setIssueDate] = useState(today());
  const [notes, setNotes] = useState("");
  const [projectFilter, setProjectFilter] = useState("");

  const warehouses = useLoad<{ id: number; name: string }[]>(
    () =>
      branch
        ? apiGet<{ id: number; name: string }[]>(`/warehouses/warehouses/?company=${companyId}&branch=${branch}`)
        : Promise.resolve([] as { id: number; name: string }[]),
    [companyId, branch],
  );

  const list = useLoad<MaterialIssue[]>(
    () =>
      contractingApi.materialIssues.list(companyId ?? 0, {
        project: projectFilter ? Number(projectFilter) : undefined,
      }),
    [companyId, projectFilter],
  );
  const { search, setSearch, filtered } = useRowFilter(list.data ?? []);

  const refresh = async () => {
    list.setData(
      await contractingApi.materialIssues.list(companyId ?? 0, {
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
      await contractingApi.materialIssues.create({
        branch: Number(branch),
        project: Number(project),
        product: Number(product),
        quantity: Number(quantity),
        warehouse: warehouse ? Number(warehouse) : null,
        issue_date: issueDate,
        notes: notes || "",
      });
      setBranch(defaultBranch);
      setProject("");
      setProduct("");
      setQuantity("");
      setWarehouse("");
      setIssueDate(today());
      setNotes("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/contracting/material-issues");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تسجيل الصرفية");
    } finally {
      setSaving(false);
    }
  };

  const act = async (it: MaterialIssue, action: "post" | "reverse") => {
    if (
      !window.confirm(
        action === "post"
          ? `ترحيل الصرفية ${it.number ?? it.id}: ${it.product_name ?? "الصنف"} × ${it.quantity}` +
              (it.project_name ? ` على مشروع ${it.project_name}` : "") +
              "؟ الترحيل يخصم المخزون ويسجل التكلفة على المشروع."
          : `عكس الصرفية ${it.number ?? it.id}؟ سيعود المخزون وتُعكس تكلفتها على المشروع بقيد عكسي.`,
      )
    )
      return;
    setActionError(null);
    setBusyId(it.id);
    setBusyAction(action);
    try {
      if (action === "post") await contractingApi.materialIssues.post(it.id);
      else await contractingApi.materialIssues.reverse(it.id);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setBusyId(null);
      setBusyAction(null);
    }
  };

  const busy = (id: number, action: string) => busyId === id && busyAction === action;

  const remove = async (it: MaterialIssue) => {
    if (!window.confirm(`حذف الصرفية ${it.number ?? it.id}؟`)) return;
    try {
      await contractingApi.materialIssues.remove(it.id);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر حذف الصرفية");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "صرفية مواد جديدة" : "صرفيات المواد"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "صرف مواد من المخزون لمشروع — بتكلفة محرك الجرد المستمر"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/material-issues">← رجوع للقائمة</Link>
        </div>
      )}

      {isNew && canCreate && (
        <Card title="بيانات الصرفية">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>الفرع *</span>
              <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                <option value="">— اختر الفرع —</option>
                {(branches.data ?? []).map((b) => (
                  <option key={b.id} value={String(b.id)}>{b.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>المشروع *</span>
              <select value={project} onChange={(e) => setProject(e.target.value)} required>
                <option value="">— اختر المشروع —</option>
                {(projects.data ?? []).map((p) => (
                  <option key={p.id} value={String(p.id)}>{p.name}</option>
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
              <span>مخزن الصرف</span>
              <select value={warehouse} onChange={(e) => setWarehouse(e.target.value)}>
                <option value="">— المخزن الافتراضي للفرع —</option>
                {(warehouses.data ?? []).map((w) => (
                  <option key={w.id} value={String(w.id)}>{w.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الكمية *</span>
              <input type="number" step="0.001" min="0" value={quantity} onChange={(e) => setQuantity(e.target.value)} required />
            </label>
            <label className="field">
              <span>التاريخ *</span>
              <DateInput value={issueDate} onChange={(v) => setIssueDate(v)} required />
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={notes} onChange={(e) => setNotes(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "تسجيل الصرفية (مسودة)"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/material-issues">رجوع للقائمة</Link>
            </div>
          </form>
          <ErrorBox message={formError} />
          <p className="muted small">تكلفة الوحدة والإجمالي تُحسب من المخزون عند الترحيل — لا تُدخل يدويًا.</p>
        </Card>
      )}

      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/contracting/material-issues/new">+ صرفية مواد جديدة</CreateLink>
        </div>
        <ErrorBox message={actionError} />
        <form className="form-grid" onSubmit={(e) => { e.preventDefault(); void refresh(); }}>
          <label className="field">
            <span>المشروع</span>
            <select value={projectFilter} onChange={(e) => setProjectFilter(e.target.value)}>
              <option value="">— كل المشاريع —</option>
              {(projects.data ?? []).map((p) => (
                <option key={p.id} value={String(p.id)}>{p.name}</option>
              ))}
            </select>
          </label>
        </form>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الإذن أو المشروع…"
          count={filtered.length}
          onClear={() => setSearch("")}
        />
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : filtered.length === 0 ? (
          <EmptyState
            title={search.trim() ? "لا نتائج مطابقة للبحث." : "لا توجد صرفيات مواد بعد."}
          />
        ) : (
          <DataTable
            columns={[
                       { key: "c1", header: "الرقم", render: (it) => it.number ?? "—" },
                       { key: "c2", header: "المشروع", render: (it) => it.project_name ?? "—" },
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
                render: (it) => fmtDateDMY(it.issue_date),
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
                          <Button variant="outline-primary" size="sm" type="button" disabled={busy(it.id, "post")} onClick={() => void act(it, "post")}>
                            {busy(it.id, "post") ? "جارٍ…" : "ترحيل"}
                          </Button>
                        )}
                        {it.status === "POSTED" && canReverse && (
                          <Button variant="outline-danger" size="sm" type="button" disabled={busy(it.id, "reverse")} onClick={() => void act(it, "reverse")}>
                            {busy(it.id, "reverse") ? "جارٍ…" : "عكس"}
                          </Button>
                        )}
                        {(it.status === "POSTED" || it.status === "REVERSED") && (
                          <Link
                            className="btn btn-outline-secondary btn-sm"
                            to={`/contracting/material-issue-returns?issue=${it.id}`}
                          >
                            {canReverse && it.status === "POSTED" && Number(it.remaining_quantity ?? it.quantity) > 0
                              ? "مرتجع جزئي"
                              : "المرتجعات"}
                          </Link>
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
            <span>المتبقي: <strong>{fmtQty(it.remaining_quantity ?? it.quantity ?? 0)}</strong></span>
          </div>
          ) : null
        }
            rowKey={(it) => it.id}
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
      {historyFor && (
        <Card title={`سجل صرفية المواد ${historyFor.number ?? historyFor.id}`}>
          <DocumentChatter
            endpoint={`/contracting/material-issues/${historyFor.id}/history/`}
          />
        </Card>
      )}
        </>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد صرف المواد" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}
