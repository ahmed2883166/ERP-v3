import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, fmtMoney } from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink, DataTable } from "../../components/ui";
import { fmtDateDMY } from "../../dates";
import { today, useContractingLookups, useRowFilter } from "./shared";
import { DateInput } from "../../components/DateInput";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { RowActions } from "../../components/RowActions";

/**
 * تسويات غرامة التأخير — العملية كانت موجودة في الخادم (`settle_late_penalty`)
 * وليها مسار API، ومفيش شاشة: الغرامة التي تجاوزت قيمة المستخلصات كانت
 * تتسوّى بالكود فقط. الشاشة بنفس نمط شاشات التسوية: سطر لكل عملية،
 * الإجراء الأساسي ظاهر والباقي في «…»، والقيد يُفتح من الرقم.
 */
interface PenaltySettlement {
  id: number;
  contract: number;
  contract_number?: string;
  number: string;
  settlement_date: string;
  amount: string;
  status: string;
  status_display?: string;
  journal_entry?: number | null;
  journal_number?: string | null;
  notes?: string;
}

const STATUS_LABELS: Record<string, string> = {
  POSTED: "مرحّلة",
  REVERSED: "معكوسة",
};

export default function PenaltySettlementsPage() {
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("contracting:post");
  const canReverse = hasPerm("contracting:reverse");
  const { companyId, contracts } = useContractingLookups();
  const isNew = Boolean(useMatch("/contracting/penalty-settlements/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [contract, setContract] = useState("");
  const [settlementDate, setSettlementDate] = useState(today());
  const [amount, setAmount] = useState("");
  const [notes, setNotes] = useState("");

  const list = useLoad<PenaltySettlement[]>(
    () => apiGet<PenaltySettlement[]>(`/contracting/contract-penalty-settlements/?company=${companyId ?? 0}`),
    [companyId],
  );
  const { search, setSearch, filtered } = useRowFilter(list.data ?? []);

  const refresh = async () => {
    list.setData(
      await apiGet<PenaltySettlement[]>(`/contracting/contract-penalty-settlements/?company=${companyId ?? 0}`),
    );
  };

  const selectedContract = (contracts.data ?? []).find((c) => String(c.id) === contract);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const label = selectedContract
      ? ` للعقد ${selectedContract.display_number ?? selectedContract.number} — ${selectedContract.title}`
      : "";
    if (
      !window.confirm(
        `تسوية غرامة تأخير${label} بمبلغ ${amount ? fmtMoney(Number(amount) || 0) : "الغرامة المتبقية كلها"}؟` +
          " التسوية تُثبت تخفيض إيراد العقد مقابل رصيد دائن للعميل، وتُرحَّل قيدًا فورًا.",
      )
    )
      return;
    setFormError(null);
    setSaving(true);
    try {
      await apiPost("/contracting/contract-penalty-settlements/", {
        contract: Number(contract),
        settlement_date: settlementDate,
        ...(amount ? { amount: Number(amount) } : {}),
        notes: notes || "",
      });
      setContract("");
      setSettlementDate(today());
      setAmount("");
      setNotes("");
      await refresh();
      navigate("/contracting/penalty-settlements");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّرت تسوية الغرامة");
    } finally {
      setSaving(false);
    }
  };

  const reverse = async (row: PenaltySettlement) => {
    if (
      !window.confirm(
        `عكس التسوية ${row.number} بمبلغ ${fmtMoney(row.amount)}؟ يُرحَّل قيد عكسي ويعود أثر التخفيض. لا يمكن التراجع.`,
      )
    )
      return;
    setFormError(null);
    setNotice(null);
    try {
      await apiPost(`/contracting/contract-penalty-settlements/${row.id}/reverse/`, {});
      await refresh();
      setNotice(`عُكست التسوية ${row.number}`);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر عكس التسوية");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "تسوية غرامة تأخير جديدة" : "تسويات غرامات التأخير"}
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
            : "الغرامة التي تجاوزت قيمة المستخلصات تُسوّى هنا: تخفيض إيراد العقد مقابل رصيد دائن للعميل"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/penalty-settlements">
            ← رجوع للقائمة
          </Link>
        </div>
      )}
      <ErrorBox message={formError ?? list.error ?? null} />
      {notice && <div className="success-box">{notice}</div>}

      {isNew && canPost && (
        <Card title="بيانات التسوية">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>العقد *</span>
              <select value={contract} onChange={(e) => setContract(e.target.value)} required>
                <option value="">— اختر العقد —</option>
                {(contracts.data ?? []).map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    {c.display_number ?? c.number} — {c.title}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>تاريخ التسوية *</span>
              <DateInput value={settlementDate} onChange={(v) => setSettlementDate(v)} required />
            </label>
            <label className="field">
              <span>المبلغ (فارغ = الغرامة المتبقية كلها)</span>
              <input type="number" step="0.01" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} />
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={notes} onChange={(e) => setNotes(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "تسوية الغرامة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/penalty-settlements">
                رجوع للقائمة
              </Link>
            </div>
          </form>
          <p className="muted small">
            السقف هو الغرامة المتبقية بعد خصم ما استوعبته المستخلصات. القيد: مدين 4300 / دائن 1100.
          </p>
        </Card>
      )}

      {!isNew && (
        <Card>
          <div style={{ marginBottom: "0.75rem" }}>
            {canPost && (
              <CreateLink className="btn btn-primary" to="/contracting/penalty-settlements/new">
                + تسوية غرامة
              </CreateLink>
            )}
          </div>
          <ListFilters
            search={search}
            onSearchChange={setSearch}
            searchPlaceholder="ابحث برقم التسوية أو العقد…"
            count={filtered.length}
            onClear={() => setSearch("")}
          />
          {list.loading ? (
            <Loading />
          ) : filtered.length === 0 ? (
            <EmptyState title={search.trim() ? "لا نتائج مطابقة للبحث." : "لا توجد تسويات غرامات بعد."} />
          ) : (
            <DataTable
              columns={[
                {
                  key: "c1",
                  header: "الرقم",
                  render: (row) => (
                    <>
                      {row.number || "—"}
                      {row.journal_entry ? (
                        <div>
                          <JournalInlineLink
                            number={row.journal_number}
                            onClick={() => setJournalFor(Number(row.journal_entry))}
                          />
                        </div>
                      ) : null}
                    </>
                  ),
                  secondary: (row) => (row.notes ? String(row.notes) : undefined),
                },
                { key: "c2", header: "العقد", render: (row) => row.contract_number ?? row.contract },
                {
                  key: "c3",
                  header: "التاريخ",
                  className: "nowrap",
                  render: (row) => fmtDateDMY(row.settlement_date),
                },
                { key: "c4", header: "المبلغ", numeric: true, render: (row) => fmtMoney(row.amount) },
                {
                  key: "c5",
                  header: "الحالة",
                  render: (row) => row.status_display ?? STATUS_LABELS[row.status] ?? row.status,
                },
                {
                  key: "actions",
                  header: "إجراءات",
                  render: (row) =>
                    row.status === "POSTED" && canReverse ? (
                      <RowActions primary={<span className="muted small">—</span>}>
                        <Button
                          size="sm"
                          variant="outline-danger"
                          type="button"
                          onClick={() => void reverse(row)}
                        >
                          عكس
                        </Button>
                      </RowActions>
                    ) : (
                      "—"
                    ),
                },
              ]}
              rows={filtered}
              rowKey={(row) => row.id}
              tableClassName="table--mobile-cards"
            />
          )}
          {journalFor && (
            <JournalEntryCard entryId={journalFor} title="قيد تسوية غرامة التأخير" onClose={() => setJournalFor(null)} />
          )}
        </Card>
      )}
    </div>
  );
}
