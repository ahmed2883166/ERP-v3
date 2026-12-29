import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import CustodyPage from "../Custody";

vi.mock("../../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    hrApi: { employees: { list: vi.fn().mockResolvedValue([]) } },
  };
});
vi.mock("../../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../../../permissions", () => ({
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: () => true,
  }),
}));

import { apiGet } from "../../../api";

const base = {
  employee: 1,
  employee_name: "موظف اختبار",
  amount: 5000,
  purpose: "مصروفات موقع",
  issue_date: "2026-12-01",
  treasury_account: 1,
  total_expensed: 0,
  total_returned: 0,
  payable_to_employee: 0,
  settlements: [],
};

describe("CustodyPage — حالة العهدة المعكوسة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/custody/custodies/")) {
        return Promise.resolve([
          { ...base, id: 1, status: "OPEN", remaining_balance: 5000 },
          { ...base, id: 2, status: "REVERSED", remaining_balance: 0 },
        ]);
      }
      return Promise.resolve([]);
    });
  });

  it("تسمية عربية وشارة مميزة للمعكوسة، وبلا زر تسوية لها", async () => {
    render(
      <MemoryRouter initialEntries={["/custody"]}>
        <CustodyPage />
      </MemoryRouter>,
    );
    // «إخفاء المعكوس» مفعّل افتراضيًا (٢٨/١٢): نكشف الصف قبل فحص شارته.
    fireEvent.click(await screen.findByRole("checkbox", { name: /إخفاء المعكوس/ }));
    const badge = await screen.findByText("معكوسة", { selector: "span" });
    expect(badge.className).toContain("badge-danger");
    expect(screen.queryByText("REVERSED")).toBeNull();
    // صف المعكوسة باهت (muted) والمتبقي صفر
    const row = badge.closest("tr");
    expect(row?.className).toContain("muted");
    // زر التسوية للمفتوحة فقط
    await waitFor(() => expect(screen.getAllByText("تسوية")).toHaveLength(1));
    expect(screen.getByText("مفتوحة", { selector: "td" })).toBeTruthy();
  });

  it("المعكوسة ضمن خيارات فلتر الحالة", async () => {
    render(
      <MemoryRouter initialEntries={["/custody"]}>
        <CustodyPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("checkbox", { name: /إخفاء المعكوس/ }));
    await screen.findByText("معكوسة", { selector: "span" });
    // زر فلتر «معكوسة» بجانب شارة الصف
    expect(screen.getAllByText("معكوسة").length).toBeGreaterThanOrEqual(2);
  });
});
