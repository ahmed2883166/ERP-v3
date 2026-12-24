import { describe, expect, it, vi, beforeEach } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import ProductsPage from "../Products";
import TrialBalancePage from "../TrialBalance";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiPut: vi.fn(), apiDelete: vi.fn() };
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
}));

import { apiGet, apiPost } from "../../api";

const product = {
  id: 1,
  name: "منتج اختبار",
  barcode: "123",
  sale_price: 100,
  purchase_price: 70,
  tax_rate: 0,
  category: null,
  tracking_mode: "NONE",
};

describe("fixes19a — المنتجات وميزان المراجعة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiPost).mockReset();
  });

  it("عمود سعر الشراء يعرض purchase_price والحفظ يرسله", async () => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/retail/products/")) return Promise.resolve([product]);
      if (path.includes("/retail/categories/")) return Promise.resolve([]);
      return Promise.reject(new Error(`unexpected ${path}`));
    });
    vi.mocked(apiPost).mockResolvedValue(product);
    render(
      <MemoryRouter initialEntries={["/retail/products"]}>
        <ProductsPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("منتج اختبار")).toBeInTheDocument());
    expect(screen.getByRole("columnheader", { name: "سعر الشراء" })).toBeInTheDocument();
    expect(screen.getByText("70.00")).toBeInTheDocument();
    expect(screen.queryByText("سعر التكلفة")).not.toBeInTheDocument();

    // الفورم بقى في شاشة مستقلة عن القائمة.
    cleanup();
    render(
      <MemoryRouter initialEntries={["/retail/products/new"]}>
        <ProductsPage />
      </MemoryRouter>,
    );
    fireEvent.change(await screen.findByLabelText(/اسم المنتج/), { target: { value: "جديد" } });
    // كود الصنف إلزامي (فريد داخل الشركة) — الشاشة ترسله مع الحفظ.
    fireEvent.change(screen.getByLabelText(/كود الصنف/), { target: { value: "SKU-9" } });
    fireEvent.change(screen.getByLabelText(/سعر البيع/), { target: { value: "50" } });
    fireEvent.change(screen.getByLabelText(/سعر الشراء/), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "حفظ المنتج" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalled());
    const payload = vi.mocked(apiPost).mock.calls[0][1] as Record<string, unknown>;
    expect(payload.purchase_price).toBe(30);
    expect(payload.sku).toBe("SKU-9");
    expect(payload.unit).toBe("قطعة");
    expect(payload.is_service).toBe(false);
    expect(payload).not.toHaveProperty("cost_price");
  });

  it("ميزان المراجعة: الشهر الحالي افتراضيًا وتشغيل تلقائي مرة واحدة", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      rows: [],
      totals: { debit: 0, credit: 0 },
    });
    const { rerender } = render(<MemoryRouter><TrialBalancePage /></MemoryRouter>);
    // طلبات الميزان وحدها: الشاشة تجلب ترويسة الشركة (للورقة) مرة عند الفتح،
    // والشرط هنا أن الميزان نفسه لا يُطلب إلا مرة ولا يتكرر مع إعادة التصيير.
    const trialCalls = () =>
      vi.mocked(apiGet).mock.calls.filter(([url]) => String(url).includes("/accounting/trial-balance/"));
    await waitFor(() => expect(trialCalls()).toHaveLength(1));
    const now = new Date();
    const pad = (n: number) => String(n).padStart(2, "0");
    const from = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-01`;
    const to = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
    const url = trialCalls()[0][0] as string;
    expect(url).toContain(`date_from=${from}`);
    expect(url).toContain(`date_to=${to}`);
    const inputs = document.querySelectorAll('input[type="date"]');
    expect((inputs[0] as HTMLInputElement).value).toBe(from);
    expect((inputs[1] as HTMLInputElement).value).toBe(to);
    rerender(<MemoryRouter><TrialBalancePage /></MemoryRouter>);
    expect(trialCalls()).toHaveLength(1);
  });

  it("ميزان المراجعة يعرض أول المدة والحركة وآخر المدة بإجماليات كل قسم", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      rows: [
        {
          account: "النقدية",
          code: "1000",
          kind: "asset",
          opening_balance: "1000.00",
          opening_debit: "1000.00",
          opening_credit: "0.00",
          debit: "200.00",
          credit: "300.00",
          movement_debit: "200.00",
          movement_credit: "300.00",
          balance: "900.00",
          closing_balance: "900.00",
          closing_debit: "900.00",
          closing_credit: "0.00",
        },
        {
          account: "الإيرادات",
          code: "4000",
          kind: "revenue",
          opening_balance: "-1000.00",
          opening_debit: "0.00",
          opening_credit: "1000.00",
          debit: "0.00",
          credit: "200.00",
          movement_debit: "0.00",
          movement_credit: "200.00",
          balance: "-1200.00",
          closing_balance: "-1200.00",
          closing_debit: "0.00",
          closing_credit: "1200.00",
        },
        {
          account: "المصروفات",
          code: "6000",
          kind: "expense",
          opening_balance: "0.00",
          opening_debit: "0.00",
          opening_credit: "0.00",
          debit: "300.00",
          credit: "0.00",
          movement_debit: "300.00",
          movement_credit: "0.00",
          balance: "300.00",
          closing_balance: "300.00",
          closing_debit: "300.00",
          closing_credit: "0.00",
        },
      ],
      totals: {
        debit: "500.00",
        credit: "500.00",
        opening: { debit: "1000.00", credit: "1000.00" },
        movement: { debit: "500.00", credit: "500.00" },
        closing: { debit: "1200.00", credit: "1200.00" },
      },
    });

    render(<MemoryRouter><TrialBalancePage /></MemoryRouter>);

    await waitFor(() => expect(screen.getByText("النقدية")).toBeInTheDocument());
    expect(screen.getByRole("columnheader", { name: "رصيد أول المدة" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "حركة الفترة" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "رصيد آخر المدة" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "رصيد أول المدة — مدين" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "حركة الفترة — دائن" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "رصيد آخر المدة — دائن" })).toBeInTheDocument();
    expect(screen.getByText("900.00")).toBeInTheDocument();
    // إجماليا المدين والدائن متطابقان في كل قسم من الأقسام الثلاثة.
    expect(screen.getAllByText("1,000.00")).toHaveLength(4);
    expect(screen.getAllByText("500.00")).toHaveLength(2);
    expect(screen.getAllByText("1,200.00")).toHaveLength(3);
  });
});
