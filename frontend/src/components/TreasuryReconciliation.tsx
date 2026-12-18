import { fmtMoney, type TreasuryReconRow } from "../api";
import { Card, ErrorBox, Loading } from "./ui";
import { EmptyState } from "./EmptyState";

/** «٣ خزائن» بصيغة عربية صحيحة حسب العدد. */
function treasuryCountLabel(count: number): string {
  if (count === 2) return "خزينتان";
  if (count >= 3 && count <= 10) return `${count} خزائن`;
  return `${count} خزينة`;
}

/**
 * مطابقة الخزينة مع الدليل:
 * الرصيد التشغيلي لكل خزينة (ما تحرّكه حركات الخزينة) مقابل رصيد حساب
 * الدليل، جنبًا إلى جنب، والفرق بينهما.
 *
 * كل الأرقام تأتي محسوبة من الخادم
 * (`/treasury/accounts/reconciliation/` → treasury_reconciliation) —
 * لا حساب جديد في الواجهة ولا تصحيح صامت للفرق.
 *
 * الفرق المعروف سببه قيد يدوي مسجّل مباشرة على حساب الدليل: يحرّك الدليل
 * ولا يحرّك رصيد الخزينة التشغيلي. حين يوجد فرق يظهر تحذير عربي يشرح ذلك
 * ويطلب المراجعة؛ وحين يكون صفرًا لا يظهر أي تحذير.
 */
export function TreasuryReconciliation({
  rows,
  loading,
  error,
}: {
  rows: TreasuryReconRow[];
  loading: boolean;
  error: string | null;
}) {
  const hasDifference = rows.some((row) => Number(row.difference) !== 0);
  return (
    <Card title="مطابقة الخزينة مع الدليل">
      <p className="muted" style={{ marginTop: 0 }}>
        رصيد الخزينة التشغيلي مقابل رصيد حساب الدليل، لكل حساب دليل.
      </p>
      {loading ? (
        <Loading />
      ) : error ? (
        <ErrorBox message={error} />
      ) : (
        <>
          {hasDifference && (
            <div className="notice-box">
              يوجد فرق بين رصيد الخزينة ورصيد الدليل في الحسابات المعلّمة أدناه.
              السبب المعروف: قيود يدوية مسجّلة مباشرة على حساب الدليل لا تمر على
              شاشة الخزينة، فتحرّك الدليل ولا تحرّك الرصيد التشغيلي. راجع هذه
              القيود قبل اعتماد الأرصدة — الفرق معروض كما هو ولم يُعدّل.
            </div>
          )}
          {rows.length === 0 ? (
            <EmptyState title="لا توجد خزائن مرتبطة بحسابات دليل بعد." description="اربط كل خزينة بحساب في دليل الحسابات ليظهر الفرق بين الرصيدين." />
          ) : (
            <div className="table-wrap" style={{ maxWidth: "100%", minWidth: 0 }}>
              <table className="table">
                <thead>
                  <tr>
                    <th>الخزينة</th>
                    <th>حساب الدليل</th>
                    <th className="num">الرصيد التشغيلي</th>
                    <th className="num">رصيد الدليل</th>
                    <th className="num">الفرق (التشغيلي − الدليل)</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => {
                    const difference = Number(row.difference);
                    const mismatched = difference !== 0;
                    // صف مجمّع لعدة خزائن على حساب دليل واحد: اسم مختصر بدل
                    // سطر طويل، وأسماء الخزائن كاملة في tooltip.
                    const grouped = row.treasury_accounts.length > 1;
                    const label = grouped
                      ? `حساب الدليل ${row.gl_account_code} — ${treasuryCountLabel(row.treasury_accounts.length)}`
                      : row.name;
                    return (
                      <tr key={row.treasury_account}>
                        <td title={row.name} style={{ whiteSpace: "nowrap" }}>
                          {label}
                        </td>
                        <td>{row.gl_account_code}</td>
                        <td className="num">{fmtMoney(row.current_balance)}</td>
                        <td className="num">{fmtMoney(row.gl_balance)}</td>
                        <td
                          className="num"
                          style={
                            mismatched
                              ? { color: "var(--danger)", fontWeight: 600 }
                              : { color: "var(--muted)" }
                          }
                        >
                          {mismatched ? fmtMoney(row.difference) : "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </Card>
  );
}
