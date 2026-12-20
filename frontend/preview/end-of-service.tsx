// معاينة محلية لنموذج تسوية نهاية الخدمة — للقطات الشاشة فقط.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import "bootstrap/dist/css/bootstrap.rtl.min.css";
import "../src/index.css";
import "../src/look.css";
import "../src/tables.css";
import { AuthProvider } from "../src/auth";
import { PermissionsProvider } from "../src/permissions";
import EndOfServicePage from "../src/pages/hr/EndOfService";

const USER = {
  id: 1,
  username: "admin",
  full_name_ar: "أحمد",
  role: "admin",
  company: { id: 1, name: "شركة النيل للنقل" },
  branch: 1,
};

const EMPLOYEES = [
  { id: 7, code: "E-007", full_name_ar: "منى عبد الرحمن" },
  { id: 8, code: "E-008", full_name_ar: "سامي فؤاد" },
];

function json(data: unknown) {
  return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
}

(window as unknown as { __urls: string[] }).__urls = [];

const realFetch = window.fetch.bind(window);
window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  if (url.includes("/api/")) {
    if (url.includes("/eos-settlements/preview/")) {
      (window as unknown as { __urls: string[] }).__urls.push(url);
      const typed = new URL(url, "http://x").searchParams.get("unused_leave_days");
      // الـview الحقيقي بيرجّع Decimal كنص — نجاري ده في الهارنس.
      return json({
        // حالات حدّية: 99 = متاح null · 98 = مدفوع null · غير كده نص Decimal زي الـview الحقيقي.
        available_leave_days: typed === "99" ? null : typed !== null ? String(Number(typed)) : "18.00",
        unused_leave_days: typed === "98" ? null : "26.00",
        years_of_service: "7.4",
        eos_amount: "42500.00",
        net_amount: "38900.00",
        warnings: [
          "يوجد تسوية سابقة لهذا الموظف — راجعها قبل الترحيل.",
          "قسط سلفة مرحّل غير مصروف — سيُخصم من الصافي.",
        ],
      });
    }
    if (url.includes("/auth/me/")) return json(USER);
    if (url.includes("/permissions/me/"))
      return json({ roles: ["admin"], permissions: ["hr:create", "hr:post", "hr:reverse"], company_permissions: ["hr:edit"] });
    if (url.includes("/hr/employees/")) return json(EMPLOYEES);
    return json([]);
  }
  return realFetch(input, init);
};

localStorage.setItem("erp_token", "preview-token");
localStorage.setItem("erp_user", JSON.stringify(USER));

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <MemoryRouter initialEntries={["/hr/end-of-service/new"]}>
      <AuthProvider>
        <PermissionsProvider>
          <div className="shell">
            <div className="main" style={{ flex: 1, minWidth: 0 }}>
              <main className="content">
                <Routes>
                  <Route path="/hr/end-of-service/new" element={<EndOfServicePage />} />
                  <Route path="/hr/end-of-service" element={<EndOfServicePage />} />
                </Routes>
              </main>
            </div>
          </div>
        </PermissionsProvider>
      </AuthProvider>
    </MemoryRouter>
  </StrictMode>,
);
