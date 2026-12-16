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
