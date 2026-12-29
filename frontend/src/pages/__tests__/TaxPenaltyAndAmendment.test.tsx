// شاشتا الضرائب الجديدتان (هـ١٢ سياسة الغرامة · هـ١٣ الإقرار المعدّل):
// تركيبهما بلا كسر، والحقول الأساسية موجودة، والحفظ/الإصدار بينادي المسار
// الصحيح. الفحص هنا تركيبي (jsdom) — اللقطات البصرية في فحص الشاشات بالـCI.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { FilingPenaltyPolicyCard } from "../tax/FilingPenaltyPolicy";
import { VatAmendmentPanel } from "../tax/VatAmendmentPanel";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  put: vi.fn(),
  post: vi.fn(),
}));

vi.mock("../../auth", () => ({ useAuth: () => ({ user: { company: 42 } }) }));
vi.mock("../../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api")>()),
  apiGet: mocks.get,
  apiPut: mocks.put,
  apiPost: mocks.post,
}));

const CHART = [
  { id: 7, code: "6350", name_ar: "غرامات تأخير" },
  { id: 8, code: "2240", name_ar: "غرامات مستحقة للمصلحة" },
];

describe("سياسة غرامة تأخير الإقرار", () => {
  it("تحمّل السياسة وتعرض القيم والحسابات", async () => {
    mocks.get.mockImplementation((path: string) =>
      Promise.resolve(path.includes("vat-filing-penalty-policy")
        ? { fixed_amount: "500.00", percent_per_month: "2.000", expense_account: 7, payable_account: 8 }
        : CHART),
    );
    render(<FilingPenaltyPolicyCard canManage />);
    await waitFor(() => expect(screen.getByText("غرامة تأخير تقديم الإقرار")).toBeTruthy());
    await waitFor(() => expect(screen.getByDisplayValue("500.00")).toBeTruthy());
    expect((screen.getByDisplayValue("2.000") as HTMLInputElement).value).toBe("2.000");
    expect(screen.getAllByText("6350 — غرامات تأخير").length).toBeGreaterThan(0);
  });

  it("الحفظ يبعت القيم لمسار السياسة", async () => {
    mocks.get.mockImplementation((path: string) =>
      Promise.resolve(path.includes("vat-filing-penalty-policy") ? { fixed_amount: "0", percent_per_month: "0" } : CHART),
    );
    mocks.put.mockResolvedValue({ fixed_amount: "750.00", percent_per_month: "1.500", expense_account: 7, payable_account: 8 });
    render(<FilingPenaltyPolicyCard canManage />);
    const fixed = await waitFor(() => screen.getAllByRole("spinbutton")[0]);
    fireEvent.change(fixed, { target: { value: "750" } });
    fireEvent.click(screen.getByText("حفظ السياسة"));
    await waitFor(() => expect(mocks.put).toHaveBeenCalledWith("/tax/vat-filing-penalty-policy/", expect.anything()));
    expect(mocks.put.mock.calls[0][1].fixed_amount).toBe("750");
  });

  it("بلا صلاحية إدارة الحقول معطّلة", async () => {
    mocks.get.mockResolvedValue([]);
    render(<FilingPenaltyPolicyCard canManage={false} />);
    await waitFor(() => expect(screen.getByText("حفظ السياسة")).toBeTruthy());
    expect((screen.getByRole("button", { name: "حفظ السياسة" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("الإقرار المعدّل", () => {
  it("يعرض التعديلات السابقة", async () => {
    mocks.get.mockImplementation((path: string) =>
      Promise.resolve(
        path.includes("amendments")
          ? [
              {
                id: 1,
                period_key: "2026-11",
                reason: "فاتورة ناقصة",
                declared_net_payable: "1000.00",
                corrected_net_payable: "1300.00",
                difference: "300.00",
                difference_account_name: "فروقات تسوية ضريبية",
                created_at: "2026-12-29T10:00:00+02:00",
              },
            ]
          : CHART,
      ),
    );
    render(
      <VatAmendmentPanel vatReturnId={5} periodKey="2026-11" netPayable="1000.00" canManage />,
    );
    await waitFor(() => expect(screen.getByText("فاتورة ناقصة")).toBeTruthy());
    expect(screen.getByText("فروقات تسوية ضريبية")).toBeTruthy();
  });

  it("السبب إلزامي قبل الإرسال", async () => {
    mocks.get.mockResolvedValue(CHART);
    render(<VatAmendmentPanel vatReturnId={5} periodKey="2026-11" netPayable="1000.00" canManage />);
    fireEvent.click(await waitFor(() => screen.getByText("إصدار الإقرار المعدّل")));
    await waitFor(() => expect(screen.getByText(/سبب التعديل مطلوب/)).toBeTruthy());
    expect(mocks.post).not.toHaveBeenCalled();
  });
});
