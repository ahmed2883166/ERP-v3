// ضريبة الزكاة السعودية: وعاء من مكوّنات الميزانية قابلة للتعديل،
// اعتماد بقيد استحقاق ثم سداد من الخزينة. للشركات السعودية فقط.
//
// ١٨ ديسمبر ٢٠٢٦ — مطابقة اللائحة 1445هـ:
// • النسبة تُحسب من أيام الفترة (المادة 15/2) وتُثبَّت لحظة الإنشاء.
// • الحد الأدنى للوعاء (المادة 27) يُطبَّق على الخادم ويُعرض هنا.
// • سطور تعديل نتيجة النشاط (المادة 23/3) بسبب مكتوب لكل مبلغ.
// • خريطة الحسابات الزكوية بدل الأكواد المثبتة.
// • ما لا تحسمه اللائحة نصًّا (زيادة الالتزامات المتداولة — 29/2/ب) يظهر
//   تحذيرًا بالمبلغ، والمخرج «تقدير» لا «وعاء» نهائي.
import { Fragment, useState, type FormEvent } from "react";
import { useBusyGuard } from "../../hooks/useBusyGuard";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, apiPostNoBody, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, CreateLink } from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY } from "../../dates";
import { Button } from "../../components/Button";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { TableEmpty } from "../../components/TableEmpty";
import { SearchSelect } from "../../components/SearchSelect";

interface ZakatAdjustmentLine {
  id: number;
  reason: string;
  amount: string;
}

interface ZakatPayment {
  treasury_transaction: number;
  amount: string;
  payment_date: string;
  treasury_name: string;
  entry_number: string;
  is_cancelled: boolean;
}

interface ZakatReturn {
  id: number;
  journal_entry?: number | null;
  journal_number?: string | null;
  payment_entry?: number | null;
  payment_journal_number?: string | null;
  period_start: string;
  period_end: string;
  equity: string;
  long_term_liabilities: string;
  provisions: string;
  fixed_assets: string;
  long_term_investments: string;
  adjustments: string;
  total_assets: string;
  book_profit: string;
  adjusted_profit: string;
  raw_base: string;
  minimum_applied: boolean;
  current_liability_excess: string;
  base: string;
  rate: string;
  rate_days: number;
  amount: string;
  status: string;
  status_display: string;
  adjustment_lines?: ZakatAdjustmentLine[];
  paid_total: string;
  remaining_amount: string;
  payments: ZakatPayment[];
}

interface TreasuryAccount { id: number; name: string }

interface MappingAccount { id: number; code: string; name: string; kind: string; role: string }
interface MappingPayload {
  confirmed: boolean;
  roles: { value: string; label: string }[];
  missing_roles: string[];
  accounts: MappingAccount[];
}

const COMPONENTS: [string, string][] = [
  ["equity", "حقوق الملكية"],
  ["long_term_liabilities", "التزامات طويلة الأجل"],
  ["provisions", "المخصصات"],
  ["fixed_assets", "الأصول الثابتة (تُخصم)"],
  ["long_term_investments", "استثمارات طويلة الأجل (تُخصم)"],
  ["adjustments", "تسويات أخرى (+/-)"],
  ["total_assets", "إجمالي الأصول"],
  ["book_profit", "صافي الربح الدفتري"],
];

/** النسبة المعروضة من أيام الفترة (المادة 15/2) — العرض فقط، والحساب على الخادم. */
export function rateForPeriod(start: string, end: string): string {
  if (!start || !end) return "";
  const days = Math.round((new Date(end).getTime() - new Date(start).getTime()) / 86400000) + 1;
  if (!Number.isFinite(days) || days <= 0) return "";
  return ((2.5 * days) / 354).toFixed(6);
}

function hasUncomputedPart(row: ZakatReturn): boolean {
  return Number(row.current_liability_excess ?? 0) > 0;
}

export function ZakatPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canManage = hasPerm("tax:manage");
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/integrations/zakat/new"));
  const navigate = useNavigate();
  const companyId = companyIdOf(user);
  const [values, setValues] = useState<Record<string, string>>({ period_start: "", period_end: "" });
  const [treasury, setTreasury] = useState("");
  const [error, setError] = useState<string | null>(null);
  // بند ٦٦: ضغطتان كانتا تُنشئان إقرارين.
  const { busy, guard } = useBusyGuard();
  const [refreshKey, setRefreshKey] = useState(0);
  // قيد الإقرار المفتوح: الاستحقاق أو السداد (قاعدة ٢٧ ديسمبر).
  const [journalFor, setJournalFor] = useState<number | null>(null);
  // سطور التعديل: الإقرار المفتوح وسطوره الجديدة.
  const [editingLines, setEditingLines] = useState<number | null>(null);
  const [newLine, setNewLine] = useState<{ reason: string; amount: string }>({ reason: "", amount: "" });
  const [lines, setLines] = useState<ZakatAdjustmentLine[]>([]);
  const [showMapping, setShowMapping] = useState(false);

  const returns = useLoad<ZakatReturn[]>(async () => apiGet<ZakatReturn[]>(`/integrations/zakat-returns/?company=${companyId}`), [companyId, refreshKey]);
  const accounts = useLoad<TreasuryAccount[]>(async () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`), [companyId]);

  const act = async (fn: () => Promise<unknown>) => {
    // بند ٦٦: حارس انشغال — ضغطتان كانتا تُنشئان إقرارين.
    await guard(async () => {
      setError(null);
      try {
        await fn();
        setRefreshKey((k) => k + 1);
      } catch (err) {
        setError(err instanceof Error ? err.message : "تعذّر التنفيذ");
      }
    });
  };

  // مكوّنات الإقرار أرقام Decimal في الخادم: القيمة الممسوحة ("") كانت
  // تُرسل كما هي فيرفضها، فنحوّلها رقمًا ونحذف الفارغ.
  const componentsPayload = (): Record<string, unknown> => {
    const body: Record<string, unknown> = {
      period_start: values.period_start,
      period_end: values.period_end,
    };
    for (const [key] of COMPONENTS) {
      const raw = (values[key] ?? "").trim();
      if (raw === "") continue;
      body[key] = Number(raw);
    }
    return body;
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void act(async () => {
      await apiPost("/integrations/zakat-returns/", componentsPayload());
      setValues({ period_start: "", period_end: "" });
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/integrations/zakat");
    });
  };

  const fromBooks = () =>
    void act(async () => {
      const data = await apiGet<Record<string, string>>(
        `/integrations/zakat-returns/from-books/?company=${companyId}&as_of=${values.period_end}&period_start=${values.period_start}`,
      );
      setValues({ ...values, ...data });
    });

  const openLines = (row: ZakatReturn) => {
    setEditingLines(row.id);
    setLines(row.adjustment_lines ?? []);
    setNewLine({ reason: "", amount: "" });
  };

  const saveLines = (row: ZakatReturn) =>
    void act(async () => {
      const body = { lines: lines.map((l) => ({ reason: l.reason, amount: l.amount })) };
      await apiPost(`/integrations/zakat-returns/${row.id}/adjustments/`, body);
      setEditingLines(null);
      setLines([]);
    });

  if (returns.loading) return <Loading />;
  return (
    <>
      <PageHeader
        title={isNew ? "إقرار زكاة جديد" : "ضريبة الزكاة"}
        subtitle={
          isNew
            ? "حدّد الفترة والمكوّنات — النسبة تُحسب من أيام الفترة وتُثبَّت عند الإنشاء"
            : "للشركات السعودية — الوعاء تقديري: يُبنى من مكوّنات الميزانية وقواعد اللائحة المتاحة"
        }
      />
      {isNew && (
        <Link className="btn btn-outline-secondary" style={{ marginBottom: "0.75rem" }} to="/integrations/zakat">← رجوع للقائمة</Link>
      )}
      <ErrorBox message={error ?? returns.error} />
      {isNew && canManage && (
        <Card title="بيانات الإقرار">
          <form onSubmit={submit}>
            <div className="row g-3">
              <div className="col-md-3">
                <label className="form-label">بداية الفترة</label>
                <DateInput value={values.period_start} onChange={(v) => setValues({ ...values, period_start: v })} required />
              </div>
              <div className="col-md-3">
                <label className="form-label">نهاية الفترة</label>
                <DateInput value={values.period_end} onChange={(v) => setValues({ ...values, period_end: v })} required />
              </div>
              <div className="col-md-3">
                <label className="form-label">النسبة (تُحسب من أيام الفترة)</label>
                <input className="form-control" readOnly value={rateForPeriod(values.period_start, values.period_end)} />
                <div className="muted" style={{ fontSize: "0.8rem" }}>
                  (2.5 ÷ 354) × أيام الفترة — المادة 15/2
                </div>
              </div>
              {COMPONENTS.map(([key, label]) => (
                <div className="col-md-3" key={key}>
                  <label className="form-label">{label}</label>
                  <input className="form-control" inputMode="decimal" value={values[key] ?? ""}
                    onChange={(e) => setValues({ ...values, [key]: e.target.value })} />
                </div>
              ))}
            </div>
            {Number(values.current_liability_excess ?? 0) > 0 && (
              <div className="alert alert-warning mt-3" role="status">
                فيه جزء مش محسوب: زيادة التزامات متداولة <b>{fmtMoney(values.current_liability_excess)}</b> (المادة
                29/2/ب) محتاجة تفسير الهيئة — المبلغ المعروض تقدير.
              </div>
            )}
            <button className="btn btn-primary mt-3" type="submit" disabled={busy}>
              {busy ? "جارٍ الإنشاء…" : "إنشاء الإقرار"}
            </button>
            <Button variant="outline-secondary" className="mt-3 ms-2" type="button" disabled={!values.period_end} onClick={fromBooks}>
              ملء المكوّنات من الدفاتر
            </Button>
          </form>
        </Card>
      )}
{!isNew && (
        <>
      <Card title="الإقرارات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/integrations/zakat/new">+ إقرار زكاة</CreateLink>
        </div>
        {(returns.data ?? []).length === 0 ? (
          <p className="muted">لا إقرارات زكاة بعد.</p>
        ) : (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>الفترة</th><th>الوعاء</th><th>النسبة</th><th>المستحق</th><th>الحالة</th>{canManage && <th>إجراءات</th>}</tr></thead>
            <tbody>
              {(returns.data ?? []).length === 0 && (
                <TableEmpty colSpan={6} text="لا توجد بيانات بعد." />
              )}
              {(returns.data ?? []).map((r) => (
                <Fragment key={r.id}>
                <tr>
                  <td className="nowrap">{fmtDateDMY(r.period_start)} ← {fmtDateDMY(r.period_end)}</td>
                  <td className="num">{fmtMoney(r.base)}</td>
                  <td className="num">{Number(r.rate).toFixed(6)}%</td>
                  <td className="num">{fmtMoney(r.amount)}</td>
                  <td>
                    <StatusBadge tone={r.status === "paid" ? "green" : r.status === "approved" ? "amber" : "grey"}>{r.status_display}</StatusBadge>
                    {r.journal_entry && (
                      <div>
                        <JournalInlineLink number={r.journal_number} onClick={() => setJournalFor(Number(r.journal_entry))} />
                      </div>
                    )}
                    {r.payment_entry && (
                      <div>
                        <JournalInlineLink
                          number={r.payment_journal_number}
                          onClick={() => setJournalFor(Number(r.payment_entry))}
                        />
                      </div>
                    )}
                    {hasUncomputedPart(r) && (
                      <span className="badge bg-warning text-dark ms-1" title={`زيادة التزامات متداولة ${fmtMoney(r.current_liability_excess)} غير محسوبة — المادة 29/2/ب`}>
                        تقدير
                      </span>
                    )}
                  </td>
                  {canManage && (
                    <td className="row-actions">
                      {r.status === "draft" && (
                        <button type="button" className="btn btn-sm btn-outline-secondary me-1" onClick={() => openLines(r)}>
                          سطور التعديل
                        </button>
                      )}
                      {r.status === "draft" && (
                        <button type="button" className="btn btn-sm btn-outline-primary" onClick={() => {
                          if (!window.confirm(`اعتماد إقرار الزكاة عن الفترة ${fmtDateDMY(r.period_start)} ← ${fmtDateDMY(r.period_end)} بمبلغ ${fmtMoney(r.amount)}؟`)) return;
                          void act(() => apiPostNoBody(`/integrations/zakat-returns/${r.id}/approve/`));
                        }}>اعتماد</button>
                      )}
                      {r.status === "approved" && Number(r.amount) > 0 && (
                        <>
                          <SearchSelect
                            bare
                            inputClassName="form-select form-select-sm d-inline-block w-auto"
                            ariaLabel="الخزينة"
                            value={treasury}
                            onChange={setTreasury}
                            emptyLabel="اختر الخزينة"
                            placeholder="اسم الخزينة"
                            options={(accounts.data ?? []).map((a) => ({
                              value: String(a.id),
                              label: a.name,
                            }))}
                          />
                          <Button variant="primary" size="sm" className="btn-outline-success ms-1" type="button" disabled={!treasury} onClick={() => {
                              const account = (accounts.data ?? []).find((a) => String(a.id) === treasury);
                              if (!window.confirm(
                                `سداد الزكاة عن الفترة ${fmtDateDMY(r.period_start)} ← ${fmtDateDMY(r.period_end)} بمبلغ ${fmtMoney(r.amount)} من ${account?.name ?? "الخزينة"}؟ سيُرحَّل قيد صرف من الخزينة، ولا يُردّ إلا بقيد عكسي.`,
                              )) return;
                              void act(() => apiPost(`/integrations/zakat-returns/${r.id}/pay/`, { treasury_account: Number(treasury) }));
                            }}>سداد</Button>
                        </>
                      )}
                      {r.status === "approved" && Number(r.amount) === 0 && (
                        <span className="muted">لا مستحق — لا سداد</span>
                      )}
                      {/* إلغاء دفعة سداد: عكس حركتها وقيدها وإعادة الحالة من الدفعات الحيّة. */}
                      {(r.payments ?? []).filter((p) => !p.is_cancelled).map((p) => (
                        <button key={p.treasury_transaction} type="button" className="btn btn-sm btn-outline-danger ms-1" onClick={() => {
                          const reason = (window.prompt(
                            `سبب إلغاء دفعة ${fmtMoney(p.amount)} بتاريخ ${fmtDateDMY(p.payment_date)}؟ سيُرحَّل قيد عكسي ويرجع المبلغ إلى المتبقي.`,
                            "",
                          ) ?? "").trim();
                          if (!reason) return;
                          void act(() => apiPost(`/integrations/zakat-returns/${r.id}/cancel-payment/`, { treasury_transaction: p.treasury_transaction, reason }));
                        }}>إلغاء دفعة {fmtMoney(p.amount)}</button>
                      ))}
                    </td>
                  )}
                </tr>
                {editingLines === r.id && (
                  <tr>
                    <td colSpan={canManage ? 6 : 5}>
                      <div className="border rounded p-2">
                        <div className="mb-2"><b>سطور تعديل نتيجة النشاط (المادة 23/3)</b> — المعدّل = الدفتري + مجموع السطور.</div>
                        {lines.length === 0 && <div className="muted mb-2">لا سطور بعد.</div>}
                        {lines.map((l, idx) => (
                          <div key={`${l.id}-${idx}`} className="d-flex gap-2 align-items-center mb-1">
                            <span className="flex-grow-1">{l.reason}</span>
                            <span className="num">{fmtMoney(l.amount)}</span>
                            <button type="button" className="btn btn-sm btn-outline-danger"
                              onClick={() => setLines(lines.filter((_x, i) => i !== idx))}>حذف</button>
                          </div>
                        ))}
                        <div className="d-flex gap-2 align-items-center mt-2">
                          <input className="form-control" placeholder="السبب (مطلوب)" value={newLine.reason}
                            onChange={(e) => setNewLine({ ...newLine, reason: e.target.value })} />
                          <input className="form-control" inputMode="decimal" placeholder="المبلغ (+/-)" value={newLine.amount}
                            onChange={(e) => setNewLine({ ...newLine, amount: e.target.value })} />
                          <Button variant="outline-secondary" type="button" onClick={() => {
                            if (!newLine.reason.trim() || !newLine.amount.trim()) return;
                            setLines([...lines, { id: 0, reason: newLine.reason.trim(), amount: newLine.amount.trim() }]);
                            setNewLine({ reason: "", amount: "" });
                          }}>إضافة</Button>
                        </div>
                        <div className="mt-2">
                          <Button variant="primary" type="button" disabled={busy} onClick={() => saveLines(r)}>حفظ السطور</Button>
                          <Button variant="outline-secondary" className="ms-2" type="button" onClick={() => setEditingLines(null)}>إلغاء</Button>
                        </div>
                      </div>
                    </td>
                  </tr>
                )}
                </Fragment>
              ))}
            </tbody>
          </table></div>
        )}
        {journalFor && (
          <JournalEntryCard entryId={journalFor} title="قيد إقرار الزكاة" onClose={() => setJournalFor(null)} />
        )}
      </Card>
      {canManage && (
        <Card title="خريطة الحسابات الزكوية">
          <p className="muted">
            الأدوار تُربط بالحساب نفسه لا بالكود — دليل كل شركة مختلف. الشركات على الدليل الافتراضي تُبذر تلقائيًا؛
            غيره لازم يُربط يدويًا وإلا رُفض الحساب من الدفاتر برسالة تسمّي الناقص.
          </p>
          <Button variant="outline-secondary" type="button" onClick={() => setShowMapping((v) => !v)}>
            {showMapping ? "إخفاء الخريطة" : "عرض الخريطة"}
          </Button>
          {showMapping && companyId !== null && <ZakatMappingPanel companyId={companyId} />}
        </Card>
      )}
        </>
      )}
    </>
  );
}

function ZakatMappingPanel({ companyId }: { companyId: number }) {
  const { busy, guard } = useBusyGuard();
  const [error, setError] = useState<string | null>(null);
  const [payload, setPayload] = useState<MappingPayload | null>(null);
  const [roles, setRoles] = useState<Record<number, string>>({});

  const load = async () => {
    setError(null);
    try {
      const data = await apiGet<MappingPayload>(`/integrations/zakat-returns/mapping/?company=${companyId}`);
      setPayload(data);
      setRoles(Object.fromEntries((data.accounts ?? []).map((a) => [a.id, a.role ?? ""])));
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحميل الخريطة");
    }
  };

  const save = (confirm: boolean) =>
    void guard(async () => {
      setError(null);
      try {
        const body: Record<string, unknown> = { roles };
        if (confirm) body.confirm = true;
        const data = await apiPost<MappingPayload>(`/integrations/zakat-returns/mapping/?company=${companyId}`, body);
        setPayload(data);
      } catch (err) {
        setError(err instanceof Error ? err.message : "تعذّر الحفظ");
      }
    });

  if (payload === null) {
    return (
      <>
        <ErrorBox message={error} />
        <Button variant="outline-primary" type="button" className="mt-2" onClick={() => void load()}>تحميل الخريطة</Button>
      </>
    );
  }
  return (
    <>
      <ErrorBox message={error} />
      <div className="mt-2 mb-2">
        {payload.confirmed ? (
          <span className="badge bg-success">الخريطة مؤكَّدة</span>
        ) : (
          <span className="badge bg-warning text-dark">
            غير مؤكَّدة{payload.missing_roles.length ? ` — ناقص: ${payload.missing_roles.join("، ")}` : ""}
          </span>
        )}
      </div>
      <div className="table-wrap"><table className="table">
        <thead><tr><th>الكود</th><th>الحساب</th><th>النوع</th><th>الدور الزكوي</th></tr></thead>
        <tbody>
          {payload.accounts.map((a) => (
            <tr key={a.id}>
              <td className="nowrap">{a.code}</td>
              <td>{a.name}</td>
              <td>{a.kind === "asset" ? "أصول" : "خصوم"}</td>
              <td>
                <select className="form-select form-select-sm" value={roles[a.id] ?? ""}
                  onChange={(e) => setRoles({ ...roles, [a.id]: e.target.value })}>
                  <option value="">— بلا دور —</option>
                  {payload.roles.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
                </select>
              </td>
            </tr>
          ))}
        </tbody>
      </table></div>
      <Button variant="primary" type="button" disabled={busy} onClick={() => save(false)}>حفظ الخريطة</Button>
      <Button variant="outline-primary" className="ms-2" type="button" disabled={busy} onClick={() => save(true)}>
        حفظ وتأكيد الخريطة
      </Button>
    </>
  );
}
