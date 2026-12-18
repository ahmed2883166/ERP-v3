// خصم المنبع: النسب المعرَّفة للشركة (المصرية القياسية تُبذَر عند أول
// استخدام: توريدات 1%، خدمات 3%، مهن حرة واستشارات 5%)، وتقرير
// المبالغ المخصومة لكل مورّد ولكل عميل في فترة (من الفواتير المرحّلة
// فقط). خصم المنبع نسبة على الصافي قبل الضريبة، ويخفّض المستحق.
import { useState, type FormEvent } from "react";
import {
  apiDelete,
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, StatusBadge } from "../../components/ui";
import { monthStart, today } from "../commercial";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

interface WhtRate {
  id: number;
  name: string;
  rate: string;
  is_active: boolean;
}

interface WhtRow {
  supplier_id?: number;
  supplier_name?: string;
  customer_id?: number;
  customer_name?: string;
  invoices: number;
  base: string;
  wht_amount: string;
}

interface WhtReport {
  date_from: string;
  date_to: string;
  note_ar: string;
  suppliers: WhtRow[];
  customers: WhtRow[];
  totals: {
    supplier_base: string;
    supplier_wht: string;
    customer_base: string;
    customer_wht: string;
  };
}

export function WithholdingPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // نسب الخصم إعداد للشركة كلها: الكتابة تحتاج نطاق كل الفروع أيضًا.
  const canEditCompany = hasPerm("core:branch_all");
  const canManage = hasPerm("tax:manage") && canEditCompany;
  const canManageBlocked = hasPerm("tax:manage") && !canEditCompany;
  const companyId = companyIdOf(user);

  const [name, setName] = useState("");
  const [rate, setRate] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });

  const rates = useLoad<WhtRate[]>(
    async () => apiGet<WhtRate[]>(`/tax/wht-rates/?company=${companyId}`),
    [companyId, refreshKey],
  );
  const report = useLoad<WhtReport>(
    async () =>
      apiGet<WhtReport>(
        `/tax/wht-report/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`,
      ),
    [companyId, applied.from, applied.to],
  );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId || !name.trim() || !rate) return;
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<WhtRate>("/tax/wht-rates/", {
        company: companyId,
        name: name.trim(),
        rate,
      });
      setName("");
      setRate("");
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ النسبة");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (id: number) => {
    if (!window.confirm("حذف نسبة خصم المنبع؟ لا يمكن التراجع عن الحذف.")) return;
    setFormError(null);
    try {
      await apiDelete(`/tax/wht-rates/${id}/`);
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف النسبة");
    }
  };

  return (
    <div>
      <PageHeader
        title="خصم المنبع"
        subtitle="نسبة على الصافي قبل الضريبة — تُخصم من المستحق للمورّد (2130)، ويخصمها العميل منا في البيع الآجل (1140)"
      />
      <Card title="نسب خصم المنبع">
        {rates.loading ? (
          <Loading />
        ) : rates.error ? (
          <ErrorBox message={rates.error} />
        ) : (
          <>
            {canManageBlocked && (
              <p className="muted">
                تعديل نسب الخصم يخص الشركة كلها — يحتاج صلاحية كل الفروع (branch:all) أو حساب مدير الشركة. العرض متاح لك.
              </p>
            )}
            <form onSubmit={submit}>
              <div className="form-grid">
                <label className="field">
                  <span>الاسم</span>
                  <input
                    type="text"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="مثال: توريدات"
                    disabled={!canManage}
                  />
                </label>
                <label className="field">
                  <span>النسبة %</span>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    max="100"
                    value={rate}
                    onChange={(e) => setRate(e.target.value)}
                    placeholder="مثال: 1"
                    disabled={!canManage}
                  />
                </label>
                <div className="form-actions">
                  <Button variant="primary" type="submit" disabled={!canManage || saving}>
                    {saving ? "جارٍ الحفظ…" : "إضافة نسبة"}
                  </Button>
                </div>
              </div>
              {formError && <ErrorBox message={formError} />}
            </form>
            {!rates.data || rates.data.length === 0 ? (
              <EmptyState title="لا توجد نسب بعد — النسب المصرية القياسية (1% / 3% / 5%) تُبذَر تلقائيًا عند أول فتح للصفحة." />
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الاسم</th>
                      <th>النسبة</th>
                      <th>نشطة</th>
                      {canManage && <th>إجراءات</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {rates.data.map((r) => (
                      <tr key={r.id}>
                        <td>{r.name}</td>
                        <td className="num">{r.rate}%</td>
                        <td>
                          <StatusBadge tone={r.is_active ? "green" : "grey"}>
                            {r.is_active ? "نشطة" : "موقوفة"}
                          </StatusBadge>
                        </td>
                        {canManage && (
                          <td>
                            <Button plain className="btn btn-ghost" type="button" onClick={() => remove(r.id)}>
                              حذف
                            </Button>
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </Card>
      <Card title="تقرير خصم المنبع">
        <ReportToolbar
          path="/tax/wht-report/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`}
          disabled={!report.data}
        />
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied({ from: dateFrom, to: dateTo })}
            >
              عرض
            </Button>
          </div>
        </div>
        {report.loading ? (
          <Loading />
        ) : report.error ? (
          <ErrorBox message={report.error} />
        ) : !report.data ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            <h4>مورّدون (خصمناه من المستحق لهم)</h4>
            {report.data.suppliers.length === 0 ? (
              <EmptyState title="لا توجد فواتير شراء بخصم منبع في هذه الفترة." />
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>المورّد</th>
                      <th>عدد الفواتير</th>
                      <th>الصافي قبل الضريبة</th>
                      <th>المخصوم</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.data.suppliers.map((r) => (
                      <tr key={r.supplier_id}>
                        <td>{r.supplier_name}</td>
                        <td className="num">{r.invoices}</td>
                        <td className="num">{fmtMoney(r.base)}</td>
                        <td className="num">{fmtMoney(r.wht_amount)}</td>
                      </tr>
                    ))}
                    <tr>
                      <td>
                        <strong>الإجمالي</strong>
                      </td>
                      <td colSpan={2}>—</td>
                      <td className="num">
                        <strong>{fmtMoney(report.data.totals.supplier_wht)}</strong>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}
            <h4>عملاء (خصموه منا في فواتير آجلة)</h4>
            {report.data.customers.length === 0 ? (
              <EmptyState title="لا توجد فواتير بيع بخصم منبع في هذه الفترة." />
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>العميل</th>
                      <th>عدد الفواتير</th>
                      <th>الصافي قبل الضريبة</th>
                      <th>المخصوم</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.data.customers.map((r) => (
                      <tr key={r.customer_id}>
                        <td>{r.customer_name}</td>
                        <td className="num">{r.invoices}</td>
                        <td className="num">{fmtMoney(r.base)}</td>
                        <td className="num">{fmtMoney(r.wht_amount)}</td>
                      </tr>
                    ))}
                    <tr>
                      <td>
                        <strong>الإجمالي</strong>
                      </td>
                      <td colSpan={2}>—</td>
                      <td className="num">
                        <strong>{fmtMoney(report.data.totals.customer_wht)}</strong>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}
            <p className="muted">{report.data.note_ar}</p>
          </>
        )}
      </Card>
    </div>
  );
}
