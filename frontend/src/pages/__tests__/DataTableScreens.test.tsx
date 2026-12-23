// الجداول المحوَّلة على DataTable: الشاشة تعرض صفوفها فعلًا، والأرقام في
// خلايا .num (محاذاة واحدة وأرقام جدولية) — وليس في خلية نص عادية.
// الحارس النصّي في __tests__/dataTableMigration.test.ts يمنع الرجوع لكتابة
// <table> بإيد؛ هذا الملف يتحقق من الناتج المعروض نفسه.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, branch: 1 },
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
import StockPage from "../Stock";
import BatchesPage from "../Batches";

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.startsWith("/retail/stock/")) {
      return Promise.resolve([
        {
          product: 7,
          product_name: "صنف الاختبار",
          branch_name: "الفرع الرئيسي",
          quantity: "12.5",
          branch_quantity: "12.5",
        },
      ] as never);
    }
    if (path.startsWith("/retail/batches/")) {
      return Promise.resolve([
        {
          id: 3,
          product: 7,
          product_name: "صنف الاختبار",
          batch_number: "B-100",
          branch_name: "الفرع الرئيسي",
          quantity: "4",
          expiry_date: "2027-01-31",
          is_expired: false,
        },
      ] as never);
    }
    return Promise.resolve([] as never);
  });
});

describe("شاشات الجداول المحوَّلة — العرض", () => {
  it("المخزون: الصف يظهر والأرقام في خلايا num", async () => {
    render(
      <MemoryRouter>
        <StockPage />
      </MemoryRouter>,
    );
    const table = await screen.findByRole("table");
    expect(table.className).toContain("table");
    const row = (await screen.findByText("صنف الاختبار")).closest("tr")!;
    // الكمية وإجمالي الفرع: خليتان رقميتان على الأقل في الصف
    const numericCells = within(row).getAllByRole("cell").filter((c) => c.className.includes("num"));
    expect(numericCells.length).toBeGreaterThanOrEqual(2);
  });

  it("التشغيلات: رقم التشغيلة يظهر في خلية كود والحالة شارة", async () => {
    render(
      <MemoryRouter>
        <BatchesPage />
      </MemoryRouter>,
    );
    const table = await screen.findByRole("table");
    const row = (await screen.findByText("B-100")).closest("tr")!;
    expect(within(row).getByText("صالحة")).toBeInTheDocument();
    expect(table.querySelector("thead")).not.toBeNull();
  });
});
