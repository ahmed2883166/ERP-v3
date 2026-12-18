import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  contractingApi,
  costCentersApi,
  fmtMoney,
  type CostCenter,
  type DirectExpense,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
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
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";

export default function ExpensesPage() {
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("contracting:post");
  const canReverse = hasPerm("contracting:reverse");
  const { companyId, projects, branches, treasury } = useContractingLookups();
  // شاشتان: قائمة المصروفات ومسار تسجيل مصروف.
  const isNew = Boolean(useMatch("/contracting/expenses/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [branch, setBranch, defaultBranch] = useDefaultBranch();
  const [project, setProject] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [description, setDescription] = useState("");
  const [amount, setAmount] = useState("");
  const [expenseDate, setExpenseDate] = useState(today());
  const [notes, setNotes] = useState("");
  // مركز التكلفة (بند ٨٧): اختياري هنا، والخادم يفرضه إذا كانت الشركة
  // تعمل بمراكز نشطة — فالحقل لازم يكون موجودًا في الشاشة.
  const [costCenter, setCostCenter] = useState("");
  const [projectFilter, setProjectFilter] = useState("");

  const centers = useLoad<CostCenter[]>(
    () => costCentersApi.list(companyId ?? 0),
    [companyId],
  );

  const list = useLoad<DirectExpense[]>(
    () =>
      contractingApi.directExpenses.list(companyId ?? 0, {
        project: projectFilter ? Number(projectFilter) : undefined,
      }),
    [companyId, projectFilter],
  );
  const { search, setSearch, filtered } = useRowFilter(list.data ?? []);

  const refresh = async () => {
    list.setData(
      await contractingApi.directExpenses.list(companyId ?? 0, {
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
      await contractingApi.directExpenses.create({
        branch: Number(branch),
        project: Number(project),
        treasury_account: Number(treasuryAccount),
        description,
        amount: Number(amount),
        expense_date: expenseDate,
        notes: notes || "",
        cost_center: costCenter ? Number(costCenter) : null,
      });
      setBranch(defaultBranch);
      setProject("");
      setTreasuryAccount("");
      setDescription("");
      setAmount("");
      setExpenseDate(today());
      setNotes("");
      setCostCenter("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/contracting/expenses");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تسجيل المصروف");
    } finally {
      setSaving(false);
    }
  };

  const reverse = async (ex: DirectExpense) => {
    if (!window.confirm(`عكس المصروف ${ex.number ?? ex.id} — ${ex.description}؟`)) return;
    setActionError(null);
    setBusyId(ex.id);
    try {
      await contractingApi.directExpenses.reverse(ex.id);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر عكس المصروف");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "مصروف مشروع جديد" : "مصروفات المشاريع"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "مصروفات مباشرة على المشاريع — صرف خزينة مقابل تكاليف المشاريع"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/expenses">← رجوع للقائمة</Link>
        </div>
      )}

      {isNew && canPost && (
        <Card title="بيانات المصروف">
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
              <span>حساب الخزينة *</span>
              <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)} required>
                <option value="">— اختر حساب الخزينة —</option>
                {(treasury.data ?? []).map((t) => (
                  <option key={t.id} value={String(t.id)}>{t.name} — {fmtMoney(t.current_balance)}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>البيان *</span>
              <input value={description} onChange={(e) => setDescription(e.target.value)} required />
            </label>
            <label className="field">
              <span>المبلغ *</span>
              <input type="number" step="0.01" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} required />
            </label>
            <label className="field">
              <span>التاريخ *</span>
              <DateInput value={expenseDate} onChange={(v) => setExpenseDate(v)} required />
            </label>
            <label className="field">
              <span>مركز التكلفة</span>
              <select value={costCenter} onChange={(e) => setCostCenter(e.target.value)}>
                <option value="">— بدون مركز —</option>
                {(centers.data ?? []).filter((c) => c.is_active).map((c) => (
                  <option key={c.id} value={String(c.id)}>{c.code} — {c.name}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={notes} onChange={(e) => setNotes(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "تسجيل المصروف"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/expenses">رجوع للقائمة</Link>
            </div>
          </form>
          <ErrorBox message={formError} />
        </Card>
      )}

      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/contracting/expenses/new">+ مصروف جديد</CreateLink>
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
          searchPlaceholder="ابحث برقم المصروف أو البيان…"
          count={filtered.length}
          onClear={() => setSearch("")}
        />
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : filtered.length === 0 ? (
          <EmptyState
            title={search.trim() ? "لا نتائج مطابقة للبحث." : "لا توجد مصروفات بعد."}
          />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>المشروع</th>
                  <th>البيان</th>
                  <th className="num">المبلغ</th>
                  <th>التاريخ</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((ex) => (
                  <tr key={ex.id}>
                    <td>{ex.number ?? "—"}</td>
                    <td>{ex.project_name ?? "—"}</td>
                    <td>{ex.description}</td>
                    <td className="num">{fmtMoney(ex.amount)}</td>
                    <td className="nowrap">{fmtDateDMY(ex.expense_date)}</td>
                    <td><StatusPill status={ex.status} labels={POSTED_STATUS_AR} /></td>
                    <td>
                      {canReverse && ex.status === "POSTED" && (
                        <Button variant="outline-danger" size="sm" type="button" disabled={busyId === ex.id} onClick={() => void reverse(ex)}
                        >
                          {busyId === ex.id ? "جارٍ العكس…" : "عكس"}
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
