// إثبات بنود القسم 5 (تقرير ١٦ ديسمبر) على مستوى الشاشات.
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPatch: vi.fn(),
    apiDelete: vi.fn(),
    apiPostNoBody: vi.fn(),
    apiDownload: vi.fn(),
    apiDownloadServerNamed: vi.fn(),
    resolvePrice: vi.fn(),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, is_superuser: true },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
let perms: string[] | null = null;
vi.mock("../../permissions", () => ({
  hasAnyPerm: (p: (code: string) => boolean, codes: string[]) => codes.some((c) => p(c)),
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: (code: string) => (perms ? perms.includes(code) : true),
  }),
}));

import {
  ApiFieldError,
  apiDownload,
  apiGet,
  apiPatch,
  apiPost,
  resolvePrice,
  setActiveBranch,
} from "../../api";
import {
  PricedLinesEditor,
  type PricedLineDraft,
} from "../commercial";
import PurchaseInvoicesPage from "../PurchaseInvoices";
import SalesReturnsPage from "../SalesReturns";
import SupplierPaymentsPage from "../SupplierPayments";
import PurchaseInvoiceDetail from "../PurchaseInvoiceDetail";
import RecruitmentPage from "../hr/Recruitment";
import DashboardPage from "../Dashboard";
import PartnersPage from "../Partners";
import PosPage from "../Pos";
import BackupPage from "../backup/Backup";
import { ZakatPage } from "../integrations/Zakat";
import { CrudPage } from "../../components/ui";
import OpeningStockPage from "../OpeningStock";
import DepreciationPage from "../assets/Depreciation";
import { StockReportPage } from "../Reports";

const get = vi.mocked(apiGet);
const post = vi.mocked(apiPost);
const patch = vi.mocked(apiPatch);

const PRODUCTS = [
  {
    id: 11,
    name: "أسمنت",
    unit: "شيكارة",
    purchase_price: "120",
    cost_price: "120",
    sale_price: "150",
    tax_rate: "14",
    tracking_mode: null,
  },
] as never[];

beforeEach(() => {
  perms = null;
  vi.clearAllMocks();
  get.mockImplementation(() => Promise.resolve([] as never));
  post.mockResolvedValue({} as never);
  patch.mockResolvedValue({} as never);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

// ---------- ٥/١: قائمة الأسعار ليست زينة ----------
function EditorHarness({ list }: { list: string }) {
  const [lines, setLines] = useState<PricedLineDraft[]>([
    { product: "11", quantity: 1, unit_price: 0, tax_rate: 0, discount_amount: 0 },
    { product: "11", quantity: 20, unit_price: 0, tax_rate: 0, discount_amount: 0 },
  ]);
  return (
    <div>
      <button type="button" onClick={() => setLines((prev) => [...prev])}>
        تحديث
      </button>
      <PricedLinesEditor
        lines={lines}
        onChange={setLines}
        products={PRODUCTS}
        priceLabel="سعر الوحدة"
        saleMode
        priceList={list}
        partner={{ id: "5", kind: "customer" }}
      />
    </div>
  );
}

describe("٥/١ — سعر البند يُحلّ من قائمة الأسعار", () => {
  it("يأخذ سعر القائمة لكل سطر بكميته لا سعر الكتالوج", async () => {
    vi.mocked(resolvePrice).mockImplementation(
      async (_kind, _product, _list, _partner, quantity) =>
        Number(quantity) >= 10 ? 90 : 100,
    );
    const { container } = render(<EditorHarness list="3" />);
    const rows = () =>
      Array.from(container.querySelectorAll(".line-row")) as HTMLElement[];

    await waitFor(() => {
      const prices = rows().map(
        (r) =>
          (within(r).getByLabelText("سعر الوحدة") as HTMLInputElement).value,
      );
      // سطران لنفس المنتج بكميتين مختلفتين: شريحة الكمية لكل سطر.
      expect(prices).toEqual(["100", "90"]);
    });
  });

  it("لا يطمس سعرًا كتبه المستخدم بيده", async () => {
    vi.mocked(resolvePrice).mockResolvedValue(100);
    const { container, rerender } = render(<EditorHarness list="3" />);
    const rows = () =>
      Array.from(container.querySelectorAll(".line-row")) as HTMLElement[];
    await waitFor(() =>
      expect(
        (within(rows()[0]).getByLabelText("سعر الوحدة") as HTMLInputElement)
          .value,
      ).toBe("100"),
    );

    fireEvent.change(within(rows()[0]).getByLabelText("سعر الوحدة"), {
      target: { value: "55" },
    });
    rerender(<EditorHarness list="4" />);
    await waitFor(() =>
      expect(
        (within(rows()[0]).getByLabelText("سعر الوحدة") as HTMLInputElement)
          .value,
      ).toBe("55"),
    );
  });
});

// ---------- ٥/٣: مستندات المصدر ----------
describe("٥/٣ — فاتورة شراء من أمر شراء", () => {
  it("تأخذ فرع الأمر والكمية المتبقية فقط", async () => {
    get.mockImplementation((path: string) => {
      if (path.startsWith("/retail/products")) return Promise.resolve(PRODUCTS as never);
      if (path.startsWith("/core/branches"))
        return Promise.resolve([
          { id: 1, name: "الرئيسي" },
          { id: 2, name: "طنطا" },
        ] as never);
      if (path.startsWith("/partners/suppliers"))
        return Promise.resolve([{ id: 5, name: "مورد" }] as never);
      if (path.startsWith("/purchasing/orders"))
        return Promise.resolve([
          {
            id: 9,
            number: "PO-9",
            status: "APPROVED",
            supplier: 5,
            branch: 2,
            lines: [
              { id: 1, product: 11, quantity: 5, received_quantity: 2, unit_cost: 100, tax_rate: 14 },
              { id: 2, product: 11, quantity: 3, received_quantity: 3, unit_cost: 100, tax_rate: 14 },
            ],
          },
        ] as never);
      if (path.startsWith("/currency/list"))
        return Promise.resolve({
          base_currency: { id: 1, code: "EGP", name_ar: "جنيه" },
          currencies: [],
        } as never);
      return Promise.resolve([] as never);
    });

    const { container } = render(
      <MemoryRouter initialEntries={["/purchasing/invoices/new"]}>
        <PurchaseInvoicesPage />
      </MemoryRouter>,
    );
    const orderSelect = await screen.findByLabelText(/أمر الشراء/);
    // الخيار لازم يكون موجودًا قبل ضبط القيمة، وإلا بقيت القائمة على "".
    await screen.findByRole("option", { name: /PO-9/ });
    fireEvent.change(orderSelect, { target: { value: "9" } });

    await waitFor(() => {
      // فاتورة الشراء بقت جدول مستند مشروع (DocumentTable) — سطر واحد لكل بند.
      const rows = container.querySelectorAll(".invoice-line-row");
      // سطر مستلم بالكامل (٣ من ٣) لا يُفوتَر ثانية.
      expect(rows.length).toBe(1);
    });
    const row = container.querySelectorAll(".invoice-line-row")[0] as HTMLElement;
    expect((within(row).getByLabelText("الكمية") as HTMLInputElement).value).toBe("3");
    expect((screen.getByLabelText(/الفرع/) as HTMLSelectElement).value).toBe("2");
  });
});

describe("٥/٣ — مرتجع بيع من فاتورة", () => {
  it("يعبّي المتبقي بعد المرتجعات المرحّلة ولا يعرض المسودات", async () => {
    get.mockImplementation((path: string) => {
      if (path.startsWith("/retail/invoices"))
        return Promise.resolve([
          {
            id: 7,
            number: "INV-7",
            customer: 3,
            branch: 1,
            status: "POSTED",
            lines: [
              { id: 70, product: 11, quantity: 5, remaining_return_quantity: "3.000", unit_price: 100, tax_rate: 14, discount_amount: 0, product_name: "أسمنت" },
            ],
          },
          { id: 8, number: "INV-8", status: "DRAFT", customer: 3, lines: [] },
        ] as never);
      if (path.startsWith("/retail/returns"))
        return Promise.resolve([
          { id: 1, status: "POSTED", sales_invoice: 7, lines: [{ invoice_line: 70, quantity: 2 }] },
        ] as never);
      return Promise.resolve([] as never);
    });

    const { container } = render(
      <MemoryRouter initialEntries={["/retail/returns/new"]}>
        <SalesReturnsPage />
      </MemoryRouter>,
    );
    const select = await screen.findByLabelText(/فاتورة البيع/);
    expect(within(select).queryByText(/INV-8/)).toBeNull();
    fireEvent.change(select, { target: { value: "7" } });

    await waitFor(() => {
      const row = container.querySelector(".line-row") as HTMLElement;
      expect(row).toBeTruthy();
      expect((within(row).getByLabelText("الكمية") as HTMLInputElement).value).toBe("3");
    });
  });
  it("يملأ المرتجع بالرصيد الباقي من الفاتورة دون الاعتماد على قائمة المرتجعات", async () => {
    get.mockImplementation(async (path) => (path.startsWith("/retail/invoices/")
      ? [{ id: 7, number: "INV-7", customer: 3, branch: 1, status: "POSTED", lines: [
          { id: 70, product: 11, quantity: 5, remaining_return_quantity: "3.000", unit_price: 100, tax_rate: 0, product_name: "أسمنت" },
          { id: 71, product: 11, quantity: 1, remaining_return_quantity: "0.000", unit_price: 100, tax_rate: 0, product_name: "أسمنت" },
        ] }]
      : []) as never);
    const { container } = render(<MemoryRouter initialEntries={["/retail/returns/new"]}><SalesReturnsPage /></MemoryRouter>);
    const option = await screen.findByRole("option", { name: /INV-7/ });
    expect(get).toHaveBeenCalledWith(expect.stringContaining("include_returnable=1"), { cache: false });
    fireEvent.change(option.closest("select")!, { target: { value: "7" } });
    await waitFor(() => {
      const rows = container.querySelectorAll<HTMLElement>(".line-row");
      expect(rows).toHaveLength(1);
      expect((within(rows[0]).getByLabelText("الكمية") as HTMLInputElement).value).toBe("3");
    });
  });

});

// ---------- ٥/٤: تخصيصات دفعة المورد ----------
describe("٥/٤ — تغيير المورد يمسح التخصيصات", () => {
  it("لا تُرسل تخصيصات مورد سابق مع دفعة مورد آخر", async () => {
    get.mockImplementation((path: string) => {
      if (path.startsWith("/partners/suppliers"))
        return Promise.resolve([
          { id: 5, name: "مورد أ" },
          { id: 6, name: "مورد ب" },
        ] as never);
      if (path.startsWith("/core/branches"))
        return Promise.resolve([{ id: 1, name: "الرئيسي" }] as never);
      if (path.startsWith("/treasury/accounts"))
        return Promise.resolve([{ id: 1, name: "الخزينة" }] as never);
      if (path.startsWith("/purchasing/invoices"))
        return Promise.resolve([
          { id: 77, number: "PI-77", invoice_date: "2026-12-01", total: 500, remaining_amount: 500 },
        ] as never);
      if (path.startsWith("/purchasing/payments/outstanding"))
        return Promise.resolve({ supplier: 5, outstanding: "1000" } as never);
      return Promise.resolve([] as never);
    });

    render(
      <MemoryRouter initialEntries={["/purchasing/payments/new"]}>
        <SupplierPaymentsPage />
      </MemoryRouter>,
    );
    const supplierSelect = await screen.findByLabelText(/المورد/);
    fireEvent.change(supplierSelect, { target: { value: "5" } });

    const invoiceRow = (await screen.findByText("PI-77")).closest("tr") as HTMLElement;
    fireEvent.click(within(invoiceRow).getByRole("checkbox"));
    await waitFor(() =>
      expect(screen.queryAllByText(/مجموع التخصيصات/).length).toBeGreaterThan(0),
    );

    // تغيير المورد: التخصيص المخفي كان يُرسل مع الدفعة.
    fireEvent.change(supplierSelect, { target: { value: "6" } });
    await waitFor(() =>
      expect(screen.queryAllByText(/مجموع التخصيصات/).length).toBe(0),
    );
  });
});

// ---------- ٥/٦: أفعال خطيرة بلا تأكيد ----------
describe("٥/٦ — تأكيد ترحيل فاتورة الشراء", () => {
  it("لا يُرحّل عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    get.mockImplementation((path: string) =>
      Promise.resolve(
        (path.startsWith("/purchasing/invoices/")
          ? { id: 9, number: "PI-9", status: "DRAFT", lines: [], supplier_name: "مورد" }
          : []) as never,
      ),
    );
    render(
      <MemoryRouter initialEntries={["/purchasing/invoices/9"]}>
        <PurchaseInvoiceDetail />
      </MemoryRouter>,
    );
    const button = await screen.findByRole("button", { name: /ترحيل/ });
    fireEvent.click(button);
    await waitFor(() => expect(window.confirm).toHaveBeenCalled());
    expect(post).not.toHaveBeenCalled();
  });
});

describe("٥/٦ — صلاحيات طلب التوظيف", () => {
  it("زر الإلغاء يتبع hr:edit لا hr:create", async () => {
    perms = ["hr:create"];
    get.mockImplementation((path: string) =>
      Promise.resolve(
        (path.startsWith("/hr/recruitment-requests")
          ? [{ id: 3, title: "محاسب", headcount: 1, hired_count: 0, status: "open" }]
          : []) as never,
      ),
    );
    const { unmount } = render(
      <MemoryRouter initialEntries={["/hr/recruitment"]}>
        <RecruitmentPage />
      </MemoryRouter>,
    );
    await screen.findByText("محاسب");
    // canCreate وحدها لا تكفي: الخادم يشترط hr:edit.
    expect(screen.queryByRole("button", { name: "إلغاء" })).toBeNull();
    unmount();

    perms = ["hr:edit"];
    render(
      <MemoryRouter initialEntries={["/hr/recruitment"]}>
        <RecruitmentPage />
      </MemoryRouter>,
    );
    await screen.findByText("محاسب");
    expect(await screen.findByRole("button", { name: "إلغاء" })).toBeTruthy();
  });
});

// ---------- ٥/٨: لوحة التحكم لا تعلّق ----------
describe("٥/٨ — لوحة التحكم عند فشل التحميل", () => {
  it("تعرض خطأ وزر إعادة بدل «جارٍ التحميل» للأبد", async () => {
    get.mockRejectedValueOnce(new Error("تعذّر الاتصال بالخادم") as never);
    render(
      <MemoryRouter initialEntries={["/"]}>
        <DashboardPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText(/تعذّر تحميل لوحة التحكم/)).toBeTruthy();
    const retry = screen.getByRole("button", { name: "إعادة المحاولة" });
    get.mockResolvedValue({
      month_revenue: "0",
      month_expenses: "0",
      cash_balance: "0",
      receivables: "0",
      payables: "0",
      inventory_value: "0",
      active: { customers: 0, suppliers: 0, products: 0 },
      top_products: [],
      low_stock: [],
      today_retail_sales: { total: "0", count: 0 },
      medical_today: null,
      contracting_month: null,
    } as never);
    fireEvent.click(retry);
    await waitFor(() =>
      expect(screen.queryByText(/تعذّر تحميل لوحة التحكم/)).toBeNull(),
    );
  });
});

// ---------- ٥/١٢: مورد باسم مكرر ----------
describe("٥/١٢ — إنشاء مورّد باسم مكرر", () => {
  it("يسأل ثم يعيد الإرسال بـconfirm_duplicate_name", async () => {
    get.mockImplementation((path: string) =>
      Promise.resolve(
        (path.startsWith("/partners/suppliers") ? [{ id: 1, name: "مورد قائم" }] : []) as never,
      ),
    );
    post
      .mockRejectedValueOnce(
        new ApiFieldError("الاسم: يوجد مورد بنفس الاسم بالفعل (#1).", {
          name: [
            "يوجد مورد بنفس الاسم بالفعل (#1). إن كان موردًا مختلفًا فأرسل confirm_duplicate_name=true للتأكيد.",
          ],
        }) as never,
      )
      .mockResolvedValue({ id: 2 } as never);

    render(
      <MemoryRouter initialEntries={["/partners"]}>
        <PartnersPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("tab", { name: "موردون" }));
    fireEvent.change(await screen.findByLabelText(/الاسم/), {
      target: { value: "مورد قائم" },
    });
    fireEvent.click(screen.getByRole("button", { name: "إضافة" }));

    await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
    // الإرسال الأول لا يؤكّد شيئًا (المفتاح غير موجود في الحمولة)، وإعادة
    // الإرسال بعد موافقة المستخدم ترسله true.
    // ما يُرسل فعليًا هو JSON: المفتاح undefined لا يصل للخادم في الحفظ الأول.
    expect(JSON.stringify(post.mock.calls[0][1])).not.toContain(
      "confirm_duplicate_name",
    );
    expect(post.mock.calls[1][1]).toMatchObject({ confirm_duplicate_name: true });
  });
});

// ---------- ٥/١٣: جلسة POS ----------
describe("٥/١٣ — POS لا يبيع على أول جلسة مفتوحة", () => {
  it("يسأل عن الجلسة عند تعدّد الجلسات المفتوحة", async () => {
    get.mockImplementation((path: string) => {
      if (path.startsWith("/retail/pos-sessions"))
        return Promise.resolve([
          { id: 1, branch: 2, branch_name: "طنطا", treasury_account: 1, treasury_account_name: "خزينة طنطا", status: "OPEN", opening_balance: "0" },
          { id: 2, branch: 3, branch_name: "المحلة", treasury_account: 2, treasury_account_name: "خزينة المحلة", status: "OPEN", opening_balance: "0" },
        ] as never);
      return Promise.resolve([] as never);
    });

    render(
      <MemoryRouter initialEntries={["/retail/pos"]}>
        <PosPage />
      </MemoryRouter>,
    );
    expect(await screen.findByLabelText(/اختر جلسة هذه الوردية/)).toBeTruthy();
    // لا اختيار صامت لأول جلسة: البيع لا يُفتح قبل اختيار صريح.
    expect(screen.queryByText(/جلسة مفتوحة — الفرع/)).toBeNull();
  });
});

// ---------- ٥/١٤: تنزيل النسخة الاحتياطية ----------
describe("٥/١٤ — فشل تنزيل النسخة يظهر", () => {
  it("يعرض رسالة الخطأ بدل الفشل الصامت", async () => {
    get.mockImplementation((path: string) => {
      if (path === "/backup/status/")
        return Promise.resolve({
          system_admin: true,
          auto_backups: [
            { filename: "backup-1.zip", size: 1024, created_at: "2026-12-16T10:00:00Z", download_url: "/backup/files/1/" },
          ],
        } as never);
      return Promise.resolve([] as never);
    });
    vi.mocked(apiDownload).mockRejectedValue(new Error("ليس لديك صلاحية تنزيل الملف") as never);

    render(
      <MemoryRouter initialEntries={["/backup"]}>
        <BackupPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "تحميل" }));
    expect(await screen.findByText(/ليس لديك صلاحية تنزيل الملف/)).toBeTruthy();
  });
});

// ---------- ٥/١٥: مسح حقل اختياري ----------
describe("٥/١٥ — CrudPage يمسح الحقل الاختياري", () => {
  it("يرسل null بدل حذف المفتاح من الحمولة", async () => {
    get.mockResolvedValue([
      { id: 4, name: "شحنة", destination: "الإسكندرية" },
    ] as never);

    render(
      <CrudPage
        title="شحنات"
        endpoint="/logistics/shipments/"
        companyId={1}
        fields={[
          { key: "name", label: "الاسم", type: "text", required: true },
          { key: "destination", label: "الوجهة", type: "text" },
        ]}
        createPerm="logistics:create"
        editPerm="logistics:edit"
        deletePerm="logistics:delete"
      />,
    );
    await screen.findByText("شحنة");
    // item 5/15: «تعديل» هو الإجراء الأساسي فيبقى ظاهرًا (والحذف وحده في «…»).
    fireEvent.click(screen.getByRole("button", { name: "تعديل" }));
    fireEvent.change(screen.getByLabelText("الوجهة"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "حفظ التعديل" }));

    await waitFor(() => expect(patch).toHaveBeenCalled());
    expect(patch.mock.calls[0][1]).toMatchObject({ destination: null });
  });
});

// ---------- ٥/١٦: حقول Decimal الفارغة ----------
describe("٥/١٦ — مكوّنات الزكاة الممسوحة", () => {
  it("تُرسل أرقامًا لا نصوصًا فارغة", async () => {
    render(
      <MemoryRouter initialEntries={["/integrations/zakat/new"]}>
        <ZakatPage />
      </MemoryRouter>,
    );
    // عناوين الحقول <label class="form-label"> غير مرتبطة بحقولها، فنصل
    // للحقل من العنصر التالي للعنوان.
    const field = (label: string) =>
      screen.getByText(label).parentElement?.querySelector(
        "input",
      ) as HTMLInputElement;
    await screen.findByText("بداية الفترة");
    fireEvent.change(field("بداية الفترة"), { target: { value: "2026-01-01" } });
    fireEvent.change(field("نهاية الفترة"), { target: { value: "2026-12-31" } });
    fireEvent.change(field("حقوق الملكية"), { target: { value: "1000" } });
    fireEvent.change(field("المخصصات"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "إنشاء الإقرار" }));

    await waitFor(() => expect(post).toHaveBeenCalled());
    const payload = post.mock.calls[0][1] as Record<string, unknown>;
    expect(payload.equity).toBe(1000);
    expect("provisions" in payload).toBe(false);
  });
});

// ---------- ٥/١٠: الرصيد الافتتاحي لا يُرسل مرتين ----------
describe("٥/١٠ — ضغطتان على الرصيد الافتتاحي", () => {
  it("لا يُنشئ رصيدين وقيدين", async () => {
    get.mockImplementation((path: string) => {
      if (path.startsWith("/retail/products")) return Promise.resolve(PRODUCTS as never);
      if (path.startsWith("/core/branches"))
        return Promise.resolve([{ id: 1, name: "الرئيسي" }] as never);
      return Promise.resolve([] as never);
    });
    // الطلب يبقى معلّقًا: الضغطة الثانية تحدث والطلب الأول ما زال جاريًا.
    post.mockImplementation(() => new Promise(() => {}) as never);

    const { container } = render(
      <MemoryRouter initialEntries={["/retail/opening-stock"]}>
        <OpeningStockPage />
      </MemoryRouter>,
    );
    await screen.findByRole("option", { name: /أسمنت/ });
    const selects = container.querySelectorAll("select");
    fireEvent.change(selects[0], { target: { value: "1" } });
    const productSelect = Array.from(selects).find((sel) =>
      Array.from(sel.options).some((o) => o.textContent?.includes("أسمنت")),
    ) as HTMLSelectElement;
    fireEvent.change(productSelect, { target: { value: "11" } });

    const quantity = await screen.findByLabelText(/الكمية/);
    fireEvent.change(quantity, { target: { value: "2" } });
    const cost = screen.getByLabelText(/تكلفة الوحدة/);
    fireEvent.change(cost, { target: { value: "120" } });

    const save = screen.getByRole("button", { name: /إنشاء الرصيد الافتتاحي/ });
    fireEvent.click(save);
    fireEvent.click(save);

    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
  });
});

// ---------- ٥/١٥: رابط تشغيل الإهلاك ببوابة assets:post ----------
describe("٥/١٥ — رابط «تشغيل إهلاك شهر»", () => {
  it("يظهر لمن يملك assets:post ويغيب عمن لا يملكها", async () => {
    perms = ["assets:view"];
    const first = render(
      <MemoryRouter initialEntries={["/assets/depreciation"]}>
        <DepreciationPage />
      </MemoryRouter>,
    );
    await waitFor(() =>
      expect(screen.queryByText(/تشغيل إهلاك شهر/)).toBeNull(),
    );
    first.unmount();

    perms = ["assets:view", "assets:post"];
    render(
      <MemoryRouter initialEntries={["/assets/depreciation"]}>
        <DepreciationPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText(/تشغيل إهلاك شهر/)).toBeTruthy();
  });
});

// ---------- عقد شاشة الشريك: قائمة الأسعار ----------
describe("Partners — قائمة أسعار الشريك", () => {
  it("العميل يعرض ويُرسل قوائم البيع فقط", async () => {
    get.mockImplementation((path: string) => {
      // وحدة قوائم الأسعار لازم تكون مفعّلة للشركة، وإلا الشاشة تخفي الحقل
      // (تغيير مقصود في هذا الفرع) — الاختبار بيفعّلها عشان يفحص العقد نفسه.
      if (path.startsWith("/modules/available/"))
        return Promise.resolve([
          { code: "price_lists", is_active: true },
        ] as never);
      if (path.startsWith("/price_lists/price-lists/"))
        return Promise.resolve([
          { id: 31, name: "قائمة بيع الجملة", is_default: true, target_display: null },
        ] as never);
      if (path.startsWith("/partners/customers")) return Promise.resolve([] as never);
      return Promise.resolve([] as never);
    });

    render(
      <MemoryRouter initialEntries={["/partners"]}>
        <PartnersPage />
      </MemoryRouter>,
    );
    const select = await screen.findByLabelText(/قائمة أسعار البيع/);
    expect(await screen.findByRole("option", { name: /قائمة بيع الجملة/ })).toBeTruthy();
    fireEvent.change(select, { target: { value: "31" } });
    fireEvent.change(screen.getByLabelText(/الاسم/), {
      target: { value: "عميل جديد" },
    });
    fireEvent.click(screen.getByRole("button", { name: "إضافة" }));

    await waitFor(() => expect(post).toHaveBeenCalled());
    // النوع مطلوب من الخادم: قائمة بيع للعميل.
    const listCall = get.mock.calls.find(([path]) =>
      String(path).startsWith("/price_lists/price-lists/"),
    );
    expect(String(listCall?.[0])).toContain("kind=SALE");
    expect(post.mock.calls[0][1]).toMatchObject({ price_list: 31 });
  });

  it("المورد يطلب قوائم الشراء", async () => {
    get.mockImplementation((path: string) => {
      if (path.startsWith("/modules/available/"))
        return Promise.resolve([
          { code: "price_lists", is_active: true },
        ] as never);
      if (path.startsWith("/price_lists/price-lists/"))
        return Promise.resolve([
          { id: 41, name: "قائمة شراء الموردين", is_default: false, target_display: null },
        ] as never);
      return Promise.resolve([] as never);
    });

    render(
      <MemoryRouter initialEntries={["/partners"]}>
        <PartnersPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("tab", { name: "موردون" }));
    expect(await screen.findByLabelText(/قائمة أسعار الشراء/)).toBeTruthy();
    // شاشة العملاء تطلب SALE أولًا، وشاشة الموردين تطلب PURCHASE.
    const paths = get.mock.calls.map(([path]) => String(path));
    expect(
      paths.some(
        (p) =>
          p.startsWith("/price_lists/price-lists/") &&
          p.includes("kind=PURCHASE"),
      ),
    ).toBe(true);
  });
});


describe("تحسينات نطاق المستندات", () => {
  it("يصدّر المخزون للفرع المعروض، بما فيه كل الفروع", async () => {
    setActiveBranch("1");
    vi.mocked(apiDownload).mockResolvedValue();
    get.mockImplementation(async (path) => (path.startsWith("/core/branches/")
      ? [{ id: 2, name: "الفرع الثاني" }]
      : { rows: [], total_value: 0 }) as never);
    try {
      render(<StockReportPage />);
      await screen.findByRole("option", { name: "الفرع الثاني" });
      fireEvent.click(screen.getByRole("button", { name: "تصدير CSV" }));
      await waitFor(() => expect(apiDownload).toHaveBeenCalledWith(
        expect.stringContaining("export=csv"), expect.any(String), { branch: "all" },
      ));
      fireEvent.change(screen.getByLabelText("الفرع"), { target: { value: "2" } });
      fireEvent.click(screen.getByRole("button", { name: "عرض" }));
      fireEvent.click(screen.getByRole("button", { name: "تصدير Excel" }));
      await waitFor(() => expect(apiDownload).toHaveBeenCalledWith(
        expect.stringContaining("branch=2"), expect.any(String), { branch: "2" },
      ));
    } finally {
      setActiveBranch(null);
    }
  });

  it("يستبعد جلسة الفرع الآخر عند تفعيل فرع معين", async () => {
    setActiveBranch("1");
    get.mockImplementation(async (path) => (path.startsWith("/retail/pos-sessions/")
      ? [{ id: 4, branch: 1, branch_name: "فرع الوردية", status: "OPEN", opening_balance: "100" },
         { id: 6, branch: 2, branch_name: "الفرع الآخر", status: "OPEN", opening_balance: "200" }]
      : []) as never);
    try {
      render(<MemoryRouter initialEntries={["/retail/pos"]}><PosPage /></MemoryRouter>);
      expect(await screen.findByText(/جلسة مفتوحة — الفرع:/)).toBeTruthy();
      expect(screen.queryByRole("option", { name: /الفرع الآخر/ })).toBeNull();
    } finally {
      setActiveBranch(null);
    }
  });

});
