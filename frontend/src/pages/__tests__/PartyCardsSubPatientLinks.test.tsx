// بطاقتا مقاول الباطن والمريض: «كشف الحساب» كان بيفتح الكشف فاضي بلا الطرف.
// الرابط بقى يحمل المعرّف، والشاشتان تقرآه (searchParam) وتبدأا على نفس الطرف
// — نفس سلوك كشف العميل/المورد.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import { apiGet } from "../../api";
import PartiesPage from "../Parties";

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.startsWith("/contracting/subcontractors/")) {
      return Promise.resolve([{ id: 55, name: "مقاول الأساسات", retention_percent: 5 }] as never);
    }
    if (path.startsWith("/medical/patients/")) {
      return Promise.resolve([{ id: 88, name: "مريض اختبار", phone: "01234567890" }] as never);
    }
    return Promise.resolve([] as never);
  });
});

function renderAt(url: string) {
  // الشاشة تقرأ ?party= من window.location (زي باقي الروابط العميقة)،
  // فالعنوان يُضبط على الـhistory قبل الرسم — MemoryRouter وحده ما بيغيّرشه.
  window.history.replaceState({}, "", url);
  return render(
    <MemoryRouter initialEntries={[url.split("?")[0]]}>
      <PartiesPage />
    </MemoryRouter>,
  );
}

describe("بطاقة المقاول والمريض — رابط كشف الحساب", () => {
  it("كشف حساب المقاول يفتح على نفس المقاول", async () => {
    renderAt("/parties?party=subcontractor");
    fireEvent.click(await screen.findByRole("button", { name: "البطاقة" }));
    const link = await screen.findByRole("link", { name: "كشف حساب المقاول" });
    expect(link.getAttribute("href")).toContain("subcontractor=55");
    expect(link.getAttribute("href")).toContain("party=subcontractor");
  });

  it("كشف حساب المريض يفتح على نفس المريض", async () => {
    renderAt("/parties?party=patient");
    fireEvent.click(await screen.findByRole("button", { name: "البطاقة" }));
    const link = await screen.findByRole("link", { name: "كشف حساب المريض" });
    expect(link.getAttribute("href")).toContain("patient=88");
    expect(link.getAttribute("href")).toContain("party=patient");
  });
});
