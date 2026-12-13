import { Fragment, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  apiPostNoBody,
  companyIdOf,
  fmtMoney,
  type CustomerAdvance,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, type BadgeTone } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { today, useLookups } from "./commercial";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { EmptyState } from "../components/EmptyState";
import { Button } from "../components/Button";
import { missingReason } from "../forms/validation";

const STATUS_BADGE: Record<CustomerAdvance["status"], { label: string; tone: BadgeTone }> = {
  OPEN: { label: "مفتوحة", tone: "blue" },
  PARTIALLY_RECOGNIZED: { label: "معترف بها جزئيًا", tone: "amber" },
  RECOGNIZED: { label: "معترف بها بالكامل", tone: "green" },
  REVERSED: { label: "معكوسة", tone: "red" },
};

export default function CustomerAdvancesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canPost = hasPerm("retail:post");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/retail/customer-advances/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [customer, setCustomer] = useState("");
  const [branch, setBranch] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [advanceDate, setAdvanceDate] = useState(today());
  const [amount, setAmount] = useState("");
  const [notes, setNotes] = useState("");

  // اعتراف بالإيراد لدفعة محددة (نموذج مضمّن أسفل الصف).
  const [recognizingId, setRecognizingId] = useState<number | null>(null);
  const [recAmount, setRecAmount] = useState("");
  const [recDate, setRecDate] = useState(today());
  const [recRevenueCode, setRecRevenueCode] = useState("4000");
  const [recNotes, setRecNotes] = useState("");

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    return `/retail/customer-advances/?${q.toString()}`;
  };
  const advances = useLoad<CustomerAdvance[]>(
    () => apiGet<CustomerAdvance[]>(listUrl()),
    [companyId, debouncedSearch, dateFrom, dateTo],
  );
  const refresh = async () => {
    advances.setData(await apiGet<CustomerAdvance[]>(listUrl()));
  };

  // الزرار مقفول لحد ما البيانات المطلوبة توصل.
  const createBlocker = missingReason([
    { label: "العميل", ok: Boolean(customer) },
    { label: "الفرع", ok: Boolean(branch) },
    { label: "حساب الخزينة", ok: Boolean(treasuryAccount) },
    { label: "مبلغ أكبر من صفر", ok: Number(amount) > 0 },
  ]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!customer) return setFormError("اختر العميل.");
    if (!branch) return setFormError("اختر الفرع.");
    if (!treasuryAccount) return setFormError("اختر حساب الخزينة / البنك.");
    if (!(Number(amount) > 0)) return setFormError("أدخل مبلغًا صحيحًا أكبر من صفر.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<CustomerAdvance>("/retail/customer-advances/", {
        company: companyId,
        branch: Number(branch),
        customer: Number(customer),
        treasury_account: Number(treasuryAccount),
        advance_date: advanceDate,
        amount: Number(amount),
        notes: notes || undefined,
      });
      setAmount("");
      setNotes("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/retail/customer-advances");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الدفعة المقدمة");
    } finally {
      setSaving(false);
    }
  };

  const runAction = async (id: number, fn: () => Promise<unknown>) => {
    setActionError(null);
    setBusyId(id);
    try {
      await fn();
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setBusyId(null);
    }
  };

  const openRecognize = (adv: CustomerAdvance) => {
    setRecognizingId(adv.id);
    setRecAmount(String(Number(adv.remaining_amount)));
    setRecDate(today());
    setRecRevenueCode("4000");
    setRecNotes("");
  };

  const submitRecognize = async (adv: CustomerAdvance) => {
    if (!(Number(recAmount) > 0)) return setActionError("أدخل مبلغ اعتراف صحيحًا أكبر من صفر.");
    if (Number(recAmount) > Number(adv.remaining_amount)) {
      return setActionError("مبلغ الاعتراف أكبر من المتبقي من الدفعة المقدمة.");
    }
    await runAction(adv.id, async () => {
      await apiPost<CustomerAdvance>(`/retail/customer-advances/${adv.id}/recognize/`, {
        amount: Number(recAmount),
        recognition_date: recDate || undefined,
        revenue_account_code: recRevenueCode || "4000",
        notes: recNotes || undefined,
      });
      setRecognizingId(null);
    });
  };

  const reverseAdvance = async (adv: CustomerAdvance) => {
    if (!window.confirm(`عكس الدفعة المقدمة ${adv.number ?? adv.id}؟ سيُردّ المبلغ من الخزينة ويُلغى الالتزام.`)) return;
    await runAction(adv.id, () =>
      apiPostNoBody<CustomerAdvance>(`/retail/customer-advances/${adv.id}/reverse/`),
    );
  };

  const reverseRecognition = async (adv: CustomerAdvance, recognitionId: number) => {
    if (!window.confirm("عكس هذا الاعتراف بالإيراد؟ سيعود المبلغ إلى التزام الإيراد المقدم.")) return;
    await runAction(adv.id, () =>
      apiPostNoBody<CustomerAdvance>(
        `/retail/customer-advances/${adv.id}/recognitions/${recognitionId}/reverse/`,
      ),
    );
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "دفعة مقدمة جديدة" : "الدفعات المقدمة من العملاء"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "مبالغ مقبوضة قبل الفاتورة — التزام إيراد مقدم (2140) يُعترف به إيرادًا عند الاستحقاق"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/customer-advances">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات الدفعة">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>العميل *</span>
                <select value={customer} onChange={(e) => setCustomer(e.target.value)} required>
                  <option value="">— اختر العميل —</option>
                  {(lookups.customers.data ?? []).map((c) => (
                    <option key={c.id} value={String(c.id)}>{c.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>الفرع *</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>{b.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>حساب الخزينة / البنك *</span>
                <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)} required>
                  <option value="">— اختر الحساب —</option>
                  {(lookups.treasury.data ?? []).map((t) => (
                    <option key={t.id} value={String(t.id)}>
                      {t.name} ({t.kind})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={advanceDate} onChange={(v) => setAdvanceDate(v)} required />
              </label>
              <label className="field">
                <span>المبلغ *</span>
                <input type="number" step="0.01" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} required />
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            <p className="muted small">
              تُسجَّل النقدية مقابل التزام إيراد مقدم، دون المساس بذمم العميل أو الإيراد حتى الاعتراف.
            </p>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button
                variant="primary"
                type="submit"
                disabled={saving || Boolean(createBlocker)}
                title={createBlocker ?? undefined}
              >
                {saving ? "جارٍ الحفظ…" : "حفظ الدفعة المقدمة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/retail/customer-advances">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="قائمة الدفعات المقدمة">
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-primary" to="/retail/customer-advances/new">+ دفعة مقدمة جديدة</Link>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الدفعة أو اسم العميل…"
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(advances.data ?? []).length}
          onClear={() => {
            setSearch("");
            setDateFrom("");
            setDateTo("");
          }}
        />
        <ErrorBox message={actionError} />
        {advances.loading ? (
          <Loading />
        ) : advances.error ? (
          <ErrorBox message={advances.error} />
        ) : (advances.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد دفعات مقدمة بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الرقم</th><th>التاريخ</th><th>العميل</th><th>حساب الخزينة</th>
                  <th>المبلغ</th><th>المعترف به</th><th>المتبقي</th><th>الحالة</th><th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(advances.data ?? []).map((adv) => {
                  const badge = STATUS_BADGE[adv.status] ?? { label: adv.status, tone: "grey" as BadgeTone };
                  const remaining = Number(adv.remaining_amount);
                  const busy = busyId === adv.id;
                  return (
                    <Fragment key={adv.id}>
                      <tr>
                        <td>{adv.number ?? adv.id}</td>
                        <td className="nowrap">{fmtDateDMY(adv.advance_date)}</td>
                        <td>{adv.customer_name ?? "—"}</td>
                        <td>{adv.treasury_account_name ?? "—"}</td>
                        <td>{fmtMoney(adv.amount)}</td>
                        <td>{fmtMoney(adv.recognized_amount)}</td>
                        <td>{fmtMoney(remaining)}</td>
                        <td><StatusBadge tone={badge.tone}>{badge.label}</StatusBadge></td>
                        <td>
                          {canPost && adv.status !== "REVERSED" && remaining > 0 && (
                            <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => (recognizingId === adv.id ? setRecognizingId(null) : openRecognize(adv))}>
                              اعتراف بالإيراد
                            </Button>
                          )}{" "}
                          {canPost && adv.status !== "REVERSED" && (
                            <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => reverseAdvance(adv)}>
                              عكس الدفعة
                            </Button>
                          )}
                        </td>
                      </tr>
                      {recognizingId === adv.id && (
                        <tr key={`${adv.id}-recognize`}>
                          <td colSpan={9}>
                            <div className="form-grid">
                              <label className="field">
                                <span>مبلغ الاعتراف *</span>
                                <input type="number" step="0.01" min="0" max={remaining}
                                  value={recAmount} onChange={(e) => setRecAmount(e.target.value)} />
                              </label>
                              <label className="field">
                                <span>تاريخ الاعتراف</span>
                                <DateInput value={recDate} onChange={(v) => setRecDate(v)} />
                              </label>
                              <label className="field">
                                <span>حساب الإيراد</span>
                                <input value={recRevenueCode} onChange={(e) => setRecRevenueCode(e.target.value)} />
                              </label>
                              <label className="field">
                                <span>ملاحظات الاعتراف</span>
                                <input value={recNotes} onChange={(e) => setRecNotes(e.target.value)} />
                              </label>
                            </div>
                            <div className="form-actions">
                              <Button variant="primary" type="button" disabled={busy} onClick={() => submitRecognize(adv)}>
                                {busy ? "جارٍ الاعتراف…" : "تأكيد الاعتراف"}
                              </Button>
                              <Button variant="primary" type="button" disabled={busy} onClick={() => setRecognizingId(null)}>
                                إلغاء
                              </Button>
                            </div>
                          </td>
                        </tr>
                      )}
                      {(adv.recognitions ?? []).length > 0 && (
                        <tr key={`${adv.id}-recognitions`}>
                          <td colSpan={9}>
                            <span className="muted small">الاعترافات: </span>
                            {(adv.recognitions ?? []).map((rec) => (
                              <span key={rec.id} className="small">
                                {fmtDateDMY(rec.recognition_date)}: {fmtMoney(rec.amount)} (حساب {rec.revenue_account_code})
                                {rec.reversed ? " — معكوس" : ""}
                                {canPost && !rec.reversed && adv.status !== "REVERSED" && (
                                  <>
                                    {" "}
                                    <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => reverseRecognition(adv, rec.id)}>
                                      عكس الاعتراف
                                    </Button>
                                  </>
                                )}
                                {"؛ "}
                              </span>
                            ))}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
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
