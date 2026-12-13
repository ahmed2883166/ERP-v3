import { useState } from "react";
import {
  assetsApi,
  companyIdOf,
  fmtMoney,
  type AssetDisposal,
  type AssetReplacement,
  type AssetSchedule,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportExport } from "../../components/ReportExport";
import { fmtDateDMY } from "../../dates";

/** شهر من الخادم بصيغة YYYY-MM يُعرض MM/YYYY — نفس صيغة التواريخ في البرنامج. */
const fmtMonthMY = (value: string) => {
  const match = /^(\d{4})-(\d{2})$/.exec(String(value ?? ""));
  return match ? `${match[2]}/${match[1]}` : String(value ?? "—");
};

const SOURCE_LABELS: Record<string, string> = {
  CASH: "نقدي",
  SUPPLIER_INVOICE: "فاتورة مورّد",
  WARRANTY: "ضمان",
};

export default function ReportsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // نقطة عكس الاستبدال في الخادم تتطلب صلاحية assets:edit.
  const canReverseReplacement = hasPerm("assets:edit");
  const companyId = companyIdOf(user);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [reversingId, setReversingId] = useState<number | null>(null);
  const [replacementError, setReplacementError] = useState<string | null>(
    null,
  );
  const [actionError, setActionError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const register = useLoad(
    () => assetsApi.registerReport(companyId ?? 0),
    [companyId],
  );
  const disposals = useLoad(
    () => assetsApi.disposals.list(companyId ?? 0),
    [companyId],
  );
  const replacements = useLoad(
    () => assetsApi.replacements.list(companyId ?? 0),
    [companyId],
  );
  const schedule = useLoad<AssetSchedule | null>(
    () =>
      selectedId != null
        ? assetsApi.assets.schedule(selectedId)
        : Promise.resolve(null),
    [selectedId],
  );

  const reverseDisposal = async (disposal: AssetDisposal) => {
    const target = disposal.component_code
      ? `المكوّن ${disposal.component_code} من الأصل ${disposal.asset_code ?? disposal.asset}`
      : `الأصل ${disposal.asset_code ?? disposal.asset}`;
    if (
      !window.confirm(
        `عكس استبعاد ${target}؟ سيُرحَّل قيد عكسي وتعود حالة الأصل أو المكوّن كما كانت.`,
      )
    ) {
      return;
    }
    setReversingId(disposal.id);
    setActionError(null);
    setSuccess(null);
    try {
      const reversed = await assetsApi.disposals.reverse(disposal.id);
      disposals.setData(
        (disposals.data ?? []).map((d) => (d.id === reversed.id ? reversed : d)),
      );
      register.setData(await assetsApi.registerReport(companyId ?? 0));
      setSuccess("تم عكس الاستبعاد وترحيل القيد العكسي.");
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر عكس الاستبعاد");
    } finally {
      setReversingId(null);
    }
  };

  const reverseReplacement = async (r: AssetReplacement) => {
    if (
      !window.confirm(
        `عكس استبدال المكوّن ${r.old_component_code ?? ""} ← ${r.new_component_code ?? ""} في الأصل ${r.asset_code ?? ""}؟ سيُعكس قيدا الشراء والتقاعد ويعود المكوّن القديم نشطًا.`,
      )
    )
      return;
    setReplacementError(null);
    setReversingId(r.id);
    try {
      await assetsApi.replacements.reverse(r.id);
      replacements.setData(
        await assetsApi.replacements.list(companyId ?? 0),
      );
      register.setData(await assetsApi.registerReport(companyId ?? 0));
    } catch (err) {
      setReplacementError(
        err instanceof Error ? err.message : "تعذّر عكس الاستبدال",
      );
    } finally {
      setReversingId(null);
    }
  };

  return (
    <div>
      <PageHeader
        title="تقارير الأصول الثابتة"
        subtitle="سجل الأصول بقيمه الدفترية، جدول الإهلاك، وسجل الاستبعادات والاستبدالات"
      />
      <div className="form-actions">
        <ReportExport
          path="/assets/reports/register/"
          query={`company=${companyId ?? 0}`}
          disabled={!register.data}
        />
      </div>
      <ErrorBox message={actionError} />
      {success && <div className="alert-success">{success}</div>}
      <Card title="سجل الأصول">
        {register.loading ? (
          <Loading />
        ) : register.error ? (
          <ErrorBox message={register.error} />
        ) : (
          <>
            <p>
              إجمالي التكلفة {fmtMoney(register.data?.totals.cost)} — مجمع
              الإهلاك {fmtMoney(register.data?.totals.accumulated)} — صافي
              القيمة الدفترية {fmtMoney(register.data?.totals.net_book_value)}
            </p>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الكود</th>
                    <th>الاسم</th>
                    <th>الفئة</th>
                    <th>التكلفة</th>
                    <th>المجمع</th>
                    <th>القيمة الدفترية</th>
                    <th>الحالة</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {(register.data?.rows ?? []).map((r) => (
                    <tr key={r.id}>
                      <td>{r.code}</td>
                      <td>{r.name}</td>
                      <td>{r.category}</td>
                      <td>{fmtMoney(r.original_cost)}</td>
                      <td>{fmtMoney(r.accumulated)}</td>
                      <td>{fmtMoney(r.net_book_value)}</td>
                      <td>{r.status === "ACTIVE" ? "نشط" : "مستبعد"}</td>
                      <td>
                        <button
                          className="btn btn-sm btn-outline-primary"
                          onClick={() => setSelectedId(r.id)}
                        >
                          جدول الإهلاك
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Card>

      {selectedId != null && (
        <Card title="جدول إهلاك الأصل">
          {schedule.loading ? (
            <Loading />
          ) : schedule.error ? (
            <ErrorBox message={schedule.error} />
          ) : schedule.data ? (
            <>
              <p className="muted">
                {schedule.data.asset} — {schedule.data.asset_name} — إجمالي
                شهري {fmtMoney(schedule.data.totals.monthly)}
              </p>
              {schedule.data.units.map((u) => (
                <div key={u.component ?? "base"}>
                  <h3>
                    {u.component_name} — شهري {fmtMoney(u.monthly_amount)}
                  </h3>
                  <div className="table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th>الشهر</th>
                          <th>القسط المتوقع</th>
                        </tr>
                      </thead>
                      <tbody>
                        {u.projection.slice(0, 24).map((p) => (
                          <tr key={p.period}>
                            <td>{fmtMonthMY(p.period)}</td>
                            <td>{fmtMoney(p.amount)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {u.projection.length > 24 && (
                    <p className="muted">
                      …و {u.projection.length - 24} شهرًا آخر حتى نفاد القيمة
                      القابلة للإهلاك.
                    </p>
                  )}
                </div>
              ))}
            </>
          ) : null}
        </Card>
      )}

      {(disposals.data ?? []).length === 0 && !disposals.loading && !disposals.error ? (
        <p className="muted">سجل الاستبعادات: لا توجد استبعادات بعد.</p>
      ) : (
      <Card title="سجل الاستبعادات">
        {disposals.loading ? (
          <Loading />
        ) : disposals.error ? (
          <ErrorBox message={disposals.error} />
        ) : (disposals.data ?? []).length === 0 ? (
          <p className="muted">لا توجد استبعادات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الأصل</th>
                  <th>المكوّن</th>
                  <th>التاريخ</th>
                  <th>المتحصلات</th>
                  <th>القيمة الدفترية</th>
                  <th>الربح</th>
                  <th>الخسارة</th>
                  <th>القيد</th>
                  <th>الحالة</th>
                  <th>إجراء</th>
                </tr>
              </thead>
              <tbody>
                {(disposals.data ?? []).map((d) => (
                  <tr key={d.id}>
                    <td>{d.asset_code} — {d.asset_name}</td>
                    <td>{d.component_code ?? "الأصل كله"}</td>
                    <td className="nowrap">{fmtDateDMY(d.disposal_date)}</td>
                    <td>{fmtMoney(d.proceeds)}</td>
                    <td>{fmtMoney(d.net_book_value)}</td>
                    <td>{fmtMoney(d.gain)}</td>
                    <td>{fmtMoney(d.loss)}</td>
                    <td>{d.journal_number ?? "—"}</td>
                    <td>{d.reversal_journal || d.reversed_at ? "معكوس" : "ساري"}</td>
                    <td>
                      {d.reversal_journal || d.reversed_at ? (
                        "—"
                      ) : (
                        <button
                          type="button"
                          className="btn btn-sm btn-outline-danger"
                          disabled={reversingId !== null}
                          onClick={() => void reverseDisposal(d)}
                        >
                          {reversingId === d.id ? "جارٍ العكس…" : "عكس الاستبعاد"}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      )}

      {(replacements.data ?? []).length === 0 && !replacements.loading && !replacements.error ? (
        <p className="muted">سجل استبدالات المكونات: لا توجد استبدالات بعد.</p>
      ) : (
      <Card title="سجل استبدالات المكونات">
        {replacementError && <ErrorBox message={replacementError} />}
        {replacements.loading ? (
          <Loading />
        ) : replacements.error ? (
          <ErrorBox message={replacements.error} />
        ) : (replacements.data ?? []).length === 0 ? (
          <p className="muted">لا توجد استبدالات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الأصل</th>
                  <th>القديم ← الجديد</th>
                  <th>التاريخ</th>
                  <th>التكلفة الجديدة</th>
                  <th>المصدر</th>
                  <th>قيد الشراء</th>
                  <th>قيد التقاعد</th>
                  <th>الحالة</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {(replacements.data ?? []).map((r) => (
                  <tr key={r.id}>
                    <td>{r.asset_code}</td>
                    <td>
                      {r.old_component_code} ← {r.new_component_code}
                    </td>
                    <td className="nowrap">{fmtDateDMY(r.replacement_date)}</td>
                    <td>{fmtMoney(r.new_cost)}</td>
                    <td>
                      {SOURCE_LABELS[r.purchase_source] ?? r.purchase_source}
                      {r.is_warranty ? " (ضمان)" : ""}
                    </td>
                    <td>{r.purchase_journal_number ?? "—"}</td>
                    <td>{r.retirement_journal_number ?? "—"}</td>
                    <td>{r.status === "REVERSED" ? "معكوس" : "مرحّل"}</td>
                    <td>
                      {canReverseReplacement && r.status !== "REVERSED" && (
                        <button
                          className="btn btn-sm btn-outline-danger"
                          disabled={reversingId === r.id}
                          onClick={() => void reverseReplacement(r)}
                        >
                          {reversingId === r.id
                            ? "جارٍ العكس…"
                            : "عكس الاستبدال"}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      )}
    </div>
  );
}
