// معاينة محلية لشاشة تعديل سياسة الإجازات — للقطات الشاشة والتحقق من الحمولة.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import "bootstrap/dist/css/bootstrap.rtl.min.css";
import "../src/index.css";
import "../src/look.css";
import "../src/tables.css";
import { AuthProvider } from "../src/auth";
import { PermissionsProvider } from "../src/permissions";
import { LeavePolicyPage } from "../src/pages/hr/LeavePolicy";

const USER = {
  id: 1,
  username: "admin",
  full_name_ar: "أحمد",
  role: "admin",
  company: { id: 1, name: "شركة النيل للنقل" },
  branch: 1,
};

const POLICY = {
  id: 1,
  company: 1,
  annual_days: 21,
  sick_days: 7,
  emergency_days: 6,
  long_service_years: 10,
  long_service_annual_days: 30,
  long_service_age: 50,
  carryover_max_days: null,
  carryover_start_year: 2026,
  cap_applies_to_settlement: false,
};

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

(window as unknown as { __payloads: unknown[] }).__payloads = [];

const realFetch = window.fetch.bind(window);
window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  if (url.includes("/api/")) {
    if (init?.method && init.method !== "GET" && init.body) {
      (window as unknown as { __payloads: unknown[] }).__payloads.push(JSON.parse(String(init.body)));
    }
    if (url.includes("/auth/me/")) return json(USER);
    if (url.includes("/permissions/me/"))
      return json({
        roles: ["admin"],
        permissions: ["hr:view", "hr:edit"],
        company_permissions: ["hr:edit"],
      });
    if (url.includes("/hr/leave-policy/")) return json(POLICY);
    return json([]);
  }
  return realFetch(input, init);
};

localStorage.setItem("erp_token", "preview-token");
localStorage.setItem("erp_user", JSON.stringify(USER));

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <MemoryRouter initialEntries={["/hr/leave-policy/edit"]}>
      <AuthProvider>
        <PermissionsProvider>
          <div className="shell">
            <div className="main" style={{ flex: 1, minWidth: 0 }}>
              <main className="content">
                <Routes>
                  <Route path="/hr/leave-policy/edit" element={<LeavePolicyPage />} />
                  <Route path="/hr/leave-policy" element={<LeavePolicyPage />} />
                </Routes>
              </main>
            </div>
          </div>
        </PermissionsProvider>
      </AuthProvider>
    </MemoryRouter>
  </StrictMode>,
);
