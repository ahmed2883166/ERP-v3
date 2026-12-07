import { apiGet, companyIdOf, type Branch, type Company } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../components/ui";

/** الشركات والفروع — عرض بسيط من واجهتي /core/companies/ و/core/branches/ الموجودتين. */
export default function CompaniesPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const companies = useLoad<Company[]>(() => apiGet<Company[]>("/core/companies/"), []);
  const branches = useLoad<Branch[]>(
    () => apiGet<Branch[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const loading = companies.loading || branches.loading;
  const error = companies.error ?? branches.error;

  return (
    <div>
      <PageHeader title="الشركات والفروع" subtitle="بيانات الشركة الحالية وفروعها" />
      {loading ? (
        <Loading />
      ) : error ? (
        <ErrorBox message={error} />
      ) : (
        <>
          <Card title={`الشركات (${(companies.data ?? []).length})`}>
            {(companies.data ?? []).length === 0 ? (
              <p className="muted">لا توجد شركات.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr><th>الشركة</th><th>الرقم الضريبي</th><th>الهاتف</th><th>البريد</th><th>العملة</th><th>الدولة</th><th>العنوان</th></tr>
                  </thead>
                  <tbody>
                    {(companies.data ?? []).map((c) => (
                      <tr key={c.id}>
                        <td>{c.name}{c.id === companyId ? " (الحالية)" : ""}</td>
                        <td>{c.tax_number || "—"}</td>
                        <td>{c.phone || "—"}</td>
                        <td>{c.email || "—"}</td>
                        <td>{c.currency_code || "—"}</td>
                        <td>{c.country || "—"}</td>
                        <td>{c.address || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          <Card title={`الفروع (${(branches.data ?? []).length})`}>
            {(branches.data ?? []).length === 0 ? (
              <p className="muted">لا توجد فروع للشركة الحالية.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr><th>الفرع</th><th>النوع</th><th>الهاتف</th><th>العنوان</th></tr>
                  </thead>
                  <tbody>
                    {(branches.data ?? []).map((b) => (
                      <tr key={b.id}>
                        <td>{b.name}</td>
                        <td>
                          <StatusBadge tone={b.is_main ? "blue" : "grey"}>
                            {b.is_main ? "رئيسي" : "فرع"}
                          </StatusBadge>
                        </td>
                        <td>{b.phone || "—"}</td>
                        <td>{b.address || "—"}</td>
                      </tr>
                    ))}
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
