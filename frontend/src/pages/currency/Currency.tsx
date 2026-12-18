// العملات الأجنبية وأسعار الصرف + إعادة تقييم الأرصدة الأجنبية.
// الأسعار تُدخل يدويًا من الإدارة (لا مصدر أسعار حي)؛ سعر الصرف
// الفعّال في تاريخ هو أحدث سعر بتاريخ ≤ ذلك التاريخ.
// إعادة التقييم: قيد واحد متوازن بفروق الصرف (4710 ربح / 5710 خسارة)،
// قابل للعكس كأي قيد، وإعادة التشغيل بالسعر نفسه لا ترحّل شيئًا.
import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { today } from "../commercial";
import { InvoiceFxRevaluationPanel } from "./InvoiceFxRevaluationPanel";
import { fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

interface CurrencyInfo {
  id: number;
  code: string;
  name_ar: string;
  name_en: string;
  symbol: string;
}

interface ExchangeRate {
  id: number;
  currency: number;
  currency_code: string;
  currency_name: string;
  rate_date: string;
  rate: string;
  created_at: string;
}

interface RevalDetail {
  account_code: string;
  account_name: string;
  kind: string;
  balance_fc: string;
  balance_base: string;
  target_base: string;
  difference: string;
}

interface RevalPreview {
  currency: string;
  currency_name: string;
  rate: string;
  as_of_date: string;
  details: RevalDetail[];
  total_difference: string;
}

export function CurrencyPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canManage = hasPerm("currency:manage") && hasPerm("core:branch_all");
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/currency/new"));
  const navigate = useNavigate();
  const companyId = companyIdOf(user);

  const [currencyId, setCurrencyId] = useState("");
  const [rateDate, setRateDate] = useState(today());
  const [rate, setRate] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [revalCurrency, setRevalCurrency] = useState("");
  const [revalDate, setRevalDate] = useState(today());
  const [preview, setPreview] = useState<RevalPreview | null>(null);
  const [revalError, setRevalError] = useState<string | null>(null);
  const [revalBusy, setRevalBusy] = useState(false);
  const [postedNote, setPostedNote] = useState<string | null>(null);

  const data = useLoad(async () => {
    const [list, rates] = await Promise.all([
      apiGet<{ base_currency: CurrencyInfo; currencies: CurrencyInfo[] }>(
        `/currency/list/?company=${companyId}`,
      ),
      apiGet<ExchangeRate[]>(`/currency/rates/?company=${companyId}`),
    ]);
    return { list, rates };
  }, [companyId]);

  const refresh = async () => {
    const rates = await apiGet<ExchangeRate[]>(
      `/currency/rates/?company=${companyId}`,
    );
    data.setData((d) => (d ? { ...d, rates } : d));
  };

  const foreign = (data.data?.list.currencies ?? []).filter(
    (c) => c.id !== data.data?.list.base_currency.id,
  );

  const submitRate = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId || !currencyId || !rate) return;
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<ExchangeRate>("/currency/rates/", {
        company: companyId,
        currency: Number(currencyId),
        rate_date: rateDate,
        rate,
      });
      setRate("");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ سعر الصرف");
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/currency");
    } finally {
      setSaving(false);
    }
  };

  const removeRate = async (id: number) => {
    if (!window.confirm("حذف سعر الصرف؟ الأسعار المحذوفة تُغيّر تقييم أرصدة العملات في التقارير.")) return;
    setFormError(null);
    try {
      await apiDelete(`/currency/rates/${id}/`);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف سعر الصرف");
    }
  };

  const loadPreview = async () => {
    if (!revalCurrency) return;
    setRevalError(null);
    setPostedNote(null);
    setRevalBusy(true);
    try {
      const p = await apiGet<RevalPreview>(
        `/currency/revaluation/?company=${companyId}&currency=${revalCurrency}&date=${revalDate}`,
      );
      setPreview(p);
    } catch (err) {
      setPreview(null);
      setRevalError(err instanceof Error ? err.message : "تعذّر المعاينة");
    } finally {
      setRevalBusy(false);
    }
  };

  const postRevaluation = async () => {
    if (!revalCurrency) return;
    setRevalError(null);
    setRevalBusy(true);
    try {
      const res = await apiPost<{
        preview: RevalPreview;
        journal_number: string | null;
        posted: boolean;
      }>("/currency/revaluation/", {
        company: companyId,
        currency: revalCurrency,
        date: revalDate,
      });
      setPreview(res.preview);
      setPostedNote(
        res.posted
          ? `تم ترحيل قيد إعادة التقييم ${res.journal_number ?? ""}`
          : "لا يوجد فرق يستحق الترحيل بهذا السعر.",
      );
    } catch (err) {
      setRevalError(err instanceof Error ? err.message : "تعذّر ترحيل إعادة التقييم");
    } finally {
      setRevalBusy(false);
    }
  };

  const base = data.data?.list.base_currency;
  return (
    <div>
      <PageHeader
        title={isNew ? "سعر صرف جديد" : "العملات وأسعار الصرف"}
        subtitle={
          isNew
            ? "سجّل سعر صرف يدويًا بتاريخه — الأسعار تُقرأ حسب التاريخ"
            : base
              ? `عملة الشركة الأساسية: ${base.name_ar} (${base.code}) — الأسعار يدوية حسب التاريخ`
              : "أسعار الصرف اليدوية وإعادة تقييم الأرصدة الأجنبية"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/currency">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && (
      <Card title="بيانات سعر الصرف">
        {data.loading ? (
          <Loading />
        ) : data.error ? (
          <ErrorBox message={data.error} />
        ) : (
          <form onSubmit={submitRate}>
            <div className="form-grid">
              <label className="field">
                <span>العملة</span>
                <select
                  value={currencyId}
                  onChange={(e) => setCurrencyId(e.target.value)}
                  disabled={!canManage}
                >
                  <option value="">اختر عملة…</option>
                  {foreign.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.code} — {c.name_ar}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>ساري من تاريخ</span>
                <DateInput value={rateDate} onChange={setRateDate} disabled={!canManage} />
              </label>
              <label className="field">
                <span>سعر الصرف (وحدات العملة الأساسية لكل وحدة)</span>
                <input
                  type="number"
                  step="0.000001"
                  min="0"
                  value={rate}
                  onChange={(e) => setRate(e.target.value)}
                  placeholder="مثال: 48.50 للدولار"
                  disabled={!canManage}
                />
              </label>
              <div className="form-actions">
                <Button variant="primary" type="submit" disabled={!canManage || saving}>
                  {saving ? "جارٍ الحفظ…" : "حفظ السعر"}
                </Button>
              </div>
            </div>
            {formError && <ErrorBox message={formError} />}
          </form>
        )}
      </Card>
      )}
{!isNew && (
        <>
      <Card title="أسعار الصرف المسجلة">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/currency/new">+ سعر صرف</CreateLink>
        </div>
        {data.loading ? (
          <Loading />
        ) : !data.data || data.data.rates.length === 0 ? (
          <EmptyState title="لا توجد أسعار صرف بعد — أدخل سعر كل عملة أجنبية تتعامل بها." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>العملة</th>
                  <th>ساري من</th>
                  <th>السعر</th>
                  {canManage && <th>إجراءات</th>}
                </tr>
              </thead>
              <tbody>
                {data.data.rates.map((r) => (
                  <tr key={r.id}>
                    <td>
                      {r.currency_code} — {r.currency_name}
                    </td>
                    <td className="nowrap">{fmtDateDMY(r.rate_date)}</td>
                    <td className="num">{r.rate}</td>
                    {canManage && (
                      <td>
                        <Button
                          plain
                          className="btn btn-ghost"
                          type="button"
                          onClick={() => removeRate(r.id)}
                        >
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
      </Card>
        </>
      )}
      <Card title="إعادة تقييم أرصدة عملة أجنبية">
        <div className="form-grid">
          <label className="field">
            <span>العملة</span>
            <select
              value={revalCurrency}
              onChange={(e) => setRevalCurrency(e.target.value)}
            >
              <option value="">اختر عملة…</option>
              {foreign.map((c) => (
                <option key={c.code} value={c.code}>
                  {c.code} — {c.name_ar}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>بتاريخ</span>
            <DateInput value={revalDate} onChange={setRevalDate} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={loadPreview} disabled={!revalCurrency || revalBusy}>
              معاينة
            </Button>
            <Button variant="primary" type="button" onClick={postRevaluation} disabled={!revalCurrency || !canManage || revalBusy}>
              ترحيل إعادة التقييم
            </Button>
          </div>
        </div>
        {revalError && <ErrorBox message={revalError} />}
        {postedNote && <div className="success-box">{postedNote}</div>}
        {preview && (
          <>
            <p className="muted">
              السعر الفعّال في {fmtDateDMY(preview.as_of_date)}: {preview.rate} — الحسابات
              المعاد تقييمها على مستوى الحساب: نقدية (1000) وبنك (1010) فقط؛
              ذمم العملاء والموردين تُعاد تقييمها لكل فاتورة في القسم التالي.
            </p>
            {preview.details.length === 0 ? (
              <p className="muted">لا يوجد فرق صرف بهذا السعر.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الحساب</th>
                      <th>الرصيد الأجنبي</th>
                      <th>الرصيد الأساسي الحالي</th>
                      <th>القيمة المستهدفة</th>
                      <th>الفرق</th>
                    </tr>
                  </thead>
                  <tbody>
                    {preview.details.map((d) => (
                      <tr key={d.account_code}>
                        <td>
                          {d.account_code} — {d.account_name}
                        </td>
                        <td className="num">
                          {d.balance_fc} {preview.currency}
                        </td>
                        <td className="num">{fmtMoney(d.balance_base)}</td>
                        <td className="num">{fmtMoney(d.target_base)}</td>
                        <td className="num">{fmtMoney(d.difference)}</td>
                      </tr>
                    ))}
                    <tr>
                      <td>
                        <strong>الإجمالي</strong>
                      </td>
                      <td colSpan={3}>—</td>
                      <td className="num">
                        <strong>{fmtMoney(preview.total_difference)}</strong>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </Card>
      <InvoiceFxRevaluationPanel
        currencies={foreign.map((c) => ({ code: c.code, name_ar: c.name_ar }))}
        canManage={canManage}
      />
    </div>
  );
}
