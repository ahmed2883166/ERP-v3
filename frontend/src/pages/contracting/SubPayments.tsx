import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  contractingApi,
  fmtMoney,
  type SubcontractorPayment,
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

export default function SubPaymentsPage() {
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("contracting:post");
  const canReverse = hasPerm("contracting:reverse");
  const { companyId, subContracts, branches, treasury } = useContractingLookups();
  // شاشتان: قائمة المدفوعات ومسار تسجيل دفعة.
  const isNew = Boolean(useMatch("/contracting/sub-payments/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [contract, setContract] = useState("");
  const [branch, setBranch, defaultBranch] = useDefaultBranch();
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [paymentDate, setPaymentDate] = useState(today());
  const [amount, setAmount] = useState("");
  const [retentionHeld, setRetentionHeld] = useState("0");
  const [notes, setNotes] = useState("");

  const list = useLoad<SubcontractorPayment[]>(
    () => contractingApi.subPayments.list(companyId ?? 0),
    [companyId],
  );
  const { search, setSearch, filtered } = useRowFilter(list.data ?? []);

  const refresh = async () => {
    list.setData(await contractingApi.subPayments.list(companyId ?? 0));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const account = (treasury.data ?? []).find((t) => String(t.id) === treasuryAccount);
    if (
      !window.confirm(
        `تسجيل دفعة ${fmtMoney(Number(amount) || 0)} لمقاول الباطن` +
          (selectedContract ? ` ${selectedContract.subcontractor_name ?? ""} (عقد ${selectedContract.number})` : "") +
          ` من ${account?.name ?? "الخزينة"}؟ الدفعة تكتب حركة خزينة وقيدًا فورًا.`,
      )
    )
      return;
    setFormError(null);
    setSaving(true);
    try {
      await contractingApi.subPayments.create({
        branch: Number(branch),
        contract: Number(contract),
        treasury_account: Number(treasuryAccount),
        payment_date: paymentDate,
        amount: Number(amount),
        retention_held: Number(retentionHeld || 0),
        notes: notes || "",
      });
      setContract("");
      setBranch(defaultBranch);
      setTreasuryAccount("");
      setPaymentDate(today());
      setAmount("");
      setRetentionHeld("0");
      setNotes("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/contracting/sub-payments");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تسجيل الدفعة");
    } finally {
      setSaving(false);
    }
  };

  const reverse = async (p: SubcontractorPayment) => {
    if (!window.confirm(`عكس الدفعة ${p.number ?? p.id} لمقاول الباطن؟`)) return;
    setActionError(null);
    setBusyId(p.id);
    try {
      await contractingApi.subPayments.reverse(p.id);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر عكس الدفعة");
    } finally {
      setBusyId(null);
    }
  };

  const selectedContract = (subContracts.data ?? []).find(
    (c) => String(c.id) === contract,
  );

  return (
    <div>
      <PageHeader
        title={isNew ? "دفعة مقاول باطن جديدة" : "مدفوعات مقاولي الباطن"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "دفعات مقاولي الباطن عبر الخزينة — تكلفة مشروع تُعترف بها عند الدفع"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/sub-payments">← رجوع للقائمة</Link>
        </div>
      )}

      {isNew && canPost && (
        <Card title="بيانات الدفعة">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>عقد مقاول الباطن *</span>
              <select value={contract} onChange={(e) => setContract(e.target.value)} required>
                <option value="">— اختر العقد —</option>
                {(subContracts.data ?? []).map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    {c.number} — {c.subcontractor_name} ({c.project_name}) — المتبقي {fmtMoney(c.outstanding)}
                  </option>
                ))}
              </select>
            </label>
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
              <span>حساب الخزينة *</span>
              <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)} required>
                <option value="">— اختر حساب الخزينة —</option>
                {(treasury.data ?? []).map((t) => (
                  <option key={t.id} value={String(t.id)}>{t.name} — {fmtMoney(t.current_balance)}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>التاريخ *</span>
              <DateInput value={paymentDate} onChange={(v) => setPaymentDate(v)} required />
            </label>
            <label className="field">
              <span>المبلغ المدفوع نقدًا *</span>
              <input type="number" step="0.01" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} required />
            </label>
            <label className="field">
              <span>المحجوز من هذه الدفعة</span>
              <input type="number" step="0.01" min="0" value={retentionHeld} onChange={(e) => setRetentionHeld(e.target.value)} />
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={notes} onChange={(e) => setNotes(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "تسجيل الدفعة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/sub-payments">رجوع للقائمة</Link>
            </div>
          </form>
          <ErrorBox message={formError} />
          {selectedContract && (
            <p className="muted small">
              قيمة العقد {fmtMoney(selectedContract.amount)} — المستحق المتبقي {fmtMoney(selectedContract.outstanding)}
            </p>
          )}
        </Card>
      )}

      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/contracting/sub-payments/new">+ دفعة جديدة</CreateLink>
        </div>
        <ErrorBox message={actionError} />
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الدفعة أو المقاول…"
          count={filtered.length}
          onClear={() => setSearch("")}
        />
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : filtered.length === 0 ? (
          <EmptyState
            title={search.trim() ? "لا نتائج مطابقة للبحث." : "لا توجد مدفوعات بعد."}
          />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>العقد</th>
                  <th>مقاول الباطن</th>
                  <th>التاريخ</th>
                  <th>المبلغ النقدي</th>
                  <th className="num">المحجوز</th>
                  <th className="num">المعتمَد</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((p) => (
                  <tr key={p.id}>
                    <td>{p.number ?? "—"}</td>
                    <td>{p.contract_number ?? p.contract}</td>
                    <td>{p.subcontractor_name ?? "—"}</td>
                    <td className="nowrap">{fmtDateDMY(p.payment_date)}</td>
                    <td className="num">{fmtMoney(p.amount)}</td>
                    <td className="num">{fmtMoney(p.retention_held)}</td>
                    <td className="num">{fmtMoney(p.certified_amount ?? Number(p.amount ?? 0) + Number(p.retention_held ?? 0))}</td>
                    <td><StatusPill status={p.status} labels={POSTED_STATUS_AR} /></td>
                    <td>
                      {canReverse && p.status === "POSTED" ? (
                        <Button variant="outline-danger" size="sm" type="button" disabled={busyId === p.id} onClick={() => void reverse(p)}
                        >
                          {busyId === p.id ? "جارٍ العكس…" : "عكس"}
                        </Button>
                      ) : (
                        <span className="muted">—</span>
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
