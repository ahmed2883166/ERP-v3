// مرتجع صرفية مواد (بند ١٠): إرجاع جزء من مواد صرفية المشروع للمخزن المستلم.
// الصرفية تبقى مرحّلة، والمرتجع مستند مستقل بتاريخه وقيده العكسي.
import { useEffect, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import {
  apiGet,
  contractingApi,
  fmtMoney,
  type MaterialIssue,
  type MaterialIssueReturn,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtDateDMY } from "../../dates";
import { StatusPill, today, useContractingLookups } from "./shared";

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
  const { hasPerm } = usePermissions();
  const canReturn = hasPerm("contracting:reverse");
  const { companyId, projects } = useContractingLookups();
  const [params] = useSearchParams();

  const [selectedId, setSelectedId] = useState<string>(params.get("issue") ?? "");
  const [search, setSearch] = useState("");
  const [quantity, setQuantity] = useState("");
  const [warehouse, setWarehouse] = useState("");
  const [returnDate, setReturnDate] = useState(today());
  const [notes, setNotes] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [saved, setSaved] = useState<(MaterialIssueReturn & { remaining_quantity?: string }) | null>(null);

  const issues = useLoad<MaterialIssue[]>(
    () => contractingApi.materialIssues.list(companyId ?? 0),
    [companyId],
  );
  const returns = useLoad<MaterialIssueReturn[]>(
    () => contractingApi.materialIssueReturns.list(companyId ?? 0),
    [companyId],
  );
  const warehouses = useLoad<WarehouseOption[]>(
    () => apiGet<WarehouseOption[]>(`/warehouses/warehouses/?company=${companyId ?? ""}`),
    [companyId],
  );

  // الصرفيات القابلة للإرجاع: مرحّلة ومتبقيها أكبر من صفر — المتبقي من الخادم.
  const returnable = (issues.data ?? []).filter(
    (issue) =>
      issue.status === "POSTED" && Number(issue.remaining_quantity ?? issue.quantity) > 0,
  );
  const term = search.trim();
  const visible = term
    ? returnable.filter((issue) =>
        [issue.number, issue.project_name, issue.product_name]
          .filter(Boolean)
          .some((value) => String(value).includes(term)),
      )
    : returnable;
  const selected = returnable.find((issue) => String(issue.id) === selectedId) ?? null;
  const remaining = Number(selected?.remaining_quantity ?? selected?.quantity ?? 0);
  const estimate = estimateValue(quantity, selected?.unit_cost);

  useEffect(() => {
    // اختيار الصرفية من رابط «مرتجع جزئي» في شاشة الصرفيات.
    const fromUrl = params.get("issue");
    if (fromUrl && fromUrl !== selectedId) setSelectedId(fromUrl);
  }, [params, selectedId]);

  const refresh = async () => {
    issues.setData(await contractingApi.materialIssues.list(companyId ?? 0));
    returns.setData(await contractingApi.materialIssueReturns.list(companyId ?? 0));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!selected) return setFormError("اختر صرفية مرحّلة لها متبقٍ.");
    const qty = Number(quantity);
    if (!(qty > 0)) return setFormError("أدخل كمية مرتجعة أكبر من صفر.");
    if (qty > remaining) {
      return setFormError(`الكمية أكبر من المتبقي (${remaining.toFixed(3)}).`);
    }
    if (!warehouse) return setFormError("اختر المخزن المستلم.");
    const warehouseName =
      (warehouses.data ?? []).find((w) => String(w.id) === warehouse)?.name ?? "—";
    const confirmed = window.confirm(
      `تأكيد المرتجع:\nالكمية: ${qty.toFixed(3)}\nالقيمة التقديرية: ${fmtMoney(
        estimate / 100,
      )}\nالمخزن المستلم: ${warehouseName}\nتاريخ القيد: ${returnDate}`,
    );
    if (!confirmed) return;
    setFormError(null);
    setSaving(true);
    try {
      const document = await contractingApi.materialIssues.partialReturn(selected.id, {
        quantity: qty.toFixed(3),
        warehouse: Number(warehouse),
        return_date: returnDate,
        notes: notes || undefined,
      });
      setSaved(document);
      setQuantity("");
      setNotes("");
      await refresh();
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
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر عكس المرتجع.");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <PageHeader
        title="مرتجع صرفية مواد"
        subtitle="إرجاع جزء من مواد صرفية مشروع إلى المخزن المستلم — الصرفية تبقى مرحّلة والمرتجع مستند بقيده"
      />
      <Card title="اختيار الصرفية">
        <div className="form-grid">
          <label className="field">
            <span>بحث بالرقم أو المشروع أو الصنف</span>
            <input
              type="search"
              value={search}
              placeholder="MI-0001 أو اسم المشروع…"
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          <label className="field">
            <span>الصرفية</span>
            <select value={selectedId} onChange={(e) => setSelectedId(e.target.value)}>
              <option value="">— اختر صرفية بمتبقٍ —</option>
              {visible.map((issue) => (
                <option key={issue.id} value={String(issue.id)}>
                  {`${issue.number ?? `#${issue.id}`} — ${issue.project_name ?? ""} — ${
                    issue.product_name ?? ""
                  } (متبقٍ ${Number(issue.remaining_quantity ?? issue.quantity).toFixed(3)})`}
                </option>
              ))}
            </select>
          </label>
        </div>
        {issues.loading ? (
          <Loading />
        ) : issues.error ? (
          <ErrorBox message={issues.error} />
        ) : returnable.length === 0 ? (
          <EmptyState title="لا توجد صرفيات مرحّلة لها متبقٍ قابل للإرجاع." />
        ) : null}
        {selected && (
          <div className="kpi-row" style={{ marginTop: "0.75rem" }}>
            <div className="kpi">
              <span>المشروع</span>
              <strong>{selected.project_name ?? "—"}</strong>
            </div>
            <div className="kpi">
              <span>الصنف</span>
              <strong>{selected.product_name ?? "—"}</strong>
            </div>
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
            <div className="kpi">
              <span>تكلفة الوحدة</span>
              <strong>{fmtMoney(selected.unit_cost)}</strong>
            </div>
          </div>
        )}
      </Card>

      {selected && canReturn && (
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
                  value={quantity}
                  onChange={(e) => setQuantity(e.target.value)}
                />
              </label>
              <label className="field">
                <span>المخزن المستلم *</span>
                <select value={warehouse} onChange={(e) => setWarehouse(e.target.value)}>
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
                <DateInput value={returnDate} onChange={setReturnDate} />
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
            <ErrorBox message={formError} />
            <div className="form-actions" style={{ marginTop: "0.75rem" }}>
              <Button variant="primary" type="submit" disabled={saving}>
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

      <Card title="مرتجعات سابقة">
        <ErrorBox message={actionError} />
        {returns.loading ? (
          <Loading />
        ) : returns.error ? (
          <ErrorBox message={returns.error} />
        ) : (returns.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد مرتجعات بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>الصرفية</th>
                  <th>المشروع</th>
                  <th>الصنف</th>
                  <th className="num">الكمية</th>
                  <th className="num">القيمة</th>
                  <th>المخزن المستلم</th>
                  <th>التاريخ</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(returns.data ?? []).map((row) => (
                  <tr key={row.id}>
                    <td>{row.number || "—"}</td>
                    <td>{row.material_issue_number || "—"}</td>
                    <td>{row.project_name || "—"}</td>
                    <td>{row.product_name || "—"}</td>
                    <td className="num">{Number(row.quantity).toFixed(3)}</td>
                    <td className="num">{fmtMoney(row.total_cost)}</td>
                    <td>{row.warehouse_name || "—"}</td>
                    <td className="nowrap">{fmtDateDMY(row.return_date)}</td>
                    <td>
                      <StatusPill status={row.status} labels={RETURN_STATUS_AR} />
                    </td>
                    <td>
                      {row.status === "POSTED" && canReturn && (
                        <Button
                          variant="outline-danger"
                          size="sm"
                          type="button"
                          disabled={busyId === row.id}
                          onClick={() => void reverseReturn(row)}
                        >
                          {busyId === row.id ? "جارٍ…" : "عكس المرتجع"}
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
      {projects.error && <ErrorBox message={projects.error} />}
    </div>
  );
}
