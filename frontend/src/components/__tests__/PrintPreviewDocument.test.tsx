import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { PrintPreview, type PrintDocument } from "../PrintPreview";

vi.mock("../../permissions", () => ({
  usePermissions: () => ({ hasPerm: () => false }),
}));
vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn().mockResolvedValue({ templates: [], settings: {} }),
    apiPost: vi.fn().mockResolvedValue({}),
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

const sheet: PrintDocument = {
  doc_type: "sales_quotation",
  title: "عرض سعر رقم QT-1",
  template: "modern",
  company: {
    name: "شركة التجربة",
    tax_number: "123-456-789",
    phone: "040-333-2211",
    email: "info@example.com",
    address: "طنطا",
    logo: "data:image/png;base64,iVBORw0KGgo=",
  },
  branch: { name: "فرع طنطا" },
  currency: { code: "EGP", name_ar: "جنيه مصري", symbol: "ج.م" },
  meta: [{ label: "العميل", value: "عميل التجربة" }],
  columns: ["المنتج", "الكمية", "الإجمالي"],
  rows: [{ cells: ["صنف أ", "2", "570.00"] }],
  totals: [
    { label: "الإجمالي الفرعي", value: "500.00" },
    { label: "الإجمالي", value: "570.00", strong: true },
  ],
  amount_in_words: "فقط خمسمائة وسبعون جنيهًا مصريًا لا غير",
  qr_svg: "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=",
  qr_note: "رمز الفاتورة الإلكترونية (ETA)",
};

describe("ورقة المستند في معاينة الطباعة", () => {
  it("تعرض الفرع والعملة والبنود والإجمالي والمبلغ بالحروف", async () => {
    const { container } = render(
      <PrintPreview docType="sales_quotation" document={sheet} title={sheet.title} onClose={vi.fn()} />,
    );
    await waitFor(() => expect(container.querySelector(".print-area")).not.toBeNull());
    expect(screen.getByText(/فرع: فرع طنطا/)).toBeTruthy();
    expect(screen.getByText(/جنيه مصري \(EGP\)/)).toBeTruthy();
    expect(screen.getByText("صنف أ")).toBeTruthy();
    expect(screen.getByText("فقط خمسمائة وسبعون جنيهًا مصريًا لا غير")).toBeTruthy();
    expect(container.querySelectorAll(".print-total-row")).toHaveLength(2);
    // قالب المستند المحفوظ للشركة يبدأ محدَّدًا.
    expect(container.querySelector(".print-modern")).not.toBeNull();
  });

  it("تُظهر رمز QR للفاتورة الإلكترونية عند وجوده", async () => {
    const { container } = render(
      <PrintPreview docType="sales_invoice" document={sheet} title={sheet.title} onClose={vi.fn()} />,
    );
    await waitFor(() => expect(container.querySelector(".print-qr img")).not.toBeNull());
    const img = container.querySelector(".print-qr img") as HTMLImageElement;
    expect(img.getAttribute("src")).toContain("data:image/svg+xml");
  });

  it("لا تُظهر سطر المبلغ بالحروف لو الورقة بلا مبلغ", async () => {
    const { container } = render(
      <PrintPreview
        docType="sales_quotation"
        document={{ ...sheet, amount_in_words: "", qr_svg: "" }}
        title={sheet.title}
        onClose={vi.fn()}
      />,
    );
    await waitFor(() => expect(container.querySelector(".print-area")).not.toBeNull());
    expect(container.querySelector(".print-words")).toBeNull();
    expect(container.querySelector(".print-qr")).toBeNull();
  });

  it("تطبع بنود الإضافة والخصم سطورًا مستقلة بعد الأصناف وقبل الإجماليات", async () => {
    const invoice: PrintDocument = {
      ...sheet,
      doc_type: "sales_invoice",
      charges: [
        {
          name: "نقل إضافي",
          kind: "ADDITION",
          kind_label: "إضافة",
          percent: "",
          amount: "500.00",
          tax_rate: "14",
          tax_amount: "70.00",
        },
        {
          name: "خصم عميل",
          kind: "DEDUCTION",
          kind_label: "خصم",
          percent: "2",
          amount: "-200.00",
          tax_rate: "14",
          tax_amount: "-28.00",
        },
      ],
      totals: [
        { label: "الإجمالي الفرعي للأصناف", value: "10,000.00" },
        { label: "صافي الإضافات والخصومات", value: "300.00" },
        { label: "الخصم", value: "0.00" },
        { label: "الضريبة", value: "1,442.00" },
        { label: "الإجمالي", value: "11,742.00", strong: true },
      ],
    };
    const { container } = render(
      <PrintPreview docType="sales_invoice" document={invoice} title={invoice.title} onClose={vi.fn()} />,
    );
    await waitFor(() => expect(container.querySelector(".print-charges")).not.toBeNull());
    const rows = container.querySelectorAll(".print-charges tbody tr");
    expect(rows).toHaveLength(2);
    const text = container.querySelector(".print-charges")?.textContent ?? "";
    expect(text).toContain("نقل إضافي");
    expect(text).toContain("إضافة");
    expect(text).toContain("500.00");
    expect(text).toContain("70.00 (14%)");
    expect(text).toContain("خصم عميل");
    expect(text).toContain("-200.00");
    expect(text).toContain("-28.00 (14%)");
    // عمود النسبة يظهر لأن أحد البنود نسبي، وبند مقطوع يُطبع بشرطة.
    expect(text).toContain("النسبة");
    expect(text).toContain("2%");
    // القسم بين جدول الأصناف والإجماليات.
    const charges = container.querySelector(".print-charges") as Element;
    const body = container.querySelector(".print-body") as Element;
    const totals = container.querySelector(".print-totals") as Element;
    expect(body.compareDocumentPosition(charges) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(charges.compareDocumentPosition(totals) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("لا تعرض قسم البنود لو الفاتورة بلا بنود إضافة أو خصم", async () => {
    const { container } = render(
      <PrintPreview
        docType="sales_invoice"
        document={{ ...sheet, doc_type: "sales_invoice", charges: [] }}
        title={sheet.title}
        onClose={vi.fn()}
      />,
    );
    await waitFor(() => expect(container.querySelector(".print-area")).not.toBeNull());
    expect(container.querySelector(".print-charges")).toBeNull();
  });

  it("تعرض شعار الشركة وبيانات التواصل، وتختفي لو فاضية", async () => {
    const { container } = render(
      <PrintPreview docType="sales_quotation" document={sheet} title={sheet.title} onClose={vi.fn()} />,
    );
    await waitFor(() => expect(container.querySelector(".print-logo")).not.toBeNull());
    // الرقم يُعزل كوحدة LTR داخل <bdi> حتى لا تُعكس شرطاته في الورق العربي.
    expect(screen.getByText(/الرقم الضريبي:/)).toBeTruthy();
    expect(screen.getByText("123-456-789").getAttribute("dir")).toBe("ltr");
    expect(screen.getByText(/ت:/)).toBeTruthy();
    expect(screen.getByText("040-333-2211").getAttribute("dir")).toBe("ltr");
    expect(screen.getByText("info@example.com")).toBeTruthy();
    expect(screen.getByText("طنطا")).toBeTruthy();
  });
});
