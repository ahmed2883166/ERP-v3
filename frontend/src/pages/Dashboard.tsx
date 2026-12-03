import { useEffect, useState } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type Invoice,
  type Partner,
  type Product,
  type TreasuryAccount,
  type TrialBalance,
} from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader } from "../components/ui";

export default function DashboardPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [counts, setCounts] = useState({ products: 0, customers: 0, invoices: 0 });
  const [treasuryTotal, setTreasuryTotal] = useState(0);
  const [tbTotals, setTbTotals] = useState<{ debit: number; credit: number } | null>(null);

  useEffect(() => {
    if (!companyId) return;
    let alive = true;
    (async () => {
      setLoading(true);
      try {
        const [products, customers, invoices, accounts, tb] = await Promise.all([
          apiGet<Product[]>(`/retail/products/?company=${companyId}`),
          apiGet<Partner[]>(`/partners/customers/?company=${companyId}`),
          apiGet<Invoice[]>(`/retail/invoices/?company=${companyId}`),
          apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
          apiGet<TrialBalance>(`/accounting/trial-balance/?company=${companyId}`),
        ]);
        if (!alive) return;
        setCounts({
          products: products.length,
          customers: customers.length,
          invoices: invoices.length,
        });
        setTreasuryTotal(
          accounts.reduce((s, a) => s + Number(a.current_balance ?? 0), 0),
        );
        setTbTotals(tb.totals);
        setError(null);
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : "تعذّر تحميل لوحة التحكم");
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [companyId]);

  return (
    <div>
      <PageHeader
        title="لوحة التحكم"
        subtitle={`مرحبًا ${user?.first_name || user?.username || ""} — نظرة عامة على نشاط الشركة`}
      />
      <ErrorBox message={error} />
      {loading ? (
        <Loading />
      ) : (
        <div className="stat-grid">
          <Card title="المنتجات">
            <div className="stat-num">{counts.products}</div>
            <div className="muted">منتج مسجّل</div>
          </Card>
          <Card title="العملاء">
            <div className="stat-num">{counts.customers}</div>
            <div className="muted">عميل مسجّل</div>
          </Card>
          <Card title="فواتير البيع">
            <div className="stat-num">{counts.invoices}</div>
            <div className="muted">فاتورة</div>
          </Card>
          <Card title="رصيد الخزينة والبنوك">
            <div className="stat-num">{fmtMoney(treasuryTotal)}</div>
            <div className="muted">إجمالي الأرصدة الحالية</div>
          </Card>
          <Card title="ميزان المراجعة — مدين">
            <div className="stat-num">{fmtMoney(tbTotals?.debit ?? 0)}</div>
            <div className="muted">إجمالي المدين</div>
          </Card>
          <Card title="ميزان المراجعة — دائن">
            <div className="stat-num">{fmtMoney(tbTotals?.credit ?? 0)}</div>
            <div className="muted">إجمالي الدائن</div>
          </Card>
        </div>
      )}
    </div>
  );
}
