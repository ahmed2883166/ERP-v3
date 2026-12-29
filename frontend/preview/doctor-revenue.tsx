// معاينة محلية لتقرير إيراد الأطباء — للقطات الشاشة، لا تدخل حزمة العميل.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import "bootstrap/dist/css/bootstrap.rtl.min.css";
import "../src/index.css";
import "../src/look.css";
import "../src/tables.css";
import { AuthProvider } from "../src/auth";
import { PermissionsProvider } from "../src/permissions";
import { DoctorRevenuePage } from "../src/pages/reports/DoctorRevenue";

const USER = {
  id: 1,
  username: "admin",
  full_name_ar: "أحمد",
  role: "admin",
  company: { id: 1, name: "عيادة النيل" },
  branch: 1,
};

const DOCTORS = [
  { id: 1, code: "DOC-1", full_name_ar: "د. سامي عبد الله" },
  { id: 2, code: "DOC-2", full_name_ar: "د. هدى مصطفى" },
  { id: 3, code: "DOC-3", full_name_ar: "د. كريم فؤاد" },
];

const REPORT = {
  company: 1,
  date_from: "2026-12-01",
  date_to: "2026-12-31",
  branch_id: null,
  branch_name: "",
  rows: [
    {
      doctor_id: 1,
      doctor_code: "DOC-1",
      doctor_name: "د. سامي عبد الله",
      specialty: "باطنة",
      department_name: "الباطنة",
      visits: 96,
      invoices: 94,
      examination_total: "19200.00",
      revenue: "24650.00",
      share_pct: "40.0000",
      share_amount: "7680.00",
    },
    {
      doctor_id: 2,
      doctor_code: "DOC-2",
      doctor_name: "د. هدى مصطفى",
      specialty: "أطفال",
      department_name: "الأطفال",
      visits: 71,
      invoices: 70,
      examination_total: "17750.00",
      revenue: "21400.00",
      share_pct: "35.0000",
      share_amount: "6212.50",
    },
    {
      doctor_id: 3,
      doctor_code: "DOC-3",
      doctor_name: "د. كريم فؤاد",
      specialty: "قلب",
      department_name: "القلب",
      visits: 38,
      invoices: 38,
      examination_total: "11400.00",
      revenue: "15200.00",
      share_pct: "0.0000",
      share_amount: "0.00",
    },
  ],
  totals: {
    visits: 205,
    invoices: 202,
    examination_total: "48350.00",
    revenue: "61250.00",
    share_amount: "13892.50",
    doctor_count: 3,
  },
};

function json(data: unknown) {
  return new Response(JSON.stringify(data), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function pick(url: string): unknown {
  if (url.includes("/auth/me/")) return USER;
  if (url.includes("/permissions/me/"))
    return {
      roles: ["admin"],
      permissions: ["reports:view", "medical:view", "hr:view", "core:branch_all"],
    };
  if (url.includes("/medical/doctors/")) return DOCTORS;
  if (url.includes("/reports/doctor-revenue/")) return REPORT;
  return {};
}

const realFetch = window.fetch.bind(window);
window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  if (url.includes("/api/")) return json(pick(url));
  return realFetch(input, init);
};

localStorage.setItem("erp_token", "preview-token");
localStorage.setItem("erp_user", JSON.stringify(USER));

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <MemoryRouter initialEntries={["/reports/doctor-revenue"]}>
      <AuthProvider>
        <PermissionsProvider>
          <div className="shell">
            <div className="main" style={{ flex: 1, minWidth: 0 }}>
              <main className="content">
                <Routes>
                  <Route path="/reports/doctor-revenue" element={<DoctorRevenuePage />} />
                </Routes>
              </main>
            </div>
          </div>
        </PermissionsProvider>
      </AuthProvider>
    </MemoryRouter>
  </StrictMode>,
);
