// استرداد نقدي من الموردين (البند 6): مستند مستقل مرتبط بمرتجع مورّد
// مرحّل — قبض خزينة مقابل الموردين (2000). المرتجع وحده يخفّض
// المستحق؛ وهذا هو التدفق النقدي الراجع فعلًا.
import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type PurchaseReturn,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { today, useDocAction, useLookups } from "../commercial";
import { fmtDateDMY } from "../../dates";
import {
  createSupplierRefund,
  listSupplierRefunds,
  supplierRefundAction,
  type SupplierRefund,
} from "./api";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { ProcStatusBadge } from "./status";
import { EmptyState } from "../../components/EmptyState";

export default function SupplierRefundsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("procurement:create");
  const canPost = hasPerm("procurement:post");
  const canReverse = hasPerm("procurement:reverse");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/procurement/supplier-refunds/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useDefaultBranch();
  const [supplier, setSupplier] = useState("");
  const [returnId, setReturnId] = useState("");
  const [method, setMethod] = useState("CASH");
  const [treasury, setTreasury] = useState("");
  const [refundDate, setRefundDate] = useState(today());
  const [amount, setAmount] = useState(0);
  const [notes, setNotes] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");

  const returns = useLoad<PurchaseReturn[]>(
    () =>
      apiGet<PurchaseReturn[]>(
        `/purchasing/returns/?company=${companyId}&status=POSTED${
          supplier ? `&supplier=${supplier}` : ""
        }`,
      ),
    [companyId, supplier],
  );
  const selectedReturn = (returns.data ?? []).find(
    (r) => String(r.id) === returnId,
  );
  // قائمة المرتجعات لا تدعم فلترة ?supplier= — تُصفَّى هنا.
  const supplierReturns = (returns.data ?? []).filter(
    (r) => !supplier || r.supplier === Number(supplier),
  );
  const treasuryOptions = (lookups.treasury.data ?? []).filter((t) =>
    method === "CASH" ? t.kind === "CASH" : t.kind === "BANK",
  );

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    return q.toString();
  };
  const list = useLoad<SupplierRefund[]>(() => listSupplierRefunds(listUrl()), [
    companyId,
    debouncedSearch,
    status,
  ]);
  const reload = async () => {
    list.setData(await listSupplierRefunds(listUrl()));
  };
  const actions = useDocAction("/procurement/supplier-refunds", reload);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!branch) return setFormError("اختر الفرع.");
    if (!supplier) return setFormError("اختر المورّد.");
    if (!returnId) return setFormError("اختر مرتجع المورّد المرحّل.");
    if (!treasury) return setFormError("اختر حساب الخزينة/البنك.");
    if (amount <= 0) return setFormError("المبلغ يجب أن يكون أكبر من صفر.");
    setFormError(null);
    setSaving(true);
    try {
      await createSupplierRefund({
        company: companyId,
        branch: Number(branch),
        supplier: Number(supplier),
        purchase_return: Number(returnId),
        method,
        treasury_account: Number(treasury),
        refund_date: refundDate,
        amount,
        notes: notes || undefined,
      });
      setAmount(0);
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/procurement/supplier-refunds");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء الاسترداد");
    } finally {
      setSaving(false);
    }
  };

  const doPost = async (r: SupplierRefund) => {
    if (!window.confirm(`ترحيل الاسترداد ${r.number}؟ سيُقبض من المورّد في الخزينة بقيد محاسبي.`)) return;
    try {
      await supplierRefundAction(r.id, "post");
      setNotice(`تم ترحيل الاسترداد ${r.number} — قُبض من المورّد في الخزينة.`);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الترحيل");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "استرداد نقدي جديد" : "استرداد نقدي من الموردين"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "رد مبلغ من مورّد مقابل مرتجع مرحّل — قبض خزينة مستقل بقيد (مدين الخزينة / دائن الموردين)"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/procurement/supplier-refunds">← رجوع للقائمة</Link>
        </div>
      )}
      {notice && <div className="success-box">{notice}</div>}
      {isNew && canCreate && (
        <Card title="بيانات الاسترداد">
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
                <span>المورّد *</span>
                <select
                  value={supplier}
                  onChange={(e) => {
                    setSupplier(e.target.value);
                    setReturnId("");
                  }}
                  required
                >
                  <option value="">— اختر المورّد —</option>
                  {(lookups.suppliers.data ?? []).map((s) => (
                    <option key={s.id} value={String(s.id)}>
                      {s.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>مرتجع المورّد (مرحّل) *</span>
                <select
                  value={returnId}
                  onChange={(e) => setReturnId(e.target.value)}
                  required
                >
                  <option value="">— اختر المرتجع —</option>
                  {supplierReturns.map((r) => (
                    <option key={r.id} value={String(r.id)}>
                      {r.number} — {fmtMoney(r.total)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>طريقة الاسترداد *</span>
                <select
                  value={method}
                  onChange={(e) => {
                    setMethod(e.target.value);
                    setTreasury("");
                  }}
                >
                  <option value="CASH">نقدي (صندوق)</option>
                  <option value="BANK">بنك</option>
                </select>
              </label>
              <label className="field">
                <span>حساب الخزينة/البنك *</span>
                <select value={treasury} onChange={(e) => setTreasury(e.target.value)} required>
                  <option value="">— اختر الحساب —</option>
                  {treasuryOptions.map((t) => (
                    <option key={t.id} value={String(t.id)}>
                      {t.name} ({fmtMoney(t.current_balance)})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={refundDate} onChange={(v) => setRefundDate(v)} required />
              </label>
              <label className="field">
                <span>المبلغ *</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={amount || ""}
                  onChange={(e) => setAmount(Number(e.target.value))}
                  required
                />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            {selectedReturn && (
              <p className="muted">
                إجمالي المرتجع: {fmtMoney(selectedReturn.total)} — لا يجوز أن
                يتجاوز مجموع الاستردادات عليه إجماليه.
              </p>
            )}
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "إنشاء الاسترداد (مسودة)"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/procurement/supplier-refunds">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="استردادات الموردين">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/procurement/supplier-refunds/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الاسترداد أو المورّد…"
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
          <EmptyState title="لا توجد استردادات من الموردين بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th>
                  <th>التاريخ</th>
                  <th>المورّد</th>
                  <th>المرتجع</th>
                  <th>المبلغ</th>
                  <th>المتبقي من المرتجع</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(list.data ?? []).map((r) => (
                  <tr key={r.id}>
                    <td>{r.number ?? r.id}</td>
                    <td className="nowrap">{fmtDateDMY(r.refund_date)}</td>
                    <td>
                      {r.supplier_name ?? "—"}
                      <div className="muted small">
                        {r.method === "BANK" ? "بنك" : "نقدي"} · {r.treasury_name ?? "—"}
                      </div>
                    </td>
                    <td>{r.return_number ?? r.purchase_return}</td>
                    <td className="num">{fmtMoney(r.amount)}</td>
                    <td className="num">{r.return_remaining ? fmtMoney(r.return_remaining) : "—"}</td>
                    <td><ProcStatusBadge status={r.status} /></td>
                    <td className="row-actions">
                      <RowActions
                        primary={
                          r.status === "DRAFT" && canPost ? (
                            <Button variant="outline-primary" size="sm" type="button" disabled={actions.busy(r.id, "post")} onClick={() => void doPost(r)}
                            >
                              ترحيل
                            </Button>
                          ) : r.status === "POSTED" && canReverse ? (
                            <Button variant="outline-secondary" size="sm" type="button" disabled={actions.busy(r.id, "reverse")} onClick={() => actions.act(r.id, "reverse", r.number)}
                            >
                              عكس
                            </Button>
                          ) : null
                        }
                      />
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
