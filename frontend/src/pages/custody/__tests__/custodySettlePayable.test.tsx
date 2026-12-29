// بند ١٠: زرار «سداد المستحق» في جدول تسويات العهدة.
// الـendpoint موجود ومُختبَر في الخادم (custody/tests_dec19_payable_reversal.py)؛
// اللي كان ناقصًا هو الزرار: رصيد 2200 يفضل مفتوحًا لأن الشاشة ما كانش فيها
// طريق لسداده. الاختبار هنا يتأكد أن الزرار يظهر للمستحق الموجب فقط.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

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
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import CustodyPage from "../Custody";
import { apiGet } from "../../../api";

const settlement = (over: Record<string, unknown>) => ({
  custody: 1,
  settlement_date: "2026-12-05",
  total_expenses: 12000,
  covered_expense: 10000,
  payable_amount: 0,
  returned_amount: 0,
  shortage_amount: 0,
  status: "POSTED",
  lines: [],
  ...over,
});

const custody = {
  employee: 1,
  employee_name: "موظف اختبار",
  amount: 10000,
  purpose: "مصروفات موقع",
  issue_date: "2026-12-01",
  treasury_account: 1,
  total_expensed: 12000,
  total_returned: 0,
  payable_to_employee: 2000,
  settlements: [
    settlement({ id: 91, payable_amount: 2000 }),
    settlement({ id: 92, payable_amount: 0 }),
  ],
};

describe("CustodyPage — سداد مستحق الموظف", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/custody/custodies/")) {
        return Promise.resolve([{ ...custody, id: 1, status: "OPEN", remaining_balance: 0 }]);
      }
      return Promise.resolve([]);
    });
  });

  it("الزرار يظهر للتسوية اللي عليها مستحق بس", async () => {
    render(
      <MemoryRouter initialEntries={["/custody"]}>
        <CustodyPage />
      </MemoryRouter>,
    );
    // فتح نموذج التسوية يعرض جدول تسويات العهدة.
    fireEvent.click(await screen.findByRole("button", { name: "تسوية" }));
    const buttons = await screen.findAllByRole("button", { name: "سداد المستحق" });
    // تسويتان في الصف: واحدة عليها مستحق ٢٠٠٠ وواحدة بلا مستحق.
    expect(buttons).toHaveLength(1);
  });
});
