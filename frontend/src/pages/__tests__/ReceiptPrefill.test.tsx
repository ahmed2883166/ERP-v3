// تعبئة مسبقة من شاشة الفاتورة: زر «تسجيل شيك/دفعة» يفتح إيصال العميل
// بالعميل والفاتورة والمبلغ المتبقي — نفس النموذج ونفس مسار الحفظ.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
  hasAnyPerm: () => true,
}));

import { apiGet } from "../../api";
import CustomerReceiptsPage from "../CustomerReceipts";

const INVOICE = {
  id: 7,
  number: "INV-0007",
  invoice_date: "2026-12-22",
  total: 1140,
  remaining_amount: 456,
  payment_status: "PARTIAL",
  status: "POSTED",
  customer: 3,
};

const mockedGet = vi.mocked(apiGet);

beforeEach(() => {
  mockedGet.mockReset();
  mockedGet.mockImplementation((path: string) => {
    if (path.startsWith("/partners/customers")) return Promise.resolve([{ id: 3, name: "شركة النور" }] as never);
    if (path.startsWith("/core/branches")) return Promise.resolve([{ id: 1, name: "الفرع الرئيسي" }] as never);
    if (path.startsWith("/treasury/accounts")) return Promise.resolve([{ id: 9, name: "الخزينة الرئيسية", kind: "CASH" }] as never);
    if (path.startsWith("/currency/list"))
      return Promise.resolve({ base_currency: { id: 1, code: "EGP" }, currencies: [] } as never);
    if (path.startsWith("/retail/invoices/")) return Promise.resolve([INVOICE] as never);
    return Promise.resolve([] as never);
  });
});

function renderAt(url: string) {
  // الشاشة تقرأ البارامترز من window.location (زي باقي الشاشات)، فالرابط
  // يُضبط على الـhistory قبل الرسم — MemoryRouter وحده ما بيغيّرش العنوان.
  window.history.replaceState({}, "", url);
  return render(
    <MemoryRouter initialEntries={[url.split("?")[0]]}>
      <CustomerReceiptsPage />
    </MemoryRouter>,
  );
}

/** خانة العميل نفسها — قايمة الخيارات عليها aria-label فيه نفس الاسم. */
function customerField(): HTMLElement {
  const field = screen
    .getAllByLabelText(/العميل/)
    .find((element) => element.getAttribute("role") === "combobox");
  if (!field) throw new Error("خانة العميل مش موجودة");
  return field as HTMLElement;
}

describe("إيصال العميل من شاشة الفاتورة", () => {
  it("يبدأ بالعميل والفاتورة والمبلغ المتبقي معبّين", async () => {
    renderAt("/retail/receipts/new?customer=3&invoice=7&amount=456");

    // العميل جاي من الرابط — نستنى قيمته توصل للخانة (منتقي بحث الآن).
    await waitFor(() =>
      expect(customerField().getAttribute("data-value")).toBe("3"),
    );
    // والاسم المختار ظاهر جوه الخانة نفسها (مش مخبي في الحالة).
    expect((customerField() as HTMLInputElement).value).toBe("شركة النور");

    // المبلغ الكلي معبّى بالمتبقي.
    const amount = screen.getByLabelText(/المبلغ \*/) as HTMLInputElement;
    expect(amount.value).toBe("456");

    // سطر تخصيص الفاتورة نفسه مختار وبمبلغ 456 — بلا ما المستخدم يدوس.
    const row = (await screen.findByText("INV-0007")).closest("tr") as HTMLElement;
    expect(within(row).getByRole("checkbox")).toBeChecked();
    const allocated = within(row).getAllByRole("spinbutton") as HTMLInputElement[];
    expect(allocated[0].value).toBe("456");
  });

  it("بلا بارامترز: النموذج فاضي زي الأول", async () => {
    renderAt("/retail/receipts/new");
    await waitFor(() => expect(customerField()).toBeTruthy());
    expect(customerField().getAttribute("data-value")).toBe("");
    const amount = screen.getByLabelText(/المبلغ \*/) as HTMLInputElement;
    expect(amount.value).toBe("");
  });
});
