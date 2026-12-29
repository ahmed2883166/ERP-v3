// وسم «شيك صادر بانتظار التحصيل» على فاتورة الشراء: يظهر ما دام الشيك
// الصادر المربوط بالفاتورة لم يُحصَّل، ويختفي بعد التحصيل — والحالة نفسها
// تفضل «مستحق» في الحالتين (منطق السداد ما اتغيّرش).
import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiDelete: vi.fn() };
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

import { apiGet } from "../../api";
import PurchaseInvoiceDetailPage from "../PurchaseInvoiceDetail";

const INVOICE = {
  id: 7,
  number: "PI-00021",
  invoice_date: "2026-12-24",
  due_date: "2027-01-23",
  status: "POSTED",
  // الخادم يرسل الحالة بحروف صغيرة (نفس مفاتيح شارة السداد).
  payment_status: "unpaid",
  supplier: 1,
  supplier_name: "شركة الأسمنت المصرية",
  branch: 1,
  branch_name: "الفرع الرئيسي",
  payment_method: "CREDIT",
  total: 519.84,
  subtotal: 456,
  tax_total: 63.84,
  paid_amount: 0,
  remaining_amount: 519.84,
  journal_number: "JV-00077",
  allocations: [],
  lines: [],
};

const mockedGet = vi.mocked(apiGet);

function renderInvoice(overrides: Record<string, unknown> = {}) {
  mockedGet.mockImplementation((path: string) => {
    if (path.includes("/history")) return Promise.resolve([] as never);
    if (path.startsWith("/attachments")) return Promise.resolve([] as never);
    if (path.startsWith("/accounting/journals")) return Promise.resolve([] as never);
    return Promise.resolve({ ...INVOICE, ...overrides } as never);
  });
  return render(
    <MemoryRouter initialEntries={["/purchasing/invoices/7"]}>
      <Routes>
        <Route path="/purchasing/invoices/:id" element={<PurchaseInvoiceDetailPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockedGet.mockReset();
});

describe("فاتورة شراء عليها شيك صادر", () => {
  it("تعرض «شيك صادر بانتظار التحصيل» بالمبلغ المعلّق", async () => {
    renderInvoice({
      pending_cheque_amount: "519.84",
      pending_cheques: [
        { id: 31, number: "CH-9001", amount: "519.84", due_date: "2027-01-10", status: "PENDING" },
      ],
    });

    const marker = await screen.findByText(/شيك صادر بانتظار التحصيل/);
    expect(marker).toBeInTheDocument();
    expect(marker.textContent).toContain("CH-9001");
    expect(marker.textContent).toContain("519.84");
    // الحالة نفسها تفضل «غير مسدد» — الشيك الصادر ما بيسددش غير عند التحصيل.
    expect(screen.getByText("غير مسدد")).toBeInTheDocument();
  });

  it("تختفي بعد التحصيل (المبلغ المعلّق صفر)", async () => {
    renderInvoice({ pending_cheque_amount: "0", pending_cheques: [] });

    expect(await screen.findByText("غير مسدد")).toBeInTheDocument();
    expect(screen.queryByText(/شيك صادر بانتظار التحصيل/)).toBeNull();
  });
});
