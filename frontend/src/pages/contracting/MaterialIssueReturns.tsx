// مرتجع صرفية مواد (بند ١٠): إرجاع جزء من مواد صرفية المشروع للمخزن المستلم.
// الصرفية تبقى مرحّلة، والمرتجع مستند مستقل بتاريخه وقيده العكسي.
import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  contractingApi,
  fmtMoney,
  type MaterialIssue,
  type MaterialIssueReturn,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { RowActions } from "../../components/RowActions";
import { Card, ErrorBox, LoadError, Loading, PageHeader, useLoad,
  DataTable,
} from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { EmptyState } from "../../components/EmptyState";
import { fmtDateDMY } from "../../dates";
import { StatusPill, today } from "./shared";
import { fmtQty } from "../reports/format";

interface WarehouseOption {
  id: number;
  name: string;
}

const RETURN_STATUS_AR: Record<string, string> = {
  DRAFT: "مسودة",
  POSTED: "مرحّل",
  REVERSED: "معكوس",
};

/** تقدير قيمة المرتجع بقروش من تكلفة الوحدة التي أرسلها الخادم. */
function estimateValue(quantity: string, unitCost: number | undefined): number {
  const qty = Number(quantity);
  if (!Number.isFinite(qty) || qty <= 0 || unitCost == null) return 0;
  return Math.round((Math.round(unitCost * 100) * Math.round(qty * 1000)) / 1000);
}

export default function MaterialIssueReturnsPage() {

  const { user } = useAuth();
  const companyId = companyIdOf(user);
  return (
    <div>
      <PageHeader
        title="مرتجع صرفية مواد"
        subtitle="إرجاع جزء من مواد صرفية مشروع إلى المخزن المستلم، والمرتجع مستند مستقل بقيده"
      />
      {companyId != null && <IssuePicker key={companyId} companyId={companyId} />}
    </div>
  );
}

function IssuePicker({ companyId }: { companyId: number }) {
  const [params, setParams] = useSearchParams();
  const selectedId = params.get("issue") ?? "";
  const [search, setSearch] = useState("");
  const issues = useLoad<MaterialIssue[]>(
    () => contractingApi.materialIssues.list(companyId),
    [companyId],
  );
  // حتى الصرفية المستنفدة أو المعكوسة لها مرتجعات يُرجع إليها.
  const available = (issues.data ?? []).filter(
    (issue) => issue.status === "POSTED" || issue.status === "REVERSED",
  );
  const selected = available.find((issue) => String(issue.id) === selectedId);
  const term = search.trim();
  const visible = available.filter(
    (issue) => issue === selected || !term ||
      [issue.number, issue.project_name, issue.product_name].some((value) => value?.includes(term)),
  );

  return (
    <>
      <Card title="اختيار الصرفية">
        <div className="form-grid">
          <label className="field">
            <span>بحث بالرقم أو المشروع أو الصنف</span>
            <input
              type="search"
              value={search}
              placeholder="رقم الصرفية أو اسم المشروع"
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          <label className="field">
            <span>الصرفية</span>
            <select
              value={selected ? selectedId : ""}
              onChange={(e) => {
                const next = new URLSearchParams(params);
                if (e.target.value) next.set("issue", e.target.value);
                else next.delete("issue");
                setParams(next);
              }}
            >
              <option value="">اختر صرفية</option>
              {visible.map((issue) => (
                <option key={issue.id} value={String(issue.id)}>
                  {issue.number ?? `#${issue.id}`}{issue.project_name ? ` · ${issue.project_name}` : ""}
                </option>
              ))}
            </select>
          </label>
        </div>
        {issues.loading ? <Loading /> : issues.error ? (
          <LoadError error={issues.error} onRetry={issues.retry} />
        ) : selectedId && !selected ? (
          <ErrorBox message="الصرفية غير متاحة في نطاق العرض الحالي." />
        ) : available.length === 0 ? (
          <EmptyState title="لا توجد صرفيات مرحّلة أو معكوسة." />
        ) : !selected ? (
          <p className="muted small">اختر صرفية لعرض مرتجعاتها.</p>
        ) : null}
      </Card>
      {selected && (
        <IssueReturns
          key={selected.id}
          companyId={companyId}
          selected={selected}
          issueLoading={issues.loading || Boolean(issues.error)}
          refreshIssue={issues.retry}
        />
      )}
    </>
  );
}

function IssueReturns({ companyId, selected, issueLoading, refreshIssue }: {
  companyId: number;
  selected: MaterialIssue;
  issueLoading: boolean;
  refreshIssue: () => void;
}) {
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const canReturn = hasPerm("contracting:reverse");
  const remaining = Number(selected.remaining_quantity ?? selected.quantity);
  const canCreateReturn = canReturn && selected.status === "POSTED" && remaining > 0;
  const [quantity, setQuantity] = useState("");
  const [warehouse, setWarehouse] = useState("");
  const [returnDate, setReturnDate] = useState(today());
  const [notes, setNotes] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [saved, setSaved] = useState<(MaterialIssueReturn & { remaining_quantity: string }) | null>(null);
  const estimate = estimateValue(quantity, selected.unit_cost);

  const returns = useLoad<MaterialIssueReturn[]>(
    () => contractingApi.materialIssueReturns.list(companyId, { material_issue: selected.id }),
    [companyId, selected.id],
  );
  const warehouses = useLoad<WarehouseOption[]>(
    () => canCreateReturn
      ? apiGet<WarehouseOption[]>(`/warehouses/warehouses/?company=${companyId}&branch=${selected.branch}`)
      : Promise.resolve([]),
    [canCreateReturn, companyId, selected.branch],
  );

  const refresh = () => {
    refreshIssue();
    returns.retry();
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canCreateReturn || issueLoading || saving || busyId != null) return;
    const qty = Number(quantity);
    if (!(qty > 0)) return setFormError("أدخل كمية مرتجعة أكبر من صفر.");
    if (qty > remaining) {
      return setFormError(`الكمية أكبر من المتبقي (${remaining.toFixed(3)}).`);
    }
    const receivingWarehouse = (warehouses.data ?? []).find((w) => String(w.id) === warehouse);
    if (!receivingWarehouse) return setFormError("اختر المخزن المستلم.");
    if (!returnDate || returnDate < selected.issue_date) {
      return setFormError("اختر تاريخ مرتجع لا يسبق تاريخ الصرفية.");
    }
    const confirmed = window.confirm(
      `تأكيد المرتجع:\nالكمية: ${qty.toFixed(3)}\nالقيمة التقديرية: ${fmtMoney(
        estimate / 100,
      )}\nالمخزن المستلم: ${receivingWarehouse.name}\nتاريخ القيد: ${returnDate}`,
    );
    if (!confirmed) return;
    setFormError(null);
    setSaving(true);
    try {
      const document = await contractingApi.materialIssues.partialReturn(selected.id, {
        quantity: qty.toFixed(3),
        warehouse: receivingWarehouse.id,
        return_date: returnDate,
        notes: notes || undefined,
      });
      setSaved(document);
      setQuantity("");
      setNotes("");
      refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ المرتجع.");
    } finally {
      setSaving(false);
    }
  };

  const reverseReturn = async (document: MaterialIssueReturn) => {
    if (!window.confirm(`عكس المرتجع ${document.number ?? ""}؟ سيعود المتبقي كما كان.`)) return;
    setBusyId(document.id);
    setActionError(null);
    try {
      await contractingApi.materialIssueReturns.reverse(document.id);
      setSaved(null);
      refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر عكس المرتجع.");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <>
      <Card title={`بيانات الصرفية ${selected.number ?? `#${selected.id}`}`}>
        <p className="muted small">
          المشروع: <strong>{selected.project_name ?? "—"}</strong>{" · "}
          الصنف: <strong>{selected.product_name ?? "—"}</strong>{" · "}
          تاريخ الصرفية: <strong>{fmtDateDMY(selected.issue_date)}</strong>{" · "}
          <StatusPill status={selected.status} labels={RETURN_STATUS_AR} />
        </p>
        <div className="kpi-row">
          <div className="kpi">
            <span>المصروف</span>
            <strong>{Number(selected.quantity).toFixed(3)}</strong>
          </div>
          <div className="kpi">
            <span>المرتجع سابقًا</span>
            <strong>{Number(selected.returned_quantity ?? 0).toFixed(3)}</strong>
          </div>
          <div className="kpi">
            <span>المتبقي</span>
            <strong>{remaining.toFixed(3)}</strong>
          </div>
        </div>
      </Card>

      {canCreateReturn && (
        <Card title="بيانات المرتجع">
          <form onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>الكمية المرتجعة *</span>
                <input
                  type="number"
                  step="0.001"
                  min="0.001"
                  max={remaining}
                  required
                  value={quantity}
                  onChange={(e) => setQuantity(e.target.value)}
                />
              </label>
              <label className="field">
                <span>المخزن المستلم *</span>
                <select
                  value={warehouse}
                  onChange={(e) => setWarehouse(e.target.value)}
                  required
                  disabled={warehouses.loading || Boolean(warehouses.error)}
                >
                  <option value="">— اختر المخزن —</option>
                  {(warehouses.data ?? []).map((w) => (
                    <option key={w.id} value={String(w.id)}>
                      {w.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>تاريخ المرتجع</span>
                <DateInput value={returnDate} onChange={setReturnDate} required />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            <div className="notice-box" style={{ marginTop: "0.75rem" }}>
              القيمة التقديرية للمرتجع: <strong>{fmtMoney(estimate / 100)}</strong> — تقدير من
              تكلفة الوحدة التي أرسلها الخادم؛ القيمة النهائية تُحسب من شرائح الطبقات عند
              الترحيل وتظهر في بطاقة النتيجة.
            </div>
            <LoadError error={warehouses.error} onRetry={warehouses.retry} />
            <ErrorBox message={formError} />
            <div className="form-actions" style={{ marginTop: "0.75rem" }}>
              <Button
                variant="primary"
                type="submit"
                disabled={saving || issueLoading || busyId != null || warehouses.loading || Boolean(warehouses.error)}
              >
                {saving ? "جارٍ الترحيل…" : "حفظ وترحيل المرتجع"}
              </Button>
            </div>
          </form>
        </Card>
      )}

      {saved && (
        <Card title="تم الترحيل">
          <p>
            رقم المرتجع <strong>{saved.number}</strong> — القيمة المحسوبة من الشرائح{" "}
            <strong>{fmtMoney(saved.total_cost)}</strong> — القيد{" "}
            <strong>{saved.journal_entry ?? "—"}</strong> — المتبقي بعد المرتجع{" "}
            <strong>{Number(saved.remaining_quantity ?? 0).toFixed(3)}</strong>
          </p>
        </Card>
      )}

      <Card title="مرتجعات هذه الصرفية">
        <ErrorBox message={actionError} />
        {returns.loading ? (
          <Loading />
        ) : returns.error ? (
          <LoadError error={returns.error} onRetry={returns.retry} />
        ) : (returns.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد مرتجعات لهذه الصرفية." />
        ) : (
          <DataTable
            columns={[
                       { key: "c1", header: "الرقم", render: (row) => row.number || "—" },
                       { key: "c2", header: "الصرفية", render: (row) => row.material_issue_number || "—" },
                       { key: "c6", header: "القيمة", numeric: true, render: (row) => fmtMoney(row.total_cost) },
                       {
                key: "c8",
                header: "التاريخ",
                className: "nowrap",
                render: (row) => fmtDateDMY(row.return_date),
              },
                       {
                key: "c9",
                header: "الحالة",
                render: (row) => (
                      <>
                        <StatusPill status={row.status} labels={RETURN_STATUS_AR} />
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
              },
                       {
                key: "actions",
                header: "إجراءات",
                width: "9.5rem",
                render: (row) => (
                  <RowActions
                    primary={
                      row.status === "POSTED" && canReturn ? (
                        <Button
                          variant="outline-danger"
                          size="sm"
                          type="button"
                          disabled={busyId != null || saving}
                          onClick={() => void reverseReturn(row)}
                        >
                          {busyId === row.id ? "جارٍ…" : "عكس المرتجع"}
                        </Button>
                      ) : null
                    }
                  >
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => setExpandedId(expandedId === row.id ? null : row.id)}
                    >
                      {expandedId === row.id ? "إخفاء التفاصيل" : "التفاصيل"}
                    </Button>
                  </RowActions>
                ),
              },
                     ]}
            rows={returns.data ?? []}
        renderDetailRow={(row) =>
          expandedId === row.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>المشروع: <strong>{row.project_name || "—"}</strong></span>
            <span>الصنف: <strong>{row.product_name || "—"}</strong></span>
            <span>الكمية: <strong>{fmtQty(row.quantity)}</strong></span>
            <span>المخزن المستلم: <strong>{row.warehouse_name || "—"}</strong></span>
          </div>
          ) : null
        }
            rowKey={(row) => row.id}
  tableClassName="table--mobile-cards"
/>
        )}
        {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد المستند" onClose={() => setJournalFor(null)} />
      )}
    </Card>
    </>
  );
}
