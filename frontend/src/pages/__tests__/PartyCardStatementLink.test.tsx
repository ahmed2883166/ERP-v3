// بطاقة الطرف: «كشف الحساب» كان بيفتح الكشف فاضي (بلا الطرف) فيعيد المستخدم
// الاختيار من الأول. الرابط بقى يحمل معرّف الطرف ونوعه، والكشف يقرأهما ويبدأ
// على نفس الحساب فورًا (PartnerStatement.tsx:108-116 و:133-141).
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

const customer = {
  id: 42,
  name: "شركة النور",
  phone: "01000000000",
  outstanding: 1500,
  credit_limit: 5000,
};
const supplier = { id: 77, name: "مورد الأمانة", phone: "01111111111", outstanding: 0 };

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.startsWith("/partners/customers/")) return Promise.resolve([customer] as never);
    if (path.startsWith("/partners/suppliers/")) return Promise.resolve([supplier] as never);
    return Promise.resolve([] as never);
  });
});

describe("بطاقة الطرف — رابط كشف الحساب", () => {
  it("كشف حساب العميل يفتح على نفس العميل", async () => {
    render(
      <MemoryRouter initialEntries={["/parties?party=client"]}>
        <PartiesPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "البطاقة" }));
    const link = await screen.findByRole("link", { name: "كشف حساب العميل" });
    expect(link.getAttribute("href")).toContain("partner=42");
    expect(link.getAttribute("href")).toContain("partner_type=customer");
    expect(link.getAttribute("href")).toContain("party=partner");
  });
});
