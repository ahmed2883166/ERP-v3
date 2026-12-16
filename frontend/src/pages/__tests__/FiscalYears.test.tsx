import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, is_superuser: true },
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
import FiscalYearsPage from "../FiscalYears";

const year = {
  id: 1,
  name: "2026",
  start_date: "2026-01-01",
  end_date: "2026-12-31",
  is_closed: false,
};

beforeEach(() => {
  vi.mocked(apiGet).mockReset();
  vi.mocked(apiPost).mockReset();
  vi.mocked(apiGet).mockImplementation((path: string) =>
    Promise.resolve(path.includes("/fiscal-years/") ? [year] : [] as never) as never,
  );
});

describe("إنشاء سنة مالية", () => {
  it("يرسل الاسم والتاريخين إلى واجهة الإنشاء", async () => {
    vi.mocked(apiPost).mockResolvedValue({
      id: 2,
      name: "2027",
      start_date: "2027-01-01",
      end_date: "2027-12-31",
      is_closed: false,
    } as never);
    render(<FiscalYearsPage />);

    fireEvent.change(await screen.findByLabelText("اسم السنة المالية"), { target: { value: "2027" } });
    fireEvent.change(screen.getByLabelText("تاريخ البداية"), { target: { value: "2027-01-01" } });
    fireEvent.change(screen.getByLabelText("تاريخ النهاية"), { target: { value: "2027-12-31" } });
    fireEvent.click(screen.getByRole("button", { name: "إنشاء السنة المالية" }));

    await waitFor(() => expect(apiPost).toHaveBeenCalledTimes(1));
    expect(apiPost).toHaveBeenCalledWith("/core/fiscal-years/?company=1", {
      name: "2027",
      start_date: "2027-01-01",
      end_date: "2027-12-31",
    });
    expect(await screen.findByText("تم إنشاء السنة المالية 2027، وتم إنشاء فتراتها الشهرية تلقائيًا.")).toBeTruthy();
  });

  it("يرفض اسمًا فارغًا بعد إزالة المسافات دون طلب الإنشاء", async () => {
    render(<FiscalYearsPage />);
    fireEvent.change(await screen.findByLabelText("اسم السنة المالية"), { target: { value: "   " } });
    fireEvent.change(screen.getByLabelText("تاريخ البداية"), { target: { value: "2027-01-01" } });
    fireEvent.change(screen.getByLabelText("تاريخ النهاية"), { target: { value: "2027-12-31" } });
    fireEvent.click(screen.getByRole("button", { name: "إنشاء السنة المالية" }));

    expect(await screen.findByText("اكتب اسم السنة المالية.")).toBeTruthy();
    expect(apiPost).not.toHaveBeenCalled();
  });

  it("يرفض تاريخ نهاية قبل البداية دون طلب الإنشاء", async () => {
    render(<FiscalYearsPage />);
    fireEvent.change(await screen.findByLabelText("اسم السنة المالية"), { target: { value: "2027" } });
    fireEvent.change(screen.getByLabelText("تاريخ البداية"), { target: { value: "2027-12-31" } });
    fireEvent.change(screen.getByLabelText("تاريخ النهاية"), { target: { value: "2027-01-01" } });
    fireEvent.click(screen.getByRole("button", { name: "إنشاء السنة المالية" }));

    expect(await screen.findByText("تاريخ النهاية يجب أن يكون في تاريخ البداية أو بعده.")).toBeTruthy();
    expect(apiPost).not.toHaveBeenCalled();
  });

  it("يرفض تداخل التواريخ مع سنة موجودة قبل إرسال الطلب", async () => {
    render(<FiscalYearsPage />);
    fireEvent.change(await screen.findByLabelText("اسم السنة المالية"), { target: { value: "2026-2" } });
    fireEvent.change(screen.getByLabelText("تاريخ البداية"), { target: { value: "2026-06-01" } });
    fireEvent.change(screen.getByLabelText("تاريخ النهاية"), { target: { value: "2027-05-31" } });
    fireEvent.click(screen.getByRole("button", { name: "إنشاء السنة المالية" }));

    expect(await screen.findByText(/الفترة تتداخل مع السنة المالية «2026»/)).toBeTruthy();
    expect(apiPost).not.toHaveBeenCalled();
  });
});
