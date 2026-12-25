// معاينة محلية لشاشة تسويات أصحاب العربيات (قسم صرف التأمين/الادخار) — بلا باك إند.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import "bootstrap/dist/css/bootstrap.rtl.min.css";
import "../src/index.css";
import "../src/look.css";
import "../src/tables.css";
import { AuthProvider } from "../src/auth";
import { PermissionsProvider } from "../src/permissions";
import { OwnerSettlementsPage } from "../src/pages/logistics/index";

const USER = {
  id: 1,
  username: "admin",
  full_name_ar: "أحمد",
  role: "admin",
  company: { id: 1, name: "شركة النيل للنقل" },
  branch: 1,
};

const OWNERS = [
  { id: 21, name: "محمد السيد", code: "S-021" },
  { id: 22, name: "سامي فؤاد", code: "S-022" },
];

function json(data: unknown) {
  return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
}

const realFetch = window.fetch.bind(window);
window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  if (url.includes("/api/")) {
    if (url.includes("/auth/me/")) return json(USER);
    if (url.includes("/permissions/me/"))
      return json({ roles: ["admin"], permissions: ["logistics:post", "logistics:view"], company_permissions: ["logistics:post"] });
    if (url.includes("/partners/suppliers/")) return json(OWNERS);
    return json([]);
  }
  return realFetch(input, init);
};

localStorage.setItem("erp_token", "preview-token");
localStorage.setItem("erp_user", JSON.stringify(USER));

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <MemoryRouter initialEntries={["/logistics/owner-settlements"]}>
      <AuthProvider>
        <PermissionsProvider>
          <div className="shell">
            <div className="main" style={{ flex: 1, minWidth: 0 }}>
              <main className="content">
                <Routes>
                  <Route path="/logistics/owner-settlements" element={<OwnerSettlementsPage />} />
                </Routes>
              </main>
            </div>
          </div>
        </PermissionsProvider>
      </AuthProvider>
    </MemoryRouter>
  </StrictMode>,
);
