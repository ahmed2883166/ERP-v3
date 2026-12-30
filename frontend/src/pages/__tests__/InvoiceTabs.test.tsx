// تابات شاشة الفاتورة (بيع/شراء) زي أودو: ترويسة ٦ حقول، ثم «البنود»
// (مفتوح) · «بيانات إضافية» · «القيود المحاسبية».
//
// الفحص هنا بنيوي عن قصد: أي حقل كان في الشاشة لازم يفضل موجود (في تاب)،
// والترويسة ما تزيدش عن الستة المتفق عليها.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPut: vi.fn(),
  };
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
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: () => true,
  }),
}));

import { apiGet } from "../../api";
import InvoicesPage from "../Invoices";
import PurchaseInvoicesPage from "../PurchaseInvoices";

const product = {
  id: 11,
  name: "أسمنت بورتلاندي",
  sku: "SKU-11",
  unit: 1,
  unit_name: "شيكارة",
  sale_price: "150",
  purchase_price: "120",
  tax_rate: "14",
  tracking_mode: null,
};

const mockedGet = vi.mocked(apiGet);

beforeEach(() => {
  mockedGet.mockReset();
  mockedGet.mockImplementation((path: string) => {
    if (path.startsWith("/retail/invoices/next-number")) return Promise.resolve({ next_number: "INV-00003" } as never);
    if (path.startsWith("/partners/customers")) return Promise.resolve([{ id: 1, name: "عميل تجريبي" }] as never);
    if (path.startsWith("/partners/suppliers")) return Promise.resolve([{ id: 5, name: "مورد الأسمنت" }] as never);
    if (path.startsWith("/partners/payment-terms")) return Promise.resolve([{ id: 1, name: "٣٠ يوم", days: 30 }] as never);
    if (path.startsWith("/retail/products")) return Promise.resolve([product] as never);
    if (path.startsWith("/retail/product-units")) return Promise.resolve([] as never);
    if (path.startsWith("/core/branches")) return Promise.resolve([{ id: 1, name: "الفرع الرئيسي" }] as never);
    if (path.startsWith("/currency/list")) {
      return Promise.resolve({ base_currency: { id: 1, code: "EGP", name_ar: "جنيه" }, currencies: [] } as never);
    }
    return Promise.resolve([] as never);
  });
});

/** تسميات الحقول داخل شبكة الترويسة وحدها. */
function headerLabels(selector: string): string[] {
  const grid = document.querySelector(selector);
  if (!grid) throw new Error(`لم تُوجد شبكة ${selector}`);
  return Array.from(grid.querySelectorAll(".field > span"))
    .map((node) => (node.textContent ?? "").trim())
    .filter(Boolean);
}

function panel(id: string): HTMLElement {
  const node = document.getElementById(id);
  if (!node) throw new Error(`لم تُوجد لوحة ${id}`);
  return node;
}

describe("تابات فاتورة البيع", () => {
  function setup() {
    render(
      <MemoryRouter initialEntries={["/retail/invoices/new"]}>
        <InvoicesPage />
      </MemoryRouter>,
    );
  }

  it("الترويسة ستة حقول بس: العميل والفرع والتاريخ وطريقة الدفع والاستحقاق والرقم", async () => {
    setup();
    expect(await screen.findByText("بيانات الفاتورة")).toBeInTheDocument();
    expect(headerLabels(".invoice-fields-grid--six")).toEqual([
      "رقم الفاتورة",
      "تاريخ الفاتورة",
      "تاريخ الاستحقاق",
      "العميل",
      "الفرع",
      "طريقة الدفع",
    ]);
  });

  it("لا يُفقد حقل: العملة والخزينة ومركز التكلفة والمندوب في «بيانات إضافية»", async () => {
    setup();
    await screen.findByText("بيانات الفاتورة");
    const extra = panel("sales-invoice-panel-extra");
    for (const label of ["العملة", "حساب الخزينة / البنك", "مركز التكلفة", "البائع", "مخزن الصرف"]) {
      expect(extra.textContent).toContain(label);
    }
    // مرجع أمر الشراء والملاحظات والشروط موجودة في القسم المطوي داخل التاب.
    for (const label of ["مرجع أمر الشراء", "ملاحظات", "الشروط"]) {
      expect(extra.textContent).toContain(label);
    }
  });

  it("«البنود» مفتوح افتراضيًا، والتنقل بين التابات يبدّل المختار", async () => {
    setup();
    await screen.findByText("بيانات الفاتورة");
    const lines = screen.getByRole("tab", { name: "البنود" });
    expect(lines).toHaveAttribute("aria-selected", "true");
    fireEvent.click(screen.getByRole("tab", { name: "بيانات إضافية" }));
    expect(screen.getByRole("tab", { name: "بيانات إضافية" })).toHaveAttribute("aria-selected", "true");
    expect(lines).toHaveAttribute("aria-selected", "false");
  });

  it("تاب القيود المحاسبية: مسودة جديدة بلا قيد — والسبب مكتوب", async () => {
    setup();
    await screen.findByText("بيانات الفاتورة");
    fireEvent.click(screen.getByRole("tab", { name: "القيود المحاسبية" }));
    const journal = panel("sales-invoice-panel-journal");
    await waitFor(() => expect(journal.textContent).toContain("لا يوجد قيد"));
  });
});

describe("تابات فاتورة الشراء", () => {
  function setup() {
    render(
      <MemoryRouter initialEntries={["/purchasing/invoices/new"]}>
        <PurchaseInvoicesPage />
      </MemoryRouter>,
    );
  }

  it("الترويسة سبعة حقول: الرقم ورقم فاتورة المورّد والمورد والفرع والتاريخ والاستحقاق والدفع", async () => {
    // «رقم فاتورة المورّد» في الترويسة لا في «بيانات إضافية»: شيت مشتريات
    // إقرار القيمة المضافة يطلب رقم فاتورة المورّد نفسه، ورقم البرنامج (PI-…)
    // لا يعرفه المورّد ولا المصلحة. الترتيب هنا يحمي مكانه بين الرقم والمورد.
    setup();
    expect(await screen.findByText("بيانات الفاتورة")).toBeInTheDocument();
    expect(headerLabels(".invoice-fields-grid--six")).toEqual([
      "رقم الفاتورة",
      "رقم فاتورة المورّد",
      "المورد *",
      "الفرع *",
      "التاريخ *",
      "تاريخ الاستحقاق",
      "طريقة الدفع",
    ]);
  });

  it("أمر الشراء وإذن الاستلام مع البنود، والعملة وخصم المنبع وقائمة الأسعار في «بيانات إضافية»", async () => {
    setup();
    await screen.findByText("بيانات الفاتورة");
    const lines = panel("purchase-invoice-panel-lines");
    expect(lines.textContent).toContain("أمر الشراء");
    expect(lines.textContent).toContain("إذن استلام بضاعة");
    const extra = panel("purchase-invoice-panel-extra");
    for (const label of ["العملة", "خصم المنبع", "قائمة أسعار الشراء", "مخزن الاستلام", "ملاحظات"]) {
      expect(extra.textContent).toContain(label);
    }
  });

  it("تاب القيود المحاسبية موجود بثلاثة تابات", async () => {
    setup();
    await screen.findByText("بيانات الفاتورة");
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "البنود",
      "بيانات إضافية",
      "القيود المحاسبية",
    ]);
  });
});
