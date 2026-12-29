import { beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
    apiPut: vi.fn(),
    apiDelete: vi.fn(),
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

import { apiGet, apiPut } from "../../api";
import SalesInvoiceDetail from "../InvoiceDetail";
import SalesReturnDetail from "../SalesReturnDetail";
import CustomerReceiptDetail from "../CustomerReceiptDetail";
import SupplierPaymentDetail from "../SupplierPaymentDetail";
import InvoicesPage from "../Invoices";

const mockedGet = vi.mocked(apiGet);
const mockedPut = vi.mocked(apiPut);

const draftInvoice = {
  id: 7,
  number: "INV-0007",
  invoice_date: "2026-12-22",
  due_date: "2027-01-05",
  status: "DRAFT",
  payment_method: "CREDIT",
  customer: 5,
  customer_name: "شركة النور",
  branch: 1,
  branch_name: "الفرع الرئيسي",
  subtotal: 1000,
  discount_total: 0,
  tax_total: 140,
  total: 1140,
  paid_amount: 0,
  returned_amount: 0,
  remaining_amount: 1140,
  payment_status: "UNPAID",
  notes: "ملاحظة على الفاتورة",
  lines: [
    {
      id: 1,
      product: 11,
      product_name: "أسمنت بورتلاندي",
      unit: 3,
      unit_name: "شيكارة",
      quantity: 10,
      unit_price: 100,
      tax_rate: 14,
      discount_amount: 0,
      line_total: 1140,
    },
  ],
  allocations: [],
};

function route(path: string, element: React.ReactNode, entries: string[]) {
  return render(
    <MemoryRouter initialEntries={entries}>
      <Routes>
        <Route path={path} element={element} />
        <Route path="*" element={<div>وجهة أخرى</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockedGet.mockReset();
  mockedPut.mockReset();
  mockedPut.mockResolvedValue({} as never);
  mockedGet.mockImplementation((path: string) => {
    if (path.startsWith("/retail/invoices/7/history")) return Promise.resolve([] as never);
    if (path.startsWith("/retail/returns/9/history")) return Promise.resolve([] as never);
    if (path.startsWith("/retail/customer-receipts/5/history")) return Promise.resolve([] as never);
    if (path.startsWith("/purchasing/payments/4/history")) return Promise.resolve([] as never);
    if (path.startsWith("/attachments/files")) return Promise.resolve([] as never);
    if (path.startsWith("/retail/invoices/7/")) return Promise.resolve(draftInvoice as never);
    if (path.startsWith("/retail/returns/9/")) {
      return Promise.resolve({
        id: 9,
        number: "SR-0009",
        return_date: "2026-12-21",
        status: "POSTED",
        customer_name: "شركة النور",
        branch_name: "الفرع الرئيسي",
        sales_invoice: 7,
        subtotal: 200,
        discount_total: 0,
        tax_total: 28,
        total: 228,
        journal_number: "JV-0100",
        lines: [
          {
            id: 3,
            product: 11,
            product_name: "أسمنت بورتلاندي",
            quantity: 2,
            unit_price: 100,
            tax_rate: 14,
            discount_amount: 0,
            line_total: 228,
          },
        ],
      } as never);
    }
    if (path.startsWith("/retail/customer-receipts/5/")) {
      return Promise.resolve({
        id: 5,
        number: "REC-0005",
        receipt_date: "2026-12-22",
        amount: 500,
        customer_name: "شركة النور",
        branch_name: "الفرع الرئيسي",
        treasury_account_name: "الصندوق",
        status: "POSTED",
        journal_number: "JV-0101",
        allocations: [
          { id: 1, invoice: 7, invoice_number: "INV-0007", amount: 500, invoice_payment_status: "PARTIAL" },
        ],
      } as never);
    }
    if (path.startsWith("/purchasing/payments/4/")) {
      return Promise.resolve({
        id: 4,
        number: "PAY-0004",
        payment_date: "2026-12-22",
        amount: 300,
        supplier_name: "مورد الأسمنت",
        branch_name: "الفرع الرئيسي",
        treasury_name: "البنك",
        status: "DRAFT",
        allocations: [],
      } as never);
    }
    return Promise.resolve([] as never);
  });
});

describe("وضع عرض المستندات", () => {
  /** هيد المستند: زر أساسي واحد ظاهر والباقي في «…» — نفتحها قبل قراءة إجراءاتها. */
  const openHeaderMenu = async () => {
    fireEvent.click(await screen.findByTitle("إجراءات أخرى"));
  };

  it("فاتورة بيع مسودة: بيانات وبنود وإجماليات ورابط تعديل وقيد", async () => {
    route("/retail/invoices/:id", <SalesInvoiceDetail />, ["/retail/invoices/7"]);

    expect(await screen.findByText("شركة النور")).toBeInTheDocument();
    expect(screen.getByText("أسمنت بورتلاندي")).toBeInTheDocument();
    // الوحدة والضريبة في سطر تفاصيل تحت اسم الصنف (لا عمود زائد).
    expect(screen.getByText(/الوحدة: شيكارة/)).toBeInTheDocument();
    expect(screen.getByText("ملاحظة على الفاتورة")).toBeInTheDocument();
    // الإجمالي والمتبقي ظاهران.
    expect(screen.getAllByText("1,140.00").length).toBeGreaterThan(0);
    // المسودة قابلة للتعديل، والمرحّلة لا تُعرض لها أزرار العكس.
    await openHeaderMenu();
    const edit = screen.getByRole("link", { name: "تعديل" });
    expect(edit).toHaveAttribute("href", "/retail/invoices/7/edit");
    expect(screen.queryByRole("button", { name: "عكس بقيد" })).toBeNull();
  });

  it("فاتورة بيع مرحّلة: لا تعديل، وعكس بقيد مع سبب واضح", async () => {
    mockedGet.mockImplementation((path: string) => {
      if (path.includes("/history")) return Promise.resolve([] as never);
      if (path.startsWith("/attachments")) return Promise.resolve([] as never);
      // كارت القيد المشترك يقرأ قيود المصدر من شاشة اليومية.
      if (path.startsWith("/accounting/journals")) return Promise.resolve([] as never);
      return Promise.resolve({ ...draftInvoice, status: "POSTED", journal_number: "JV-0007" } as never);
    });

    route("/retail/invoices/:id", <SalesInvoiceDetail />, ["/retail/invoices/7"]);

    await screen.findByText(/الفاتورة مرحّلة: لا تُعدَّل بعد الترحيل/);
    await openHeaderMenu();
    expect(await screen.findByRole("button", { name: "عكس بقيد" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "تعديل" })).toBeNull();
    expect(
      screen.getByText(/الفاتورة مرحّلة: لا تُعدَّل بعد الترحيل/),
    ).toBeInTheDocument();
    // القيد في تاب «القيود المحاسبية»: كارت القيد المشترك يقرأه بمصدره.
    fireEvent.click(screen.getByRole("tab", { name: "القيود المحاسبية" }));
    // الـmock هنا لا يرجّع قيدًا، فالكارت يقولها صريحًا بدل ما يعرض رقمًا وهميًا.
    expect(await screen.findByText(/لا يوجد قيد محاسبي بعد/)).toBeInTheDocument();
  });

  it("فاتورة مرحّلة عليها متبقٍّ: زر «تسجيل شيك/دفعة» يفتح إيصال العميل معبّى", async () => {
    mockedGet.mockImplementation((path: string) => {
      if (path.includes("/history")) return Promise.resolve([] as never);
      if (path.startsWith("/attachments")) return Promise.resolve([] as never);
      if (path.startsWith("/accounting/journals")) return Promise.resolve([] as never);
      return Promise.resolve({
        ...draftInvoice,
        status: "POSTED",
        journal_number: "JV-0007",
        remaining_amount: 456,
        customer: 3,
      } as never);
    });

    route("/retail/invoices/:id", <SalesInvoiceDetail />, ["/retail/invoices/7"]);

    const pay = await screen.findByRole("link", { name: "تسجيل شيك/دفعة" });
    expect(pay).toHaveAttribute(
      "href",
      "/retail/receipts/new?customer=3&invoice=7&amount=456",
    );
  });

  it("زر السداد ما يظهرش على مسودة ولا على فاتورة مسددة بالكامل", async () => {
    route("/retail/invoices/:id", <SalesInvoiceDetail />, ["/retail/invoices/7"]);
    await openHeaderMenu();
    expect(await screen.findByRole("link", { name: "تعديل" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "تسجيل شيك/دفعة" })).toBeNull();
    cleanup();

    mockedGet.mockImplementation((path: string) => {
      if (path.includes("/history")) return Promise.resolve([] as never);
      if (path.startsWith("/attachments")) return Promise.resolve([] as never);
      if (path.startsWith("/accounting/journals")) return Promise.resolve([] as never);
      return Promise.resolve({
        ...draftInvoice,
        status: "POSTED",
        remaining_amount: 0,
        payment_status: "PAID",
      } as never);
    });
    route("/retail/invoices/:id", <SalesInvoiceDetail />, ["/retail/invoices/7"]);
    await openHeaderMenu();
    expect(await screen.findByRole("button", { name: "عكس بقيد" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "تسجيل شيك/دفعة" })).toBeNull();
  });

  it("مرتجع بيع: بنود وإجماليات ورابط القيد", async () => {
    route("/retail/returns/:id", <SalesReturnDetail />, ["/retail/returns/9"]);

    expect((await screen.findAllByText("SR-0009")).length).toBeGreaterThan(0);
    expect(screen.getByText("أسمنت بورتلاندي")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "JV-0100" })).toHaveAttribute(
      "href",
      "/accounting/journals?search=JV-0100",
    );
    // «عكس بقيد» جوه «…» في هيد المستند (زر أساسي واحد ظاهر).
    await openHeaderMenu();
    expect(screen.getByRole("button", { name: "عكس بقيد" })).toBeInTheDocument();
  });

  it("إيصال عميل: المبلغ والفواتير المسددة وقيد التحصيل", async () => {
    route("/retail/receipts/:id", <CustomerReceiptDetail />, ["/retail/receipts/5"]);

    expect((await screen.findAllByText("REC-0005")).length).toBeGreaterThan(0);
    expect(screen.getByText("شركة النور")).toBeInTheDocument();
    const invoice = screen.getByRole("link", { name: "INV-0007" });
    expect(invoice).toHaveAttribute("href", "/retail/invoices/7");
    expect(screen.getByRole("link", { name: "JV-0101" })).toBeInTheDocument();
  });

  it("دفعة مورّد مسودة: ترحيل متاح ولا عكس", async () => {
    route("/purchasing/payments/:id", <SupplierPaymentDetail />, ["/purchasing/payments/4"]);

    expect((await screen.findAllByText("PAY-0004")).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "ترحيل" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "عكس بقيد" })).toBeNull();
    expect(screen.getByText(/مسودة: لا حركة خزينة ولا قيد/)).toBeInTheDocument();
  });

  it("تعديل مسودة فاتورة بيع: القيم تُحمَّل والحفظ يرسل PUT", async () => {
    mockedGet.mockImplementation((path: string) => {
      if (path.startsWith("/retail/invoices/7/")) return Promise.resolve(draftInvoice as never);
      if (path.startsWith("/partners/customers")) {
        return Promise.resolve([{ id: 5, name: "شركة النور", discount_percent: 0, discount_fixed: 0 }] as never);
      }
      if (path.startsWith("/retail/products")) {
        return Promise.resolve([
          { id: 11, name: "أسمنت بورتلاندي", sale_price: "100", tax_rate: "14", is_service: false },
        ] as never);
      }
      if (path.startsWith("/core/branches")) return Promise.resolve([{ id: 1, name: "الفرع الرئيسي" }] as never);
      if (path.startsWith("/core/companies")) {
        return Promise.resolve({ sales_invoice_approval_required: false } as never);
      }
      if (path.startsWith("/retail/product-units")) return Promise.resolve([] as never);
      return Promise.resolve([] as never);
    });

    render(
      <MemoryRouter initialEntries={["/retail/invoices/7/edit"]}>
        <Routes>
          <Route path="/retail/invoices/:id/edit" element={<InvoicesPage />} />
          <Route path="/retail/invoices/:id" element={<div>صفحة العرض</div>} />
        </Routes>
      </MemoryRouter>,
    );

    // رقم الفاتورة وقيمتها في الفورم المحمّل.
    const numberInput = await screen.findByDisplayValue("INV-0007");
    expect(numberInput).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "تعديل مسودة فاتورة بيع" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "حفظ التعديل" }));

    await waitFor(() => expect(mockedPut).toHaveBeenCalledTimes(1));
    const [path, body] = mockedPut.mock.calls[0];
    expect(path).toBe("/retail/invoices/7/");
    const payload = body as { lines: { product: number; quantity: number }[] };
    expect(payload.lines[0].product).toBe(11);
    expect(payload.lines[0].quantity).toBe(10);
    // بعد الحفظ نرجع لصفحة عرض الفاتورة نفسها.
    expect(await screen.findByText("صفحة العرض")).toBeInTheDocument();
  });
});
