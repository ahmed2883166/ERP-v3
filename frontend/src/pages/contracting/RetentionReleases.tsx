import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  contractingApi,
  fmtMoney,
  type SubcontractorRetentionRelease,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { fmtDateDMY } from "../../dates";
import { today, useContractingLookups, useRowFilter } from "./shared";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";

/** صرف محجوز ضمان مقاول الباطن — كان بلا شاشة فيبقى المحجوز عالقًا في 2300. */
export default function RetentionReleasesPage() {
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("contracting:post");
  const { companyId, subContracts, treasury } = useContractingLookups();
  const isNew = Boolean(useMatch("/contracting/retention-releases/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [contract, setContract] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [releaseDate, setReleaseDate] = useState(today());
  const [amount, setAmount] = useState("");
  const [notes, setNotes] = useState("");

  const list = useLoad<SubcontractorRetentionRelease[]>(
    () => contractingApi.subRetentionReleases.list(companyId ?? 0),
    [companyId],
  );
  const { search, setSearch, filtered } = useRowFilter(list.data ?? []);

  const refresh = async () => {
    list.setData(await contractingApi.subRetentionReleases.list(companyId ?? 0));
  };

  const selectedContract = (subContracts.data ?? []).find(
    (c) => String(c.id) === contract,
  );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const account = (treasury.data ?? []).find((t) => String(t.id) === treasuryAccount);
    if (
      !window.confirm(
        `صرف محجوز ${fmtMoney(Number(amount) || 0)}` +
          (selectedContract ? ` لمقاول الباطن ${selectedContract.subcontractor_name ?? ""} (عقد ${selectedContract.number})` : "") +
          ` من ${account?.name ?? "الخزينة"}؟ الصرف يكتب حركة خزينة وقيدًا فورًا.`,
      )
    )
      return;
    setFormError(null);
    setSaving(true);
    try {
      await contractingApi.subRetentionReleases.create({
        contract: Number(contract),
        treasury_account: Number(treasuryAccount),
        release_date: releaseDate,
        amount: Number(amount),
        notes: notes || "",
      });
      setContract("");
      setTreasuryAccount("");
      setReleaseDate(today());
      setAmount("");
      setNotes("");
      await refresh();
      navigate("/contracting/retention-releases");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر صرف المحجوز");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "صرف محجوز ضمان جديد" : "صرف محتجَزات مقاولي الباطن"}
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
            : "صرف المحجوز المتراكم في حساب المحجوز بعد انتهاء فترة الضمان"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/retention-releases">
            ← رجوع للقائمة
          </Link>
        </div>
      )}

      {isNew && canPost && (
        <Card title="بيانات الصرف">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>عقد مقاول الباطن *</span>
              <select value={contract} onChange={(e) => setContract(e.target.value)} required>
                <option value="">— اختر العقد —</option>
                {(subContracts.data ?? []).map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    {c.number} — {c.subcontractor_name} ({c.project_name})
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>حساب الخزينة *</span>
              <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)} required>
                <option value="">— اختر حساب الخزينة —</option>
                {(treasury.data ?? []).map((t) => (
                  <option key={t.id} value={String(t.id)}>
                    {t.name} — {fmtMoney(t.current_balance)}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>تاريخ الصرف *</span>
              <DateInput value={releaseDate} onChange={(v) => setReleaseDate(v)} required />
            </label>
            <label className="field">
              <span>المبلغ *</span>
              <input
                type="number"
                step="0.01"
                min="0"
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={notes} onChange={(e) => setNotes(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "صرف المحجوز"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/retention-releases">
                رجوع للقائمة
              </Link>
            </div>
          </form>
          <ErrorBox message={formError} />
          <p className="muted small">
            السقف هو المحجوز القائم للعقد (شهادات معتمدة + محجوز الدفعات − ما صُرف سابقًا). الصرف يمرّ على الخزينة.
          </p>
        </Card>
      )}

      {!isNew && (
        <Card>
          <div style={{ marginBottom: "0.75rem" }}>
            {canPost && (
              <CreateLink className="btn btn-primary" to="/contracting/retention-releases/new">
                + صرف محجوز
              </CreateLink>
            )}
          </div>
          <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم المستند…"
          count={filtered.length}
          onClear={() => setSearch("")}
        />
        {list.loading ? (
            <Loading />
          ) : list.error ? (
            <ErrorBox message={list.error} />
          ) : filtered.length === 0 ? (
            <EmptyState
              title={search.trim() ? "لا نتائج مطابقة للبحث." : "لا يوجد صرف محتجَزات بعد."}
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
                    <th className="num">المبلغ</th>
                    <th className="num">المحجوز القائم</th>
                    <th>ملاحظات</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((row) => (
                    <tr key={row.id}>
                      <td>{row.number || "—"}</td>
                      <td>{row.contract_number ?? row.contract}</td>
                      <td>{row.subcontractor_name ?? "—"}</td>
                      <td className="nowrap">{fmtDateDMY(row.release_date)}</td>
                      <td className="num">{fmtMoney(row.amount)}</td>
                      <td className="num">
                        {row.retention_held === undefined ? "—" : fmtMoney(row.retention_held)}
                      </td>
                      <td>{row.notes || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
