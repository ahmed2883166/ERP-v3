// طلبات الشراء الداخلية (البند 3): مسودة ← مقدَّم ← مراجَع ←
// محوَّل إلى طلب عروض أسعار (RFQ) أو أمر شراء.
import { Fragment, useState, type FormEvent } from "react";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import {
  linesSummary,
  today,
  useDocAction,
  useLookups,
} from "../commercial";
import {
  createRequisition,
  listRequisitions,
  requisitionAction,
  type PurchaseRequisition,
} from "./api";
import { readInput } from "../commercial";
import { fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { ProcStatusBadge } from "./status";
import { EmptyState } from "../../components/EmptyState";

interface ReqLineDraft {
  product: string;
  quantity: number;
  estimated_unit_cost: number;
}

export default function RequisitionsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("procurement:create");
  const canApprove = hasPerm("procurement:approve");
  // الإلغاء في الخادم procurement:edit — لا approve ولا create.
  const canEdit = hasPerm("procurement:edit");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/procurement/requisitions/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useDefaultBranch();
  const [reqDate, setReqDate] = useState(today());
  const [department, setDepartment] = useState("");
  const [purpose, setPurpose] = useState("");
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<ReqLineDraft[]>([
    { product: "", quantity: 1, estimated_unit_cost: 0 },
  ]);
  const [convertSupplier, setConvertSupplier] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  const [expandedId, setExpandedId] = useState<number | null>(null);

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    return q.toString();
  };
  const list = useLoad<PurchaseRequisition[]>(() => listRequisitions(listUrl()), [
    companyId,
    debouncedSearch,
    status,
  ]);
  const reload = async () => {
    list.setData(await listRequisitions(listUrl()));
  };
  const actions = useDocAction("/procurement/requisitions", reload);

  const setLine = (i: number, patch: Partial<ReqLineDraft>) =>
    setLines((prev) => prev.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!branch) return setFormError("اختر الفرع.");
    if (!department.trim()) return setFormError("أدخل القسم.");
    for (let i = 0; i < lines.length; i += 1) {
      const l = lines[i];
      if (!l.product) continue;
      if (!Number.isFinite(l.quantity) || l.quantity <= 0) {
        return setFormError(`السطر ${i + 1}: أدخل كمية أكبر من صفر.`);
      }
      if (!Number.isFinite(l.estimated_unit_cost) || l.estimated_unit_cost < 0) {
        return setFormError(`السطر ${i + 1}: أدخل تكلفة تقديرية صحيحة.`);
      }
    }
    const valid = lines.filter(
      (l) => l.product && l.quantity > 0 && l.estimated_unit_cost > 0,
    );
    if (valid.length === 0)
      return setFormError("أضف بندًا واحدًا على الأقل (منتج + كمية + تكلفة تقديرية).");
    setFormError(null);
    setSaving(true);
    try {
      await createRequisition({
        company: companyId,
        branch: Number(branch),
        requisition_date: reqDate,
        department: department.trim(),
        purpose: purpose.trim(),
        notes: notes || undefined,
        lines: valid.map((l) => ({
          product: Number(l.product),
          quantity: l.quantity,
          estimated_unit_cost: l.estimated_unit_cost,
        })),
      });
      setLines([{ product: "", quantity: 1, estimated_unit_cost: 0 }]);
      setDepartment("");
      setPurpose("");
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/procurement/requisitions");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء الطلب");
    } finally {
      setSaving(false);
    }
  };

  const convertToRfq = async (r: PurchaseRequisition) => {
    try {
      const updated = await requisitionAction(r.id, "convert_rfq", {});
      setNotice(`تم تحويل الطلب ${r.number} إلى طلب عروض أسعار.`);
      await reload();
      void updated;
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر التحويل");
    }
  };

  const convertToOrder = async (r: PurchaseRequisition) => {
    if (!convertSupplier) return setFormError("اختر المورّد لأمر الشراء.");
    try {
      await requisitionAction(r.id, "convert_order", {
        supplier: Number(convertSupplier),
      });
      setNotice(`تم تحويل الطلب ${r.number} إلى أمر شراء.`);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر التحويل");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "طلب شراء داخلي جديد" : "طلبات الشراء الداخلية"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "احتياج قسم قبل الشراء: مسودة ← مقدَّم ← مراجَع ← محوَّل إلى طلب عروض أسعار أو أمر شراء"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/procurement/requisitions">← رجوع للقائمة</Link>
        </div>
      )}
      {notice && <div className="success-box">{notice}</div>}
      {isNew && canCreate && (
        <Card title="بيانات الطلب">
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
                <span>التاريخ *</span>
                <DateInput value={reqDate} onChange={(v) => setReqDate(v)} required />
              </label>
              <label className="field">
                <span>القسم *</span>
                <input value={department} onChange={(e) => setDepartment(e.target.value)} placeholder="مثال: المخازن" required />
              </label>
              <label className="field">
                <span>الغرض *</span>
                <input value={purpose} onChange={(e) => setPurpose(e.target.value)} placeholder="لماذا هذا الشراء؟" required />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            <h3 className="sub-title">البنود المطلوبة</h3>
            {lines.map((l, i) => (
              <div key={i} className="line-row">
                <select value={l.product} onChange={(e) => setLine(i, { product: e.target.value })}>
                  <option value="">— اختر المنتج —</option>
                  {(lookups.products.data ?? []).map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {p.name}
                    </option>
                  ))}
                </select>
                <input
                  type="number"
                  step="0.001"
                  min="0"
                  placeholder="الكمية"
                  value={l.quantity || ""}
                  onChange={(e) => setLine(i, { quantity: readInput(e.target.value) })}
                />
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  placeholder="التكلفة التقديرية"
                  value={l.estimated_unit_cost || ""}
                  onChange={(e) => setLine(i, { estimated_unit_cost: readInput(e.target.value) })}
                />
                <Button variant="primary" size="sm" type="button" onClick={() =>
                    setLines((p) => [...p, { product: "", quantity: 1, estimated_unit_cost: 0 }])
                  }
                >
                  +
                </Button>
                <Button variant="primary" size="sm" type="button" aria-label="حذف السطر" title="حذف السطر" disabled={setLines.length === 1} onClick={() => setLines((p) => p.filter((_, idx) => idx !== i))}
                >
                  ×
                </Button>
              </div>
            ))}
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "إنشاء الطلب (مسودة)"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/procurement/requisitions">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="طلبات الشراء الداخلية">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/procurement/requisitions/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الطلب أو القسم…"
          statusOptions={[
            { value: "DRAFT", label: "مسودة" },
            { value: "SUBMITTED", label: "مقدَّم" },
            { value: "REVIEWED", label: "مراجَع" },
            { value: "CONVERTED", label: "محوَّل" },
            { value: "CANCELLED", label: "ملغي" },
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
          <EmptyState title="لا توجد طلبات شراء بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>التاريخ</th>
                  <th>القسم</th>
                  <th>الغرض</th>
                  <th>الإجمالي التقديري</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(list.data ?? []).map((r) => (
                  <Fragment key={r.id}>
                    <tr>
                      <td>{r.number ?? r.id}</td>
                      <td className="nowrap">{fmtDateDMY(r.requisition_date)}</td>
                      <td>{r.department}</td>
                      <td>{r.purpose}</td>
                      <td className="num">{fmtMoney(r.total)}</td>
                      <td><ProcStatusBadge status={r.status} /></td>
                      <td className="row-actions">
                        <RowActions
                          primary={
                            <>
                              {r.status === "DRAFT" && canApprove && (
                                <Button variant="outline-primary" size="sm" type="button" disabled={actions.busy(r.id, "submit")} onClick={() => actions.act(r.id, "submit")}
                                >
                                  تقديم
                                </Button>
                              )}
                              {r.status === "SUBMITTED" && canApprove && (
                                <Button variant="outline-primary" size="sm" type="button" disabled={actions.busy(r.id, "review")} onClick={() => actions.act(r.id, "review")}
                                >
                                  مراجعة
                                </Button>
                              )}
                              {(r.status === "DRAFT" || r.status === "SUBMITTED" || r.status === "REVIEWED") && canEdit && (
                                <Button variant="outline-danger" size="sm" type="button" disabled={actions.busy(r.id, "cancel")} onClick={() => actions.act(r.id, "cancel")}
                                >
                                  إلغاء
                                </Button>
                              )}
                            </>
                          }
                        >
                          <Button variant="outline-secondary" size="sm" type="button" onClick={() => setExpandedId(expandedId === r.id ? null : r.id)}
                          >
                            {expandedId === r.id ? "إخفاء التفاصيل" : "التفاصيل"}
                          </Button>
                        </RowActions>
                      </td>
                    </tr>
                    {expandedId === r.id && (
                      <tr>
                        <td colSpan={8}>
                          <p className="muted">
                            مقدِّم الطلب: {r.requester_name ?? "—"} | المراجِع:{" "}
                            {r.reviewer_name ?? "—"}
                          </p>
                          <p className="muted">
                            البنود:{" "}
                            {linesSummary(
                              (r.lines ?? []).map((l) => ({
                                product_name: l.product_name,
                                quantity: l.quantity,
                              })),
                            )}
                          </p>
                          {r.status === "REVIEWED" && canCreate && (
                            <div className="form-grid">
                              <Button variant="primary" size="sm" type="button" onClick={() => void convertToRfq(r)}
                              >
                                تحويل إلى طلب عروض أسعار (RFQ)
                              </Button>
                              <label className="field">
                                <span>المورّد لأمر الشراء</span>
                                <select
                                  value={convertSupplier}
                                  onChange={(e) => setConvertSupplier(e.target.value)}
                                >
                                  <option value="">— اختر المورّد —</option>
                                  {(lookups.suppliers.data ?? []).map((s) => (
                                    <option key={s.id} value={String(s.id)}>
                                      {s.name}
                                    </option>
                                  ))}
                                </select>
                              </label>
                              <Button variant="primary" size="sm" type="button" onClick={() => void convertToOrder(r)}
                              >
                                تحويل إلى أمر شراء
                              </Button>
                            </div>
                          )}
                          {r.status === "CONVERTED" && (
                            <p className="muted">
                              محوَّل إلى:{" "}
                              {r.converted_rfq
                                ? `طلب عروض أسعار #${r.converted_rfq}`
                                : `أمر شراء #${r.converted_order ?? "—"}`}
                            </p>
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
