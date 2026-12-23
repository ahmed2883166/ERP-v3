import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPatch: vi.fn(),
    apiDelete: vi.fn(),
  };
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

import { apiDelete, apiGet, apiPatch, apiPost } from "../../api";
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
  vi.mocked(apiPatch).mockReset();
  vi.mocked(apiDelete).mockReset();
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

describe("تعديل وحذف سنة مالية", () => {
  it("يفتح نموذج التعديل ويحفظ الحدود الجديدة عبر PATCH", async () => {
    vi.mocked(apiPatch).mockResolvedValue({ ...year, end_date: "2026-06-30" } as never);
    render(<FiscalYearsPage />);

    fireEvent.click(await screen.findByTitle("إجراءات أخرى"));
    fireEvent.click(await screen.findByRole("button", { name: "تعديل" }));
    // حقلان بنفس العنوان (نموذج الإنشاء ثم نموذج التعديل): الثاني هو التعديل.
    const endInputs = screen.getAllByLabelText("تاريخ النهاية");
    fireEvent.change(endInputs[endInputs.length - 1], { target: { value: "2026-06-30" } });
    fireEvent.click(screen.getByRole("button", { name: "حفظ التعديل" }));

    await waitFor(() => expect(apiPatch).toHaveBeenCalledTimes(1));
    expect(apiPatch).toHaveBeenCalledWith("/core/fiscal-years/1/?company=1", {
      name: "2026",
      start_date: "2026-01-01",
      end_date: "2026-06-30",
    });
    expect(await screen.findByText(/أُعيد بناء فتراتها الشهرية/)).toBeTruthy();
  });

  it("يعرض رفض الخادم للتعديل بدل إغلاق النموذج", async () => {
    vi.mocked(apiPatch).mockRejectedValue(
      new Error("تعديل الحدود يترك 2 من القيود المرحّلة خارج السنة المالية الجديدة"),
    );
    render(<FiscalYearsPage />);

    fireEvent.click(await screen.findByTitle("إجراءات أخرى"));
    fireEvent.click(await screen.findByRole("button", { name: "تعديل" }));
    const startInputs = screen.getAllByLabelText("تاريخ البداية");
    fireEvent.change(startInputs[startInputs.length - 1], { target: { value: "2026-02-01" } });
    fireEvent.click(screen.getByRole("button", { name: "حفظ التعديل" }));

    expect(await screen.findByText(/خارج السنة المالية الجديدة/)).toBeTruthy();
  });

  it("يحذف سنة فاضية بعد التأكيد", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.mocked(apiDelete).mockResolvedValue(undefined as never);
    render(<FiscalYearsPage />);

    fireEvent.click(await screen.findByTitle("إجراءات أخرى"));
    fireEvent.click(await screen.findByRole("button", { name: "حذف" }));

    await waitFor(() => expect(apiDelete).toHaveBeenCalledTimes(1));
    expect(apiDelete).toHaveBeenCalledWith("/core/fiscal-years/1/?company=1");
    expect(await screen.findByText("تم حذف السنة 2026.")).toBeTruthy();
  });

  it("لا يحذف بلا تأكيد ويظهر سبب الرفض", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<FiscalYearsPage />);

    fireEvent.click(await screen.findByTitle("إجراءات أخرى"));
    fireEvent.click(await screen.findByRole("button", { name: "حذف" }));
    expect(apiDelete).not.toHaveBeenCalled();

    vi.mocked(window.confirm).mockReturnValue(true);
    vi.mocked(apiDelete).mockRejectedValue(new Error("بها 3 من القيود المرحّلة داخل مداها"));
    fireEvent.click(screen.getByTitle("إجراءات أخرى"));
    fireEvent.click(screen.getByRole("button", { name: "حذف" }));

    expect(await screen.findByText(/بها 3 من القيود المرحّلة داخل مداها/)).toBeTruthy();
  });
});
