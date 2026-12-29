// بند ١١: زرار «إعادة احتساب» لمسودة تسوية نهاية الخدمة.
// رسالة رفض الترحيل كانت تقول «أعد احتساب المسودة» والمسار موجود في الخادم
// (hr/views.py:4504) لكن الشاشة ما كانش فيها زرار له — فالطريقة الوحيدة
// لتغيير أي مدخل كانت تعديل بيانات العمل نفسها.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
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

import { apiGet, apiPost } from "../../api";
import EndOfServicePage from "../hr/EndOfService";

const draft = {
  id: 7,
  employee: 1,
  employee_name: "أحمد علي",
  employee_code: "E-1",
  termination_date: "2026-12-20",
  years_of_service: 3,
  months_due: 0,
  eos_amount: 5000,
  unused_leave_amount: 800,
  unused_leave_days: 4,
  loan_deduction: 0,
  net_amount: 5800,
  status: "draft",
  journal_entry: null,
};

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.startsWith("/hr/eos-settlements/")) return Promise.resolve([draft] as never);
    return Promise.resolve([] as never);
  });
  vi.mocked(apiPost).mockResolvedValue(draft as never);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

describe("إعادة احتساب مسودة نهاية الخدمة", () => {
  it("الزرار يظهر للمسودة وينادي الـendpoint الموجود", async () => {
    render(
      <MemoryRouter initialEntries={["/hr/end-of-service"]}>
        <EndOfServicePage />
      </MemoryRouter>,
    );
    const button = await screen.findByRole("button", { name: "إعادة احتساب" });
    fireEvent.click(button);
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/hr/eos-settlements/7/recalculate/", {}),
    );
  });
});
