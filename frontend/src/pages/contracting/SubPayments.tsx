import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  contractingApi,
  fmtMoney,
  type SubcontractorCertificate,
  type SubcontractorPayment,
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
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";

export default function SubPaymentsPage() {
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  // كارت القيد المفتوح من رابط «قيد» تحت الحالة.
  const [journalFor, setJournalFor] = useState<number | null>(null);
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
  const [certificate, setCertificate] = useState("");
  const [retentionHeld, setRetentionHeld] = useState("0");
  const [notes, setNotes] = useState("");

  const list = useLoad<SubcontractorPayment[]>(
    () => contractingApi.subPayments.list(companyId ?? 0),
    [companyId],
  );
  const { search, setSearch, filtered } = useRowFilter(list.data ?? []);

  // شهادات العقد المعتمدة: الدفعة على عقد له شهادات تُسقَّف بصافي الشهادة
  // (أعمال + ضريبة − خصم منبع − محجوز)، فتُمرَّر الشهادة مع الدفعة.
  const certificates = useLoad<SubcontractorCertificate[]>(
    () =>
      contract
        ? contractingApi.certificates.list(companyId ?? 0, { contract: Number(contract) })
        : Promise.resolve([]),
    [companyId, contract],
  );
  const approvedCertificates = (certificates.data ?? []).filter((c) => c.status === "APPROVED");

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
        certificate: certificate ? Number(certificate) : undefined,
        notes: notes || "",
      });
      setContract("");
      setBranch(defaultBranch);
      setTreasuryAccount("");
      setPaymentDate(today());
      setAmount("");
      setRetentionHeld("0");
      setCertificate("");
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
              <span>شهادة الأعمال{certificate ? " *" : ""}</span>
              <select value={certificate} onChange={(e) => setCertificate(e.target.value)}>
                <option value="">— بلا شهادة (دفعة على العقد) —</option>
                {approvedCertificates.map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    {c.number || `#${c.id}`} — {fmtMoney(c.amount)} — {fmtDateDMY(c.certificate_date)}
                  </option>
                ))}
              </select>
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
          <DataTable
            columns={[
                       { key: "c1", header: "الرقم", render: (p) => p.number ?? "—" },
                       { key: "c2", header: "العقد", render: (p) => p.contract_number ?? p.contract },
                       {
                key: "c4",
                header: "التاريخ",
                className: "nowrap",
                render: (p) => fmtDateDMY(p.payment_date),
              },
                       { key: "c5", header: "المبلغ النقدي", numeric: true, render: (p) => fmtMoney(p.amount) },
                       {
                key: "c8",
                header: "الحالة",
                render: (p) => (
                  <>
                    <StatusPill status={p.status} labels={POSTED_STATUS_AR} />
                    {p.journal_entry ? (
                      <div>
                        <JournalInlineLink
                          number={p.journal_number}
                          onClick={() => setJournalFor(p.journal_entry ?? null)}
                        />
                      </div>
                    ) : null}
                  </>
                ),
              },
                       {
                key: "actions",
                header: "إجراءات",
                render: (p) => (
                  <div className="row-menu-wrap">
                    {canReverse && p.status === "POSTED" && (
                      <Button variant="outline-danger" size="sm" type="button" disabled={busyId === p.id} onClick={() => void reverse(p)}
                      >
                        {busyId === p.id ? "جارٍ العكس…" : "عكس"}
                      </Button>
                    )}
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => setExpandedId(expandedId === p.id ? null : p.id)}
                    >
                      {expandedId === p.id ? "إخفاء التفاصيل" : "التفاصيل"}
                    </Button>
                  </div>
                ),
              },
                     ]}
            rows={filtered}
        renderDetailRow={(p) =>
          expandedId === p.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>مقاول الباطن: <strong>{p.subcontractor_name ?? "—"}</strong></span>
            <span>المحجوز: <strong>{fmtMoney(p.retention_held)}</strong></span>
            <span>المعتمَد: <strong>{p.certified_amount != null ? fmtMoney(p.certified_amount) : fmtMoney(Number(p.amount ?? 0) + Number(p.retention_held ?? 0))}</strong></span>
          </div>
          ) : null
        }
            rowKey={(p) => p.id}
  tableClassName="table--mobile-cards"
/>
        )}
      </Card>
        </>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد دفعة مقاول الباطن" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}
