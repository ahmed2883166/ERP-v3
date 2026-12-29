import { useEffect, useMemo, useState, type FormEvent } from "react";
import { apiGet, apiPost, fmtMoney, type TreasuryAccount } from "../../api";
import { usePermissions } from "../../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { DateInput } from "../../components/DateInput";
import { SearchSelect } from "../../components/SearchSelect";
import { fmtDateDMY, todayISO } from "../../dates";

/** إقفال يوم خزينة واحدة كما يعيده الخادم — المبالغ نصوص (قرش دقيق). */
export type TreasuryDailyClosing = {
  id: number;
  treasury_account: number;
  treasury_account_name: string;
  treasury_account_kind: string;
  branch_name: string | null;
  closing_date: string;
  status: "POSTED" | "REVERSED";
  status_display: string;
  opening_balance: string;
  receipts_total: string;
  payments_total: string;
  transfers_in_total: string;
  transfers_out_total: string;
  fx_adjustments_total: string;
  other_adjustments: string;
  expected_balance: string;
  counted_balance: string;
  difference: string;
  difference_reason: string;
  notes: string;
  journal_entry_number: string | null;
  reversal_entry_number: string | null;
  reversal_reason: string;
  created_by_name: string | null;
  created_at: string;
};

type DayPreview = {
  treasury_account: number;
  treasury_account_name: string;
  closing_date: string;
  opening_balance: string;
  receipts_total: string;
  payments_total: string;
  transfers_in_total: string;
  transfers_out_total: string;
  fx_adjustments_total: string;
  other_adjustments: string;
  expected_balance: string;
  is_closed: boolean;
  closing_id: number | null;
  counted_balance: string | null;
  difference: string | null;
  last_closed_date: string | null;
  is_locked: boolean;
};

const ZERO = "0.00";

function money(value: string | null | undefined) {
  return fmtMoney(value ?? ZERO);
}

export default function TreasuryDailyClosingPage() {
  const { hasPerm } = usePermissions();
  const canClose = hasPerm("treasury:post");
  const canReverse = hasPerm("treasury:reverse");

  const [accountId, setAccountId] = useState<string>("");
  const [date, setDate] = useState<string>(todayISO());
  const [counted, setCounted] = useState<string>("");
  const [reason, setReason] = useState<string>("");
  const [notes, setNotes] = useState<string>("");
  const [preview, setPreview] = useState<DayPreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const accounts = useLoad(() => apiGet<TreasuryAccount[]>("/treasury/accounts/"), []);

  useEffect(() => {
    if (!accountId && accounts.data && accounts.data.length > 0) {
      setAccountId(String(accounts.data[0].id));
    }
  }, [accounts.data, accountId]);

  // معاينة اليوم من الخادم: المتوقع لا يُحسب في الشاشة أبدًا.
  useEffect(() => {
    let live = true;
    if (!accountId || !date) {
      setPreview(null);
      return;
    }
    setPreviewError(null);
    apiGet<DayPreview>(
      `/treasury/daily-closings/preview/?treasury_account=${accountId}&date=${date}`,
    )
      .then((data) => {
        if (live) setPreview(data);
      })
      .catch((err: unknown) => {
        if (live) {
          setPreview(null);
          setPreviewError(err instanceof Error ? err.message : "تعذّر تحميل معاينة اليوم.");
        }
      });
    return () => {
      live = false;
    };
  }, [accountId, date]);

  const closings = useLoad(
    () =>
      apiGet<TreasuryDailyClosing[]>(
        `/treasury/daily-closings/${accountId ? `?treasury_account=${accountId}` : ""}`,
      ),
    [accountId, reloadKey],
  );

  const difference = useMemo(() => {
    if (!preview || counted.trim() === "") return null;
    const expected = Number(preview.expected_balance);
    const actual = Number(counted);
    if (Number.isNaN(actual)) return null;
    return (actual - expected).toFixed(2);
  }, [preview, counted]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    if (!accountId) {
      setError("اختر حساب الخزينة أولًا.");
      return;
    }
    if (counted.trim() === "") {
      setError("أدخل المبلغ المعدود فعليًا.");
      return;
    }
    setBusy(true);
    try {
      const created = await apiPost<TreasuryDailyClosing>("/treasury/daily-closings/", {
        treasury_account: Number(accountId),
        closing_date: date,
        counted_balance: counted,
        difference_reason: reason,
        notes,
      });
      setNotice(
        created.difference === ZERO
          ? `تم إقفال ${fmtDateDMY(created.closing_date)} بلا فرق — اليوم مقفول.`
          : `تم إقفال ${fmtDateDMY(created.closing_date)} بفرق ${money(created.difference)} ورُحّل على فروقات جرد النقدية.`,
      );
      setCounted("");
      setReason("");
      setNotes("");
      setReloadKey((n) => n + 1);
      const refreshed = await apiGet<DayPreview>(
        `/treasury/daily-closings/preview/?treasury_account=${accountId}&date=${date}`,
      );
      setPreview(refreshed);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "تعذّر إقفال اليوم.");
    } finally {
      setBusy(false);
    }
  }

  async function reverse(row: TreasuryDailyClosing) {
    const why = window.prompt(
      `عكس إقفال ${fmtDateDMY(row.closing_date)}؟\nالفرق ${money(row.difference)} سيُعكس واليوم يرجع مفتوحًا للتعديل.\nاكتب سبب العكس:`,
      "",
    );
    if (why === null) return;
    setError(null);
    setNotice(null);
    try {
      await apiPost<TreasuryDailyClosing>(`/treasury/daily-closings/${row.id}/reverse/`, { reason: why });
      setNotice(`اتعكس إقفال ${fmtDateDMY(row.closing_date)} — اليوم مفتوح من جديد.`);
      setReloadKey((n) => n + 1);
      const refreshed = await apiGet<DayPreview>(
        `/treasury/daily-closings/preview/?treasury_account=${row.treasury_account}&date=${row.closing_date}`,
      );
      setPreview(refreshed);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "تعذّر عكس الإقفال.");
    }
  }

  return (
    <>
      <PageHeader
        title="الإقفال اليومي للخزينة"
        subtitle="عدّ فعلي مقابل الدفاتر لكل صندوق أو بنك: المتوقع من الأستاذ، والفرق يُرحَّل على فروقات جرد النقدية بسبب مكتوب، واليوم المقفول لا يُعدَّل إلا بعكس الإقفال."
      />

      {accounts.loading && <Loading label="جارٍ تحميل حسابات الخزينة…" />}
      {accounts.error && <ErrorBox message={accounts.error} />}

      <Card title="إقفال يوم">
        <form onSubmit={submit} className="form-grid">
          <label>
            حساب الخزينة
            <SearchSelect
              bare
              required
              ariaLabel="حساب الخزينة"
              value={accountId}
              onChange={setAccountId}
              emptyLabel="— اختر —"
              placeholder="اسم الخزينة"
              options={(accounts.data ?? []).map((account) => ({
                value: String(account.id),
                label: account.name,
              }))}
            />
          </label>
          <label>
            تاريخ الإقفال
            <DateInput value={date} onChange={setDate} />
          </label>

          {previewError && <ErrorBox message={previewError} />}

          {preview && (
            <div className="table-wrap">
              <table className="table">
                <tbody>
                  <tr>
                    <th>الرصيد الافتتاحي</th>
                    <td className="num">{money(preview.opening_balance)}</td>
                  </tr>
                  <tr>
                    <th>قبض اليوم</th>
                    <td className="num">{money(preview.receipts_total)}</td>
                  </tr>
                  <tr>
                    <th>صرف اليوم</th>
                    <td className="num">{money(preview.payments_total)}</td>
                  </tr>
                  <tr>
                    <th>تحويلات واردة</th>
                    <td className="num">{money(preview.transfers_in_total)}</td>
                  </tr>
                  <tr>
                    <th>تحويلات صادرة</th>
                    <td className="num">{money(preview.transfers_out_total)}</td>
                  </tr>
                  <tr>
                    <th>فروق إعادة تقييم العملة</th>
                    <td className="num">{money(preview.fx_adjustments_total)}</td>
                  </tr>
                  <tr>
                    <th>تسويات أخرى على الحساب</th>
                    <td className="num">{money(preview.other_adjustments)}</td>
                  </tr>
                  <tr>
                    <th>المتوقع حسب الدفاتر</th>
                    <td className="num">
                      <strong>{money(preview.expected_balance)}</strong>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          )}

          {preview?.is_closed ? (
            <p className="muted">
              هذا اليوم مقفول بالفعل (الفرق {money(preview.difference)}) — اعكس الإقفال من الجدول
              أدناه لو محتاج تعدّل.
            </p>
          ) : preview?.is_locked ? (
            <p className="muted">
              فيه إقفال أحدث ({fmtDateDMY(preview.last_closed_date ?? "")}) لهذه الخزينة — الإقفال
              بالترتيب من الأقدم للأحدث، فاختَر يومًا بعد آخر إقفال.
            </p>
          ) : null}

          <label>
            المبلغ المعدود فعليًا
            <input
              type="number"
              step="0.01"
              min="0"
              value={counted}
              onChange={(event) => setCounted(event.target.value)}
              disabled={Boolean(preview?.is_closed) || !canClose}
            />
          </label>
          <label>
            سبب الفرق
            <input
              type="text"
              value={reason}
              maxLength={500}
              onChange={(event) => setReason(event.target.value)}
              placeholder="إجباري لو فيه فرق — مثال: نقص نقدي تحت المراجعة"
              disabled={Boolean(preview?.is_closed) || !canClose}
            />
          </label>
          <label>
            ملاحظات
            <input
              type="text"
              value={notes}
              maxLength={500}
              onChange={(event) => setNotes(event.target.value)}
              disabled={Boolean(preview?.is_closed) || !canClose}
            />
          </label>

          {difference !== null && (
            <p className={difference === ZERO ? "muted" : "warn"}>
              الفرق: {money(difference)}{" "}
              {difference !== ZERO &&
                "— يُرحَّل على 5790 فروقات جرد النقدية (عجز مدين/زيادة دائن)، مش على الصندوق."}
            </p>
          )}

          {error && <ErrorBox message={error} />}
          {notice && <p className="ok">{notice}</p>}

          {canClose ? (
            <button
              className="btn btn-primary"
              type="submit"
              disabled={busy || Boolean(preview?.is_closed) || Boolean(preview?.is_locked)}
            >
              {busy ? "جارٍ الإقفال…" : "إقفال اليوم"}
            </button>
          ) : (
            <p className="muted">الإقفال يحتاج صلاحية ترحيل الخزينة (treasury:post).</p>
          )}
        </form>
      </Card>

      <Card title="الإقفالات">
        {closings.loading && <Loading />}
        {closings.error && <ErrorBox message={closings.error} />}
        {closings.data && closings.data.length === 0 && <p className="muted">لا توجد إقفالات بعد.</p>}
        <DataTable
          tableClassName="table--mobile-cards"
          rowKey={(row) => row.id}
          emptyMessage="لا توجد إقفالات بعد."
          columns={[
            { key: "date", header: "التاريخ", width: "6.5rem", render: (row) => fmtDateDMY(row.closing_date) },
            {
              key: "account",
              header: "الخزينة",
              text: true,
              emphasis: "name",
              render: (row) => row.treasury_account_name,
              secondary: (row) => row.branch_name ?? null,
            },
            {
              key: "counted",
              header: "المعدود",
              align: "end",
              width: "8rem",
              render: (row) => money(row.counted_balance),
            },
            {
              key: "difference",
              header: "الفرق",
              align: "end",
              width: "7rem",
              render: (row) => money(row.difference),
            },
            { key: "status", header: "الحالة", width: "7rem", render: (row) => row.status_display },
            // عمود الإجراءات بيظهر بس لصاحب صلاحية العكس: عمود فاضي في كل
            // صف أسوأ من غيابه (٢٣/١٢).
            ...(canReverse
              ? [
                  {
                    key: "actions",
                    header: "إجراءات",
                    width: "5rem",
                    render: (row: TreasuryDailyClosing) =>
                      row.status === "POSTED" ? (
                        <button
                          type="button"
                          className="btn btn-outline-secondary"
                          onClick={() => reverse(row)}
                        >
                          عكس
                        </button>
                      ) : null,
                  },
                ]
              : []),
          ]}
          rows={closings.data ?? []}
          renderDetailRow={(row) => (
            <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
              <span>
                الافتتاحي: <strong>{money(row.opening_balance)}</strong>
              </span>
              <span>
                المتوقع: <strong>{money(row.expected_balance)}</strong>
              </span>
              <span>
                السبب: <strong>{row.difference_reason || "—"}</strong>
              </span>
              <span>
                القيد: <strong>{row.journal_entry_number || "—"}</strong>
              </span>
            </div>
          )}
        />
      </Card>
    </>
  );
}
