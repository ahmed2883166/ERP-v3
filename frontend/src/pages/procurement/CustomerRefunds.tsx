// استرداد نقدي للعملاء (البند 6): مستند مستقل مرتبط بإيصال تحصيل —
// صرف خزينة مقابل العملاء (1100)، لا إيصال سالب ولا قيد يدوي.
import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type CustomerReceipt,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { DataTable, Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { today, useDocAction, useLookups } from "../commercial";
import { fmtDateDMY } from "../../dates";
import {
  createCustomerRefund,
  customerRefundAction,
  listCustomerRefunds,
  type CustomerRefund,
} from "./api";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { ProcStatusBadge } from "./status";
import { EmptyState } from "../../components/EmptyState";
import { SearchSelect } from "../../components/SearchSelect";

export default function CustomerRefundsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("procurement:create");
  const canPost = hasPerm("procurement:post");
  const canReverse = hasPerm("procurement:reverse");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/procurement/customer-refunds/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useDefaultBranch();
  const [customer, setCustomer] = useState("");
  const [receiptId, setReceiptId] = useState("");
  const [treasury, setTreasury] = useState("");
  const [refundDate, setRefundDate] = useState(today());
  const [amount, setAmount] = useState(0);
  const [notes, setNotes] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");

  const receipts = useLoad<CustomerReceipt[]>(
    () =>
      apiGet<CustomerReceipt[]>(
        `/retail/customer-receipts/?company=${companyId}${
          customer ? `&customer=${customer}` : ""
        }`,
      ),
    [companyId, customer],
  );
  const selectedReceipt = (receipts.data ?? []).find(
    (r) => String(r.id) === receiptId,
  );
  // قائمة الإيصالات لا تدعم فلترة ?customer= — تُصفَّى هنا.
  const customerReceipts = (receipts.data ?? []).filter(
    (r) => !customer || r.customer === Number(customer),
  );

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    return q.toString();
  };
  const list = useLoad<CustomerRefund[]>(() => listCustomerRefunds(listUrl()), [
    companyId,
    debouncedSearch,
    status,
  ]);
  const reload = async () => {
    list.setData(await listCustomerRefunds(listUrl()));
  };
  const actions = useDocAction("/procurement/customer-refunds", reload);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!branch) return setFormError("اختر الفرع.");
    if (!customer) return setFormError("اختر العميل.");
    if (!receiptId) return setFormError("اختر إيصال التحصيل.");
    if (!treasury) return setFormError("اختر حساب الخزينة/البنك.");
    if (amount <= 0) return setFormError("المبلغ يجب أن يكون أكبر من صفر.");
    setFormError(null);
    setSaving(true);
    try {
      await createCustomerRefund({
        company: companyId,
        branch: Number(branch),
        customer: Number(customer),
        receipt: Number(receiptId),
        treasury_account: Number(treasury),
        refund_date: refundDate,
        amount,
        notes: notes || undefined,
      });
      setAmount(0);
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/procurement/customer-refunds");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء الاسترداد");
    } finally {
      setSaving(false);
    }
  };

  const doPost = async (r: CustomerRefund) => {
    if (!window.confirm(`ترحيل الاسترداد ${r.number}؟ سيُصرف من الخزينة للعميل بقيد محاسبي.`)) return;
    try {
      await customerRefundAction(r.id, "post");
      setNotice(`تم ترحيل الاسترداد ${r.number} — صُرف من الخزينة للعميل.`);
      await reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الترحيل");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "استرداد نقدي جديد" : "استرداد نقدي للعملاء"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "رد مبلغ لعميل مقابل إيصال تحصيل سابق — صرف خزينة مستقل بقيد (مدين العملاء / دائن الخزينة)"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/procurement/customer-refunds">← رجوع للقائمة</Link>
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
                <span>العميل *</span>
                <SearchSelect
                  bare
                  required
                  ariaLabel="العميل"
                  value={customer}
                  onChange={(v) => {
                    setCustomer(v);
                    setReceiptId("");
                  }}
                  emptyLabel={null}
                  placeholder="اكتب الاسم أو الموبايل"
                  options={(lookups.customers.data ?? []).map((c) => ({
                    value: String(c.id),
                    label: c.name,
                    extra: [c.phone, c.tax_number].filter(Boolean).join(" "),
                  }))}
                />
              </label>
              <label className="field">
                <span>إيصال التحصيل *</span>
                <select
                  value={receiptId}
                  onChange={(e) => setReceiptId(e.target.value)}
                  required
                >
                  <option value="">— اختر الإيصال —</option>
                  {customerReceipts.map((r) => (
                    <option key={r.id} value={String(r.id)}>
                      {r.number} — {fmtMoney(r.amount)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>حساب الخزينة/البنك *</span>
                <select value={treasury} onChange={(e) => setTreasury(e.target.value)} required>
                  <option value="">— اختر الحساب —</option>
                  {(lookups.treasury.data ?? []).map((t) => (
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
            {selectedReceipt && (
              <p className="muted">
                مبلغ الإيصال: {fmtMoney(selectedReceipt.amount)} — لا يجوز أن
                يتجاوز مجموع الاستردادات عليه مبلغه.
              </p>
            )}
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "إنشاء الاسترداد (مسودة)"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/procurement/customer-refunds">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="استردادات العملاء">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/procurement/customer-refunds/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الاسترداد أو العميل…"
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
          <EmptyState title="لا توجد استردادات للعملاء بعد." />
        ) : (
                    <DataTable
            tableClassName="table--mobile-cards"
            rows={list.data ?? []}
            rowKey={(r) => r.id}
            columns={[
              {
                // «التاريخ» نزل سطرًا ثانويًا تحت الرقم: العمودان كانا يخرجان
                // الجدول 13px عن الحاوية عند 1024 (679 مقابل 666).
                key: "c0",
                header: "الرقم",
                // السطر الثانوي في DataTable بيرندر لأعمدة الاسم بس، فالرقم
                // والتاريخ تحت بعض بيتكتبوا هنا مباشرة.
                render: (r) => (
                  <span className="cell-name">
                    <span className="cell-name__primary">{r.number ?? r.id}</span>
                    <span className="cell-name__secondary">{fmtDateDMY(r.refund_date)}</span>
                  </span>
                ),
              },
              {
                // «الإيصال» و«الخزينة» نزلوا سطرًا ثانويًا تحت اسم العميل:
                // عمودان كانا يخرجان الجدول عن الحاوية عند 1024.
                key: "c2",
                header: "العميل",
                emphasis: "name",
                render: (r) => r.customer_name ?? "—",
                // السطر الثانوي بيتبنى من الموجود بس: «إيصال — · —» كان بيطبع
                // مرجع إيصال فاضي كأنه بيانات.
                secondary: (r) => {
                  const ref = r.receipt_number ?? r.receipt;
                  const parts = [ref ? `إيصال ${ref}` : null, r.treasury_name || null].filter(Boolean);
                  return parts.length ? parts.join(" · ") : undefined;
                },
              },
              {
                key: "c5",
                header: "المبلغ",
                numeric: true,
                render: (r) => fmtMoney(r.amount),
              },
              {
                key: "c6",
                header: "المتبقي",
                numeric: true,
                render: (r) => r.receipt_remaining ? fmtMoney(r.receipt_remaining) : "—",
              },
              {
                key: "c7",
                header: "الحالة",
                render: (r) => <ProcStatusBadge status={r.status} />,
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (r) => (
                  <>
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
                  </>
                ),
              },
            ]}
          />
        )}
      </Card>
        </>
      )}
    </div>
  );
}
