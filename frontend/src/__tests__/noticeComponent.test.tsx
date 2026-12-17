// بند ١٠٢: شكل واحد لكل رسائل «لا صلاحية» و«فشل التحميل».
// كانت أربعة أشكال مختلفة لنفس المعنى في أربع شاشات.
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../api")>();
  return {
    ...original,
    apiGet: vi.fn(() => Promise.resolve([])),
    apiPost: vi.fn(),
    apiPatch: vi.fn(),
  };
});
vi.mock("../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "viewer", role: "viewer", company: 1 },
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => false }),
}));

import { Notice } from "../components/ui";
import BackupPage from "../pages/backup/Backup";

describe("١٠٢ — مكوّن الرسائل الموحّد", () => {
  it("warning تحذير أصفر بدور alert", () => {
    render(<Notice tone="warning">لا تملك صلاحية</Notice>);
    const el = screen.getByRole("alert");
    expect(el.className).toContain("alert-warning");
    expect(el.textContent).toContain("لا تملك صلاحية");
  });

  it("danger خطأ أحمر بدور alert", () => {
    render(<Notice tone="danger">فشل التحميل</Notice>);
    const el = screen.getByRole("alert");
    expect(el.className).toContain("error-box");
  });

  it("يقبل زر إجراء بجانب النص", () => {
    render(
      <Notice tone="danger" action={<button type="button">إخفاء</button>}>
        رسالة
      </Notice>,
    );
    expect(screen.getByRole("button", { name: "إخفاء" })).toBeTruthy();
  });

  it("شاشة النسخ الاحتياطي تعرض رفض الصلاحية بنفس المكوّن (role=alert)", () => {
    render(
      <MemoryRouter initialEntries={["/backup"]}>
        <BackupPage />
      </MemoryRouter>,
    );
    const el = screen.getByRole("alert");
    expect(el.textContent).toContain("ليس لديك صلاحية عرض النسخ الاحتياطي");
    expect(el.className).toContain("alert-warning");
  });
});
