// ٥/٩ (تقرير 16 ديسمبر) — **اختبار تثبيت للسلوك الحالي، بلا أي تعديل في الكود.**
//
// البند كان: «تغيير التاريخ بعد المعاينة لا يلغيها، فيختلف المعروض عمّا
// يُنشأ» — تعاين يناير، تغيّر الفترة لفبراير، تنشئ وأنت تقرأ أرقام يناير.
// الشاشة اليوم تلغي المعاينة في `onChange` لكل من «من» و«إلى»
// (frontend/src/pages/tax/VatReturn.tsx) ويعود زر الإنشاء معطّلًا لأن
// شرطه `preview`. هذا الملف يثبّت ذلك السلوك حتى لا يعود العيب صامتًا في
// موجة واجهة تالية.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiPatch: vi.fn() };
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

import { apiGet, apiPost } from "../../api";
import { VatReturnPage } from "../tax/VatReturn";

const preview = {
  period_start: "2026-12-01",
  period_end: "2026-12-31",
  period_key: "2026-12",
  output_tax: "14000.00",
  input_tax: "4000.00",
  net_payable: "10000.00",
  source: { sales_invoices: 7, sales_returns: 1, purchase_invoices: 5, purchase_returns: 0 },
};

const renderNew = () =>
  render(
    <MemoryRouter initialEntries={["/tax/vat-return/new"]}>
      <VatReturnPage />
    </MemoryRouter>,
  );

const previewVisible = () => screen.queryByText(/ضريبة المخرجات/);

const openPreview = async () => {
  renderNew();
  // 16/12/2026 — يوم التقرير نفسه، فالفترة الافتراضية شهر ديسمبر كامل.
  expect(await screen.findByDisplayValue("01/12/2026")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "معاينة" }));
  expect(await screen.findByText(/ضريبة المخرجات/)).toBeInTheDocument();
};

beforeEach(() => {
  vi.mocked(apiGet).mockReset();
  vi.mocked(apiGet).mockImplementation((path: string) =>
    Promise.resolve((path.includes("/tax/vat-returns/preview/") ? preview : []) as never),
  );
  vi.mocked(apiPost).mockReset();
  vi.mocked(apiPost).mockResolvedValue({} as never);
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2026, 11, 16, 10, 0, 0));
});

describe("٥/٩ — تثبيت: تغيير الفترة بعد المعاينة يُلغيها", () => {
  it("المعاينة تظهر أولًا وزر الإنشاء يتفعّل بعدها", async () => {
    await openPreview();
    expect(screen.getByRole("button", { name: "إنشاء إقرار مسودة" })).toBeEnabled();
    vi.useRealTimers();
  });

  it("تغيير «من» يمسح المعاينة ويعطّل الإنشاء من جديد", async () => {
    await openPreview();
    fireEvent.change(screen.getByDisplayValue("01/12/2026"), { target: { value: "01/01/2027" } });
    expect(previewVisible()).toBeNull();
    expect(screen.getByRole("button", { name: "إنشاء إقرار مسودة" })).toBeDisabled();
    expect(apiPost).not.toHaveBeenCalled();
    vi.useRealTimers();
  });

  it("تغيير «إلى» يمسح المعاينة ويعطّل الإنشاء من جديد", async () => {
    await openPreview();
    fireEvent.change(screen.getByDisplayValue("31/12/2026"), { target: { value: "31/01/2027" } });
    expect(previewVisible()).toBeNull();
    expect(screen.getByRole("button", { name: "إنشاء إقرار مسودة" })).toBeDisabled();
    expect(apiPost).not.toHaveBeenCalled();
    vi.useRealTimers();
  });

  it("إعادة المعاينة بعد التغيير تعرض أرقام الفترة الجديدة لا القديمة", async () => {
    await openPreview();
    fireEvent.change(screen.getByDisplayValue("01/12/2026"), { target: { value: "01/01/2027" } });
    expect(previewVisible()).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "معاينة" }));
    expect(await screen.findByText(/ضريبة المخرجات/)).toBeInTheDocument();
    // النداء الثاني ذهب بالفترة الجديدة، لا بفترة ديسمبر المعروضة قبلًا.
    const previewCalls = vi
      .mocked(apiGet)
      .mock.calls.map((c) => String(c[0]))
      .filter((p) => p.includes("/tax/vat-returns/preview/"));
    expect(previewCalls).toHaveLength(2);
    expect(previewCalls[0]).toContain("period_start=2026-12-01");
    expect(previewCalls[1]).toContain("period_start=2027-01-01");
    vi.useRealTimers();
  });
});
