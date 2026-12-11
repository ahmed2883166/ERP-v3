// S6-01: ترحيل فروق إعادة تقييم الفواتير وعكسها يحتاجان تأكيدًا يُظهر الأثر،
// والمعاينة تُقرأ من نقطة القراءة قبل الترحيل.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn() };
});

import { apiGet, apiPost } from "../../api";
import { InvoiceFxRevaluationPanel } from "../currency/InvoiceFxRevaluationPanel";

const preview = {
  currency: "USD",
  rate: "50.000000",
  as_of_date: "2026-12-11",
  invoices_with_difference: 2,
  total_difference: "1750.00",
  details: [
    {
      invoice_kind: "SALES",
      invoice_id: 1,
      invoice_number: "INV-1",
      partner_name: "عميل",
      remaining_fc: "100",
      carrying_base: "4800",
      target_base: "5000",
      cumulative_difference: "0",
      difference: "200",
    },
  ],
};

describe("InvoiceFxRevaluationPanel — تأكيد الترحيل والعكس", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/currency/invoice-revaluation/")) return Promise.resolve(preview);
      if (path.includes("/currency/invoice-revaluations/")) {
        return Promise.resolve([
          { id: 8, invoice_kind: "SALES", invoice_number: "INV-1", as_of_date: "2026-12-11", difference: "200", cumulative_difference: "200", journal_number: "JE-9", status: "POSTED" },
        ]);
      }
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({ posted: 2, preview });
    vi.spyOn(window, "confirm").mockReset();
  });

  const chooseCurrency = async () => {
    render(<InvoiceFxRevaluationPanel currencies={[{ code: "USD", name_ar: "دولار" }]} canManage />);
    fireEvent.change(await screen.findByRole("combobox"), { target: { value: "USD" } });
  };

  it("لا ترحّل عند إلغاء التأكيد ورسالة التأكيد تذكر عدد الفواتير والفرق", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    await chooseCurrency();
    fireEvent.click(screen.getByRole("button", { name: "ترحيل فروق الفواتير" }));
    await waitFor(() => expect(window.confirm).toHaveBeenCalled());
    expect(apiPost).not.toHaveBeenCalled();
    const message = vi.mocked(window.confirm).mock.calls[0][0] as string;
    expect(message).toContain("2");
    expect(message).toContain("1,750.00");
  }, 30000);

  it("ترحّل بعد التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    await chooseCurrency();
    fireEvent.click(screen.getByRole("button", { name: "ترحيل فروق الفواتير" }));
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/currency/invoice-revaluation/", expect.objectContaining({ currency: "USD" })),
    );
  }, 30000);

  it("لا تعكس صف إعادة التقييم عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    await chooseCurrency();
    fireEvent.click(screen.getByRole("button", { name: "السجل" }));
    fireEvent.click(await screen.findByRole("button", { name: "عكس" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPost).not.toHaveBeenCalled();
  }, 30000);
});
