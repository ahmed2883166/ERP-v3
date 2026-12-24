import { useEffect, useState, type FormEvent } from "react";
import { useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  hrApi,
  type InsuranceDues,
  type InsuranceSettlement,
  type InsuranceSettlementPreview,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { RowActions } from "../../components/RowActions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, CreateLink,
  DataTable,
} from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { labelOfStatus } from "../../labels";

function currentMonth(): string {
  return todayISO().slice(0, 7);
}

/** أسماء الشهور بالعربية — القائمة تُعرض عربية بدل منتقي الشهر الإنجليزي. */
const AR_MONTHS = [
  "يناير",
  "فبراير",
  "مارس",
  "أبريل",
  "مايو",
  "يونيو",
  "يوليو",
  "أغسطس",
  "سبتمبر",
  "أكتوبر",
  "نوفمبر",
  "ديسمبر",
];

/** آخر ٣٦ شهرًا (الحالي ثم الأقدم) — قيمة كل خيار YYYY-MM. */
function monthOptions(count = 36): { value: string; label: string }[] {
  const options: { value: string; label: string }[] = [];
  const now = new Date();
  let year = now.getFullYear();
  let month = now.getMonth();
  for (let index = 0; index < count; index += 1) {
    options.push({ value: `${year}-${String(month + 1).padStart(2, "0")}`, label: `${AR_MONTHS[month]} ${year}` });
    month -= 1;
    if (month < 0) {
      month = 11;
      year -= 1;
    }
  }
  return options;
}

const STATUS_LABEL: Record<string, string> = {
  DRAFT: "مسودة",
  PARTIAL: "مسدد جزئيًا",
  PAID: "مسدد بالكامل",
  CANCELLED: "ملغي",
};

/** مستندات سداد تأمينات الموظفين للجهة: حصتا الشهر من المرتبات، والسداد من خزينة/بنك. */
export default function InsuranceSettlementsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const canPost = hasPerm("hr:post");
  const canReverse = hasPerm("hr:reverse");
  const companyId = companyIdOf(user);
  const isNew = Boolean(useMatch("/hr/insurance-settlements/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [acting, setActing] = useState<number | null>(null);

  const [periodKey, setPeriodKey] = useState(currentMonth());
  const [authority, setAuthority] = useState("");
  const [notes, setNotes] = useState("");
  const [preview, setPreview] = useState<InsuranceSettlementPreview | null>(null);

  const [payingId, setPayingId] = useState<number | null>(null);
  const [payAmount, setPayAmount] = useState("");
  const [payAccount, setPayAccount] = useState("");
  const [payDate, setPayDate] = useState(todayISO());

  const dues = useLoad<InsuranceDues>(() => hrApi.insuranceSettlements.dues());
  const documents = useLoad<InsuranceSettlement[]>(
    () => hrApi.insuranceSettlements.list(companyId ?? 0),
    [companyId],
  );
  const authorities = useLoad(() => hrApi.insuranceSettlements.authorities(companyId ?? 0), [companyId]);
  const treasuryAccounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );

  // معاينة الشهر تظهر فورًا عند فتح الشاشة وعند تغيير الشهر أو الجهة.
  useEffect(() => {
    if (!isNew || !periodKey) return;
    void loadPreview(periodKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isNew, periodKey, authority]);

  const refresh = async () => {
    documents.setData(await hrApi.insuranceSettlements.list(companyId ?? 0));
    dues.setData(await hrApi.insuranceSettlements.dues());
  };

  // الجهة الافتراضية تُختار تلقائيًا من جدول الجهات (لا كتابة حرة).
  useEffect(() => {
    if (authority || !authorities.data?.length) return;
    const preferred = authorities.data.find((row) => row.is_default) ?? authorities.data[0];
    setAuthority(String(preferred.id));
  }, [authorities.data, authority]);

  const loadPreview = async (month: string) => {
    setFormError(null);
    try {
      const body = await hrApi.insuranceSettlements.preview(month, authority ? Number(authority) : undefined);
      setPreview(body);
    } catch (err) {
      setPreview(null);
      setFormError(err instanceof Error ? err.message : "تعذّرت قراءة مستحق الشهر");
    }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSaving(true);
    try {
      await hrApi.insuranceSettlements.create({
        period_key: periodKey,
        authority: authority ? Number(authority) : null,
        notes,
      });
      setNotes("");
      await refresh();
      navigate("/hr/insurance-settlements");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء المستند");
    } finally {
      setSaving(false);
    }
  };

  const startPay = (document: InsuranceSettlement) => {
    setPayingId(document.id);
    setPayAmount(String(document.remaining_amount));
    setPayAccount(document.treasury_account ? String(document.treasury_account) : "");
    setPayDate(todayISO());
    setFormError(null);
  };

  const pay = async (document: InsuranceSettlement) => {
    setActing(document.id);
    setFormError(null);
    try {
      await hrApi.insuranceSettlements.pay(document.id, {
        amount: payAmount,
        treasury_account: Number(payAccount),
        payment_date: payDate,
      });
      setPayingId(null);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر السداد");
    } finally {
      setActing(null);
    }
  };

  const cancel = async (document: InsuranceSettlement) => {
    const reason = window.prompt(`سبب إلغاء مستند ${document.period_key}؟`);
    if (!reason) return;
    setActing(document.id);
    setFormError(null);
    try {
      await hrApi.insuranceSettlements.cancel(document.id, reason);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الإلغاء");
    } finally {
      setActing(null);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "مستند سداد تأمينات جديد" : "سداد تأمينات الموظفين"}
        subtitle={
          isNew
            ? "اختر الشهر — يُجمع حصة الموظف وصاحب العمل من دورات المرتبات المرحّلة"
            : "سداد تأمينات شهر محدد للجهة (حصتا الموظف والشركة). لسداد التزام آخر استخدم «تسويات الالتزامات»"
        }
      />

      {formError && <ErrorBox message={formError} />}

      {!isNew && (
        <>
          <Card title="المتبقي للجهة (حساب ٢٢١٠)">
            {dues.loading ? (
              <Loading />
            ) : (
              <div className="d-flex flex-wrap gap-4">
                <div>
                  <div className="text-muted small">رصيد الالتزام في الدفتر</div>
                  <div className="fs-5">{fmtMoney(dues.data?.ledger_due ?? "0")}</div>
                </div>
                <div>
                  <div className="text-muted small">عليه مستندات مفتوحة</div>
                  <div className="fs-5">{fmtMoney(dues.data?.documented_due ?? "0")}</div>
                </div>
                <div>
                  <div className="text-muted small">بلا مستند شهر (سداد سابق/قيد يدوي)</div>
                  <div className="fs-5">{fmtMoney(dues.data?.undocumented_due ?? "0")}</div>
                </div>
              </div>
            )}
          </Card>

          <Card title="المستندات">
            <div className="mb-2">
              <CreateLink className="btn btn-primary" to="/hr/insurance-settlements/new">+ مستند جديد</CreateLink>
            </div>
            {documents.loading ? (
              <Loading />
            ) : !documents.data?.length ? (
              <EmptyState title="لا مستندات بعد" description="أنشئ مستند الشهر بعد ترحيل دورة المرتبات." />
            ) : (
              <div className="table-responsive-none">
                <DataTable
                  columns={[
                             { key: "c1", header: "الشهر", render: (document) => document.period_key },
                             { key: "c2", header: "الجهة", render: (document) => document.authority_name },
                             {
                      key: "c3",
                      header: "حصة الموظف",
                      render: (document) => fmtMoney(document.total_employee),
                    },
                             { key: "c5", header: "الإجمالي", render: (document) => fmtMoney(document.total_amount) },
                             {
                      key: "c8",
                      header: "الحالة",
                      render: (document) => (
                        // شارة موحّدة مع باقي الشاشات: بادج بعرض المحتوى — الشارة
                        // القديمة كانت بتتمدد بعرض الكارت كله في وضع الكروت.
                        // الشارة بعرض المحتوى في وضع الكروت (align-self) — بدونها
                        // كانت تتمدد بعرض الكارت كله كشريط.
                        <span style={{ alignSelf: "flex-start" }}>
                          <StatusBadge
                            tone={
                              document.status === "PAID"
                                ? "green"
                                : document.status === "CANCELLED"
                                  ? "grey"
                                  : "amber"
                            }
                          >
                            {labelOfStatus(STATUS_LABEL, document.status)}
                          </StatusBadge>
                        </span>
                      ),
                    },
                             {
                      key: "actions",
                      header: "",
                      className: "nowrap",
                      render: (document) => (
                        <RowActions
                          primary={
                            canPost && (document.status === "DRAFT" || document.status === "PARTIAL") ? (
                              <Button className="btn btn-sm btn-outline-primary" onClick={() => startPay(document)}>
                                سداد
                              </Button>
                            ) : null
                          }
                        >
                          {canReverse && document.status !== "CANCELLED" && (
                            <Button className="btn btn-sm btn-outline-danger" onClick={() => cancel(document)} disabled={acting === document.id}>
                              إلغاء
                            </Button>
                          )}
                          <Button className="btn btn-sm btn-outline-secondary" onClick={() => setExpandedId(expandedId === document.id ? null : document.id)}>
                            {expandedId === document.id ? "إخفاء التفاصيل" : "التفاصيل"}
                          </Button>
                        </RowActions>
                      ),
                    },
                           ]}
                  rows={documents.data}
        renderDetailRow={(document) =>
          expandedId === document.id ? (
          <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>حصة صاحب العمل: <strong>{fmtMoney(document.total_employer)}</strong></span>
            <span>المسدَّد: <strong>{fmtMoney(document.amount_paid)}</strong></span>
            <span>المتبقي: <strong>{fmtMoney(document.remaining_amount)}</strong></span>
          </div>
          ) : null
        }
                  rowKey={(document) => document.id}
  tableClassName="table--mobile-cards"
/>
              </div>
            )}
          </Card>

          {payingId !== null && (
            <Card title="سداد المستند">
              <div className="row g-2 align-items-end">
                <div className="col-12 col-md-3">
                  <label className="form-label">المبلغ</label>
                  <input className="form-control" value={payAmount} onChange={(e) => setPayAmount(e.target.value)} />
                </div>
                <div className="col-12 col-md-4">
                  <label className="form-label">خزينة / بنك</label>
                  <select className="form-select" value={payAccount} onChange={(e) => setPayAccount(e.target.value)}>
                    <option value="">— اختر —</option>
                    {(treasuryAccounts.data ?? []).map((account) => (
                      <option key={account.id} value={account.id}>
                        {account.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="col-12 col-md-3">
                  <label className="form-label">تاريخ السداد</label>
                  <DateInput value={payDate} onChange={setPayDate} />
                </div>
                <div className="col-12 col-md-2 d-flex gap-2">
                  <Button
                    className="btn btn-primary"
                    onClick={() => {
                      const document = documents.data?.find((row) => row.id === payingId);
                      if (document) void pay(document);
                    }}
                    disabled={!payAccount || !payAmount || acting !== null}
                  >
                    تأكيد السداد
                  </Button>
                  <Button className="btn btn-outline-secondary" onClick={() => setPayingId(null)}>
                    إلغاء
                  </Button>
                </div>
              </div>
              <div className="text-muted small mt-2">
                القيد: مدين ٢٢١٠ التأمينات / دائن الخزينة المختارة — وينقص رصيد الخزينة بالمبلغ.
              </div>
            </Card>
          )}
        </>
      )}

      {isNew && (
        <Card title="بيانات المستند">
          <form onSubmit={submit}>
            <div className="row g-3">
              <div className="col-12 col-md-3">
                <label className="form-label">الشهر</label>
                <select
                  className="form-select"
                  value={periodKey}
                  onChange={(e) => setPeriodKey(e.target.value)}
                >
                  {monthOptions().map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="col-12 col-md-4">
                <label className="form-label">الجهة</label>
                <select
                  className="form-select"
                  value={authority}
                  onChange={(e) => setAuthority(e.target.value)}
                >
                  {!authorities.data?.length && <option value="">لا جهات مسجلة</option>}
                  {(authorities.data ?? []).map((row) => (
                    <option key={row.id} value={row.id}>
                      {row.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="col-12 col-md-5">
                <label className="form-label">ملاحظات</label>
                <input className="form-control" value={notes} onChange={(e) => setNotes(e.target.value)} />
              </div>
            </div>

            {preview && (
              <div className="row g-3 mt-1">
                <div className="col-6 col-md-3">
                  <div className="text-muted small">حصة الموظف</div>
                  <div className="fs-6">{fmtMoney(preview.total_employee)}</div>
                </div>
                <div className="col-6 col-md-3">
                  <div className="text-muted small">حصة صاحب العمل</div>
                  <div className="fs-6">{fmtMoney(preview.total_employer)}</div>
                </div>
                <div className="col-6 col-md-3">
                  <div className="text-muted small">إجمالي المستحق</div>
                  <div className="fs-5 fw-bold">{fmtMoney(preview.total_amount)}</div>
                </div>
                <div className="col-6 col-md-3">
                  <div className="text-muted small">حالة الشهر</div>
                  <div className="fs-6">
                    {preview.has_document
                      ? `يوجد مستند (${STATUS_LABEL[preview.document_status] ?? preview.document_status})`
                      : "لا مستند بعد"}
                  </div>
                </div>
              </div>
            )}

            <div className="d-flex gap-2 mt-3">
              <Button className="btn btn-primary" type="submit" disabled={saving || preview?.has_document}>
                حفظ المستند
              </Button>
              <Button className="btn btn-outline-secondary" type="button" onClick={() => void loadPreview(periodKey)}>
                معاينة الشهر
              </Button>
              <Button className="btn btn-outline-secondary" type="button" onClick={() => navigate("/hr/insurance-settlements")}>
                رجوع للسجل
              </Button>
            </div>
            {preview && preview.total_amount === "0" && (
              <div className="text-muted small mt-2">
                لا مستحق مرحّل لهذا الشهر — رحّل دورة المرتبات أولًا. آخر مستند: {fmtDateDMY(todayISO())}
              </div>
            )}
          </form>
        </Card>
      )}
    </div>
  );
}
