// التكاليف الإضافية على المشتريات — Landed Cost (البند 5):
// شحن/تخليص/جمارك تُوزَّع على بنود فاتورة شراء مرحّلة (بنسبة القيمة
// أو الكمية) فترفع تكلفة المخزون الفعلية (FIFO/المتوسط).
import { Fragment, useState, type FormEvent } from "react";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type PurchaseInvoice,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { today, useDocAction, useLookups } from "../commercial";
import {
  COST_KIND_AR,
  createLandedCost,
  landedCostAction,
  listLandedCosts,
  type LandedCostDocument,
} from "./api";
import { readInput } from "../commercial";
import { fmtDateDMY } from "../../dates";
import { COST_METHOD_AR, labelOf } from "../../labels";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { ProcStatusBadge } from "./status";
import { EmptyState } from "../../components/EmptyState";

interface CostLineDraft {
  kind: string;
  description: string;
  amount: number;
}

export default function LandedCostsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("procurement:create");
  const canPost = hasPerm("procurement:post");
  const canReverse = hasPerm("procurement:reverse");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/procurement/landed-costs/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useDefaultBranch();
  const [invoiceId, setInvoiceId] = useState("");
  const [docDate, setDocDate] = useState(today());
  const [basis, setBasis] = useState("VALUE");
  const [notes, setNotes] = useState("");
  const [costLines, setCostLines] = useState<CostLineDraft[]>([
    { kind: "FREIGHT", description: "", amount: 0 },
  ]);
  const [notice, setNotice] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  const [expandedId, setExpandedId] = useState<number | null>(null);

  const invoices = useLoad<PurchaseInvoice[]>(
    () =>
      apiGet<PurchaseInvoice[]>(
        `/purchasing/invoices/?company=${companyId}&status=POSTED`,
      ),
    [companyId],
  );

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    return q.toString();
  };
  const list = useLoad<LandedCostDocument[]>(() => listLandedCosts(listUrl()), [
    companyId,
    debouncedSearch,
    status,
  ]);
  const reload = async () => {
    list.setData(await listLandedCosts(listUrl()));
  };
  const actions = useDocAction("/procurement/landed-costs", reload);

  const setCostLine = (i: number, patch: Partial<CostLineDraft>) =>
    setCostLines((prev) =>
      prev.map((l, idx) => (idx === i ? { ...l, ...patch } : l)),
    );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!branch) return setFormError("اختر الفرع.");
    if (!invoiceId) return setFormError("اختر فاتورة الشراء المرحّلة.");
    for (let i = 0; i < costLines.length; i += 1) {
      const l = costLines[i];
      if (!Number.isFinite(l.amount) || l.amount < 0) {
        return setFormError(`السطر ${i + 1}: أدخل مبلغ تكلفة صحيحًا.`);
      }
    }
    const valid = costLines.filter((l) => l.amount > 0);
    if (valid.length === 0)
      return setFormError("أضف بند تكلفة واحدًا على الأقل بمبلغ أكبر من صفر.");
    setFormError(null);
    setSaving(true);
    try {
      await createLandedCost({
        company: companyId,
        branch: Number(branch),
        purchase_invoice: Number(invoiceId),
        document_date: docDate,
        allocation_basis: basis,
        notes: notes || undefined,
        cost_lines: valid.map((l) => ({
          kind: l.kind,
          description: l.description || undefined,
          amount: l.amount,
        })),
      });
      setCostLines([{ kind: "FREIGHT", description: "", amount: 0 }]);
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/procurement/landed-costs");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء المستند");
    } finally {
      setSaving(false);
    }
  };

  const doPost = async (d: LandedCostDocument) => {
    const products = [...new Set((d.allocations ?? []).map((a) => a.product_name).filter(Boolean))];
    if (
      !window.confirm(
        `ترحيل التكاليف الإضافية ${d.number ?? d.id} بمبلغ ${fmtMoney(d.total_amount)}` +
          (d.invoice_number ? ` على فاتورة الشراء ${d.invoice_number}` : "") +
          (products.length > 0 ? ` (الأصناف: ${products.join("، ")})` : "") +
          "؟ ستُوزَّع على بنود الفاتورة وترتفع تكلفة المخزون بقيمتها، ولا يُردّ إلا بقيد عكسي.",
      )
    )
      return;
    try {
      await landedCostAction(d.id, "post");
      setNotice(
        `تم ترحيل التكاليف الإضافية ${d.number} — ارتفعت تكلفة المخزون بقيمتها.`,
      );
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الترحيل");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "مستند تكاليف إضافية جديد" : "التكاليف الإضافية على المشتريات"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "شحن وتخليص وجمارك تُوزَّع على بنود فاتورة الشراء فترفع تكلفة المخزون الفعلية — لا مصروفًا منفصلًا"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/procurement/landed-costs">← رجوع للقائمة</Link>
        </div>
      )}
      {notice && <div className="success-box">{notice}</div>}
      {isNew && canCreate && (
        <Card title="بيانات المستند">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>الفرع *</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>فاتورة الشراء (مرحّلة) *</span>
                <select
                  value={invoiceId}
                  onChange={(e) => setInvoiceId(e.target.value)}
                  required
                >
                  <option value="">— اختر الفاتورة —</option>
                  {(invoices.data ?? []).map((inv) => (
                    <option key={inv.id} value={String(inv.id)}>
                      {inv.number} — {inv.supplier_name ?? ""} ({fmtMoney(inv.total)})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={docDate} onChange={(v) => setDocDate(v)} required />
              </label>
              <label className="field">
                <span>أساس التوزيع *</span>
                <select value={basis} onChange={(e) => setBasis(e.target.value)}>
                  <option value="VALUE">بنسبة قيمة البند</option>
                  <option value="QUANTITY">بنسبة كمية البند</option>
                </select>
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            <h3 className="sub-title">بنود التكلفة</h3>
            {costLines.map((l, i) => (
              <div key={i} className="line-row">
                <select value={l.kind} onChange={(e) => setCostLine(i, { kind: e.target.value })}>
                  {Object.entries(COST_KIND_AR).map(([v, label]) => (
                    <option key={v} value={v}>
                      {label}
                    </option>
                  ))}
                </select>
                <input
                  placeholder="البيان"
                  value={l.description}
                  onChange={(e) => setCostLine(i, { description: e.target.value })}
                />
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  placeholder="المبلغ"
                  value={l.amount || ""}
                  onChange={(e) => setCostLine(i, { amount: readInput(e.target.value) })}
                />
                <Button variant="primary" size="sm" type="button" onClick={() =>
                    setCostLines((p) => [...p, { kind: "OTHER", description: "", amount: 0 }])
                  }
                >
                  +
                </Button>
                <Button variant="primary" size="sm" type="button" aria-label="حذف السطر" title="حذف السطر" disabled={setCostLines.length === 1} onClick={() => setCostLines((p) => p.filter((_, idx) => idx !== i))}
                >
                  ×
                </Button>
              </div>
            ))}
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "إنشاء المستند (مسودة)"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/procurement/landed-costs">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="مستندات التكاليف الإضافية">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/procurement/landed-costs/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم المستند أو الفاتورة…"
          statusOptions={[
            { value: "DRAFT", label: "مسودة" },
            { value: "POSTED", label: "مرحّل" },
            { value: "REVERSED", label: "معكوس" },
          ]}
          status={status}
          onStatusChange={setStatus}
          count={(list.data ?? []).length}
          onClear={() => {
            setSearch("");
            setStatus("");
          }}
        />
        <ErrorBox message={actions.error} />
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : (list.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد مستندات تكاليف إضافية بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>التاريخ</th>
                  <th>فاتورة الشراء</th>
                  <th>المستحق له</th>
                  <th>الأساس</th>
                  <th>الإجمالي</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(list.data ?? []).map((d) => (
                  <Fragment key={d.id}>
                    <tr>
                      <td>{d.number ?? d.id}</td>
                      <td className="nowrap">{fmtDateDMY(d.document_date)}</td>
                      <td>{d.invoice_number ?? d.purchase_invoice}</td>
                      <td>{d.supplier_name ?? "—"}</td>
                      <td>{d.allocation_basis === "QUANTITY" ? "بنسبة الكمية" : "بنسبة القيمة"}</td>
                      <td className="num">{fmtMoney(d.total_amount)}</td>
                      <td><ProcStatusBadge status={d.status} /></td>
                      <td className="row-actions">
                        <RowActions
                          primary={
                            <>
                              {d.status === "DRAFT" && canPost && (
                                <Button variant="outline-primary" size="sm" type="button" disabled={actions.busy(d.id, "post")} onClick={() => void doPost(d)}
                                >
                                  ترحيل
                                </Button>
                              )}
                              {d.status === "POSTED" && canReverse && (
                                <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(d.id, "reverse")} onClick={() => actions.act(d.id, "reverse", d.number)}
                                >
                                  عكس
                                </Button>
                              )}
                            </>
                          }
                        >
                          <Button variant="outline-secondary" size="sm" type="button" onClick={() => setExpandedId(expandedId === d.id ? null : d.id)}
                          >
                            {expandedId === d.id ? "إخفاء التوزيع" : "التوزيع"}
                          </Button>
                        </RowActions>
                      </td>
                    </tr>
                    {expandedId === d.id && (
                      <tr>
                        <td colSpan={8}>
                          <h4>بنود التكلفة</h4>
                          <p className="muted">
                            {(d.cost_lines ?? [])
                              .map((c) => `${COST_KIND_AR[c.kind] ?? c.kind}: ${fmtMoney(c.amount)}`)
                              .join("، ")}
                          </p>
                          <h4>التوزيع على بنود الفاتورة</h4>
                          {(d.allocations ?? []).length === 0 ? (
                            <p className="muted">يظهر التوزيع بعد الترحيل.</p>
                          ) : (
                            <div className="table-wrap">
                            <table className="table">
                              <thead>
                                <tr>
                                  <th>المنتج</th>
                                  <th>المبلغ الموزَّع</th>
                                  <th>طريقة التقييم</th>
                                  <th>التكلفة الإضافية للوحدة</th>
                                  <th>المتبقي / المصروف</th>
                                </tr>
                              </thead>
                              <tbody>
                                {d.allocations.map((a) => (
                                  <tr key={a.id}>
                                    <td>{a.product_name ?? a.product}</td>
                                    <td className="num">{fmtMoney(a.allocated_amount)}</td>
                                    <td>{labelOf(COST_METHOD_AR, a.cost_method)}</td>
                                    <td className="num">{fmtMoney(a.unit_extra)}</td>
                                    <td>
                                      {a.remaining_quantity} / {a.consumed_quantity}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                            </div>
                          )}
                        </td>
                      </tr>
                    )}
                  </Fragment>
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
