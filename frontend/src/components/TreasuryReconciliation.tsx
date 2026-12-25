import { fmtMoney, type TreasuryReconRow } from "../api";
import { Card, DataTable, ErrorBox, Loading } from "./ui";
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
            <DataTable
              columns={[
                {
                  key: "name",
                  header: "الخزينة",
                  render: (row) => {
                    // رد الـAPI ممكن ييجي بلا `treasury_accounts` (خزينة واحدة
                    // مربوطة) — بلا الحماية دي الصفحة كلها كانت تقع على `.length`.
                    const linked = row.treasury_accounts ?? [];
                    const grouped = linked.length > 1;
                    const label = grouped
                      ? `حساب الدليل ${row.gl_account_code} — ${treasuryCountLabel(linked.length)}`
                      : row.name;
                    return <span title={row.name}>{label}</span>;
                  },
                },
                { key: "gl_account_code", header: "حساب الدليل" },
                { key: "current_balance", header: "الرصيد التشغيلي", numeric: true, render: (row) => fmtMoney(row.current_balance) },
                { key: "gl_balance", header: "رصيد الدليل", numeric: true, render: (row) => fmtMoney(row.gl_balance) },
                {
                  key: "difference",
                  header: "الفرق (التشغيلي − الدليل)",
                  numeric: true,
                  isNegative: (row) => Number(row.difference) < 0,
                  render: (row) => {
                    const mismatched = Number(row.difference) !== 0;
                    return (
                      <span style={mismatched ? { color: "var(--danger)", fontWeight: 600 } : { color: "var(--muted)" }}>
                        {mismatched ? fmtMoney(row.difference) : "—"}
                      </span>
                    );
                  },
                },
              ]}
              rows={rows}
              rowKey={(row) => row.treasury_account}
              tableClassName="table--mobile-cards"
              searchable={false}
            />
          )}
        </>
      )}
    </Card>
  );
}
