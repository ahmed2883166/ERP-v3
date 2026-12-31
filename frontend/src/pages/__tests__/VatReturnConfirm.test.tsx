// S2-12: تقديم إقرار القيمة المضافة وتسويته من الخزينة يحتاجان تأكيدًا صريحًا.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
    apiPatch: vi.fn(),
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

import { apiGet, apiPost, apiPostNoBody } from "../../api";
import { VatReturnPage } from "../tax/VatReturn";

const draft = {
  id: 5,
  period_key: "2026-11",
  period_start: "2026-11-01",
  period_end: "2026-11-30",
  status: "DRAFT",
  output_tax: "14000.00",
  input_tax: "9000.00",
  adjustment: "0.00",
  adjustment_reason: "",
  net_payable: "5000.00",
  settlement_entry: null,
  settlement_number: null,
  submitted_at: null,
  created_at: "2026-12-01T00:00:00Z",
};
const submitted = { ...draft, id: 6, period_key: "2026-10", status: "SUBMITTED" };

/** رد /eta-check/: ملفا مصلحة الضرائب مطابقان لضريبة الإقرار. */
const etaCheck = {
  period_key: "2026-11",
  matched: true,
  sales: {
    rows: 2,
    file_tax: "14000.00",
    file_net: "100000.00",
    return_tax: "14000.00",
    difference: "0.00",
    components: [],
    notes: [],
    file_name: "ETA-VAT-Sales-2026-11.xlsx",
  },
  purchases: {
    rows: 1,
    file_tax: "9000.00",
    file_net: "64285.71",
    return_tax: "9000.00",
    difference: "0.00",
    components: [],
    notes: [],
    file_name: "ETA-VAT-Purchases-2026-11.xlsx",
  },
};

/**
 * قائمة «حساب الخزينة» وحدها: الشاشة بقت فيها أكتر من combobox بعد إضافة لوحة
 * التعديل وحقل سياسة الغرامة، فالبحث بالدور وحده يطابق أكتر من عنصر.
 */
async function treasurySelect(): Promise<HTMLSelectElement> {
  const combos = (await screen.findAllByRole("combobox")) as HTMLSelectElement[];
  const found = combos.find((el) =>
    Array.from(el.options ?? []).some((option) => option.text.includes("اختر حساب خزينة")),
  );
  if (!found) throw new Error("قائمة حساب الخزينة مش موجودة على الشاشة");
  return found;
}

describe("VatReturnPage — تأكيد التقديم والتسوية", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/tax/vat-returns/preview/")) {
        return Promise.resolve({ output_tax: "0", input_tax: "0", net_payable: "0", source: {} });
      }
      if (path.includes("/eta-check/")) return Promise.resolve(etaCheck);
      if (path.includes("/tax/vat-returns/")) return Promise.resolve([draft, submitted]);
      if (path.includes("/treasury/accounts/")) {
        return Promise.resolve([{ id: 2, name: "خزينة الضريبة", current_balance: "100000.00" }]);
      }
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({ ...draft, status: "SUBMITTED" });
    vi.mocked(apiPostNoBody).mockReset();
    vi.mocked(apiPostNoBody).mockResolvedValue({ ...draft, status: "SUBMITTED" });
    vi.spyOn(window, "confirm").mockReset();
  });

  const openReturn = async (periodKey: string) => {
    render(
      <MemoryRouter initialEntries={["/tax/vat-return"]}>
        <VatReturnPage />
      </MemoryRouter>,
    );
    const cells = await screen.findAllByText(periodKey);
    const row = cells[0].closest("tr")!;
    fireEvent.click(row.querySelector("button")!);
  };

  it("لو endpoint المطابقة وقع، الشاشة ما تقعش وأزرار التنزيل تفضل موجودة", async () => {
    // عيب حقيقي كان بيوقّع الصفحة كلها: استجابة ناقصة أو فاشلة من /eta-check/
    // كانت تخلي لوحة المطابقة ترمي، فتختفي أزرار التنزيل معها.
    vi.mocked(apiGet).mockImplementation(async (path: string) => {
      if (path.includes("/eta-check/")) throw new Error("تعذّر حساب المطابقة");
      if (path.includes("/tax/vat-returns/preview/")) {
        return { output_tax: "0", input_tax: "0", net_payable: "0", source: {} } as never;
      }
      if (path.includes("/tax/vat-returns/")) return [draft, submitted] as never;
      if (path.includes("/treasury/accounts/")) {
        return [{ id: 2, name: "خزينة الضريبة", current_balance: "100000.00" }] as never;
      }
      return [] as never;
    });
    await openReturn("2026-11");
    expect(await screen.findByRole("button", { name: "تنزيل شيت المبيعات" })).toBeInTheDocument();
    // الرسالة تمرّ على humanizeError، فنفحص صندوق الخطأ نفسه لا نصه.
    expect(document.querySelector(".error-box")).not.toBeNull();
  }, 30000);

  it("لا تقدّم الإقرار عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    await openReturn("2026-11");
    fireEvent.click(await screen.findByRole("button", { name: "تقديم الإقرار" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPostNoBody).not.toHaveBeenCalled();
  }, 30000);

  it("تقدّم الإقرار بعد التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    await openReturn("2026-11");
    fireEvent.click(await screen.findByRole("button", { name: "تقديم الإقرار" }));
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/tax/vat-returns/5/submit/"),
    );
  }, 30000);

  it("لا تسوّي الإقرار المقدَّم عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    await openReturn("2026-10");
    fireEvent.change(await treasurySelect(), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "تسوية الإقرار" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPost).not.toHaveBeenCalled();
  }, 30000);

  it("تسوّي الإقرار المقدَّم بعد التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    await openReturn("2026-10");
    fireEvent.change(await treasurySelect(), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "تسوية الإقرار" }));
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/tax/vat-returns/6/settle/", expect.objectContaining({ treasury_account: 2 })),
    );
  }, 30000);
  it("يطلب استرداد الرصيد الدائن فقط بعد تأكيد المحاسب", async () => {
    vi.mocked(apiGet).mockImplementation(async (path) => path.includes("/tax/vat-returns/")
      ? [{ ...submitted, net_payable: "-140.00" }]
      : [{ id: 2, name: "خزينة الضريبة", current_balance: "100000.00" }]);
    vi.mocked(window.confirm).mockReturnValue(true);
    await openReturn("2026-10");
    fireEvent.change(await treasurySelect(), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "استرداد الرصيد الدائن" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith(
      "/tax/vat-returns/6/settle/", expect.objectContaining({ treasury_account: 2, allow_credit_refund: true }),
    ));
  });

  it("يقفل الإقرار مقابل الرصيد الدائن بسبب مكتوب ومن غير خزينة", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    vi.mocked(apiPost).mockResolvedValue({ ...submitted, status: "OFFSET", offset_reason: "عكس الفاتورة" });
    await openReturn("2026-10");
    const button = screen.getByRole("button", { name: "إقفال مقابل الرصيد الدائن" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("سبب الإقفال"), { target: { value: "عكس الفاتورة" } });
    fireEvent.click(button);
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith("/tax/vat-returns/6/offset/", { reason: "عكس الفاتورة" }));
    expect(await screen.findByText(/سبب الإقفال: عكس الفاتورة/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "تسوية الإقرار" })).toBeNull();
  });
});
