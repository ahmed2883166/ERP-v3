// إقرار قيمة مضافة جديد: الفترة الافتراضية شهر كامل، وزر الإنشاء لا يفتح
// قبل معاينة أرقام الفترة.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    loading: false,
  }),
}));
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import { apiGet } from "../../api";
import { VatReturnPage } from "../tax/VatReturn";

beforeEach(() => {
  vi.mocked(apiGet).mockResolvedValue([] as never);
  // 16/12/2026 — يوم التقرير نفسه.
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2026, 11, 16, 10, 0, 0));
});

describe("إقرار قيمة مضافة جديد", () => {
  it("يفتح بالفترة الكاملة للشهر (01/12/2026 → 31/12/2026)", async () => {
    render(
      <MemoryRouter initialEntries={["/tax/vat-return/new"]}>
        <VatReturnPage />
      </MemoryRouter>,
    );
    expect(await screen.findByDisplayValue("01/12/2026")).toBeInTheDocument();
    expect(screen.getByDisplayValue("31/12/2026")).toBeInTheDocument();
    vi.useRealTimers();
  });

  it("زر «إنشاء إقرار مسودة» معطّل قبل المعاينة", async () => {
    render(
      <MemoryRouter initialEntries={["/tax/vat-return/new"]}>
        <VatReturnPage />
      </MemoryRouter>,
    );
    const btn = await screen.findByRole("button", { name: "إنشاء إقرار مسودة" });
    expect(btn).toBeDisabled();
    vi.useRealTimers();
  });
});
