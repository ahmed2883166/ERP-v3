// إثبات: شاشة سياسة الخصم تعرض حدود فاتورة البيع فقط — الخادم يتجاهل حدود
// فاتورة الشراء وأمر الشراء ودفعة المورد (لا حقل خصم لها في الموديل).
import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("../../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../../api")>();
  return { ...original, apiGet: vi.fn(), apiPut: vi.fn() };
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
    hasCompanyPerm: () => true,
  }),
}));

import { apiGet } from "../../../api";
import { DiscountPolicyPage } from "../DiscountPolicy";

const get = vi.mocked(apiGet);

const fullPolicy = {
  sales_max_discount_pct: "10",
  sales_max_discount_amount: "500",
  purchase_max_discount_pct: "5",
  purchase_max_discount_amount: "300",
  order_max_discount_pct: "4",
  order_max_discount_amount: "200",
  payment_max_discount_pct: "3",
  payment_max_discount_amount: "100",
  is_active: true,
};

beforeEach(() => {
  vi.clearAllMocks();
});

describe("سياسة الخصم — حدود فاتورة البيع فقط", () => {
  it("تعرض حدود البيع وتتجاهل حدود الشراء والأمر والدفعة", async () => {
    get.mockResolvedValue(fullPolicy as never);
    render(<DiscountPolicyPage />);

    expect(
      await screen.findByText(/حد نسبة خصم فاتورة البيع/),
    ).toBeTruthy();
    expect(screen.getByText(/حد مبلغ خصم فاتورة البيع/)).toBeTruthy();
    // الأنواع التي يتجاهلها الخادم لا تُعرض أصلًا.
    expect(screen.queryByText(/فاتورة الشراء/)).toBeNull();
    expect(screen.queryByText(/أمر الشراء/)).toBeNull();
    expect(screen.queryByText(/خصم الدفعة/)).toBeNull();
  });

  it("رد فيه null للحدود الأخرى لا يكسر الشاشة", async () => {
    get.mockResolvedValue({
      sales_max_discount_pct: null,
      sales_max_discount_amount: null,
      purchase_max_discount_pct: null,
      purchase_max_discount_amount: null,
      order_max_discount_pct: null,
      order_max_discount_amount: null,
      payment_max_discount_pct: null,
      payment_max_discount_amount: null,
      is_active: true,
    } as never);

    render(<DiscountPolicyPage />);

    expect(await screen.findByText(/حد نسبة خصم فاتورة البيع/)).toBeTruthy();
    expect(screen.queryByText(/فاتورة الشراء/)).toBeNull();
  });
});
