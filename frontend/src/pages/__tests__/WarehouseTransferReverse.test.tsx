// عكس تحويل مخازن مرحّل من الشاشة: الزر يظهر للمرحّل غير المعكوس وحده،
// والتأكيد يشرح الأثر، والرفض يصل بنص الخادم لا برسالة عامة.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiPostNoBody: vi.fn() };
});

const perms = { post: true };
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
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
    hasPerm: (perm: string) => (perm === "warehouses:post" ? perms.post : true),
  }),
}));

import { apiGet, apiPost } from "../../api";
import WarehouseTransfersPage from "../warehouses/Transfers";

const warehouses = [
  { id: 1, code: "A", name: "مخزن أ", branch: 1, branch_name: "الفرع الرئيسي", is_default: true },
  { id: 2, code: "B", name: "مخزن ب", branch: 1, branch_name: "الفرع الرئيسي", is_default: false },
];

const postedTransfer = {
  id: 11,
  branch: 1,
  from_warehouse: 1,
  from_warehouse_name: "مخزن أ",
  to_warehouse: 2,
  to_warehouse_name: "مخزن ب",
  number: "WT-00011",
  transfer_date: "2026-12-16",
  status: "POSTED",
  lines: [{ id: 1, product: 7, product_name: "صنف التحويل", quantity: "4.000", unit_cost: "50.0000" }],
  reverses: null,
  reversal_number: null,
  is_reversed: false,
};

const reversedTransfer = { ...postedTransfer, id: 12, number: "WT-00012", is_reversed: true, reversal_number: "WT-00013" };
const draftTransfer = { ...postedTransfer, id: 14, number: "WT-00014", status: "DRAFT" };

const renderPage = () =>
  render(
    <MemoryRouter initialEntries={["/warehouses/transfers"]}>
      <WarehouseTransfersPage />
    </MemoryRouter>,
  );

describe("WarehouseTransfersPage — عكس تحويل مرحّل", () => {
  beforeEach(() => {
    perms.post = true;
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/warehouses/warehouses/lookup/")) return Promise.resolve(warehouses);
      if (path.includes("/warehouses/warehouses/")) return Promise.resolve(warehouses);
      if (path.includes("/warehouses/transfers/")) {
        return Promise.resolve([postedTransfer, reversedTransfer, draftTransfer]);
      }
      if (path.includes("/retail/products/")) return Promise.resolve([{ id: 7, name: "صنف التحويل", sku: "T-1" }]);
      if (path.includes("/core/branches/")) return Promise.resolve([{ id: 1, name: "الفرع الرئيسي", code: "MAIN" }]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({ id: 13, number: "WT-00013", status: "POSTED" });
  });

  it("يعرض زر العكس للتحويل المرحّل غير المعكوس وحده", async () => {
    renderPage();
    const buttons = await screen.findAllByRole("button", { name: "عكس التحويل" });
    expect(buttons).toHaveLength(1);
    // المعكوس يظهر بوسم المستند العكسي بدل الزر.
    expect(screen.getByText(/معكوس بالمستند WT-00013/)).toBeInTheDocument();
  });

  it("لا يعرض الزر لمن لا يملك صلاحية الترحيل", async () => {
    perms.post = false;
    renderPage();
    await screen.findByText("WT-00011");
    expect(screen.queryByRole("button", { name: "عكس التحويل" })).toBeNull();
  });

  it("يفتح نافذة تأكيد تشرح الأثر، ولا ينادي الـAPI لو المستخدم رجع", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "عكس التحويل" }));
    const dialog = await screen.findByRole("dialog", { name: "تأكيد عكس التحويل" });
    expect(dialog).toHaveTextContent("عكس التحويل WT-00011؟");
    expect(dialog).toHaveTextContent("الكمية ترجع لمخزن المصدر بتكلفتها الأصلية");
    expect(dialog).toHaveTextContent("5100");
    fireEvent.click(screen.getByRole("button", { name: "رجوع" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "تأكيد عكس التحويل" })).toBeNull());
    expect(apiPost).not.toHaveBeenCalled();
  });

  it("ينادي endpoint العكس بعد التأكيد ويعلن رقم المستند العكسي", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "عكس التحويل" }));
    fireEvent.click(await screen.findByRole("button", { name: "تأكيد العكس" }));
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/warehouses/transfers/11/reverse/", {
        reason: "عكس تحويل مخازن من الشاشة",
      }),
    );
    expect(await screen.findByText(/أُنشئ التحويل العكسي WT-00013/)).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "تأكيد عكس التحويل" })).toBeNull();
  });

  it("يعرض رسالة رفض الخادم كما هي بدل رسالة عامة", async () => {
    const message =
      "طبقات التحويل الأصلي من صنف التحويل غير كافية للعكس (المتاح 3، المطلوب 4) — صُرف جزء من الكمية في مخزن الوجهة";
    vi.mocked(apiPost).mockRejectedValue(new Error(message));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "عكس التحويل" }));
    fireEvent.click(await screen.findByRole("button", { name: "تأكيد العكس" }));
    expect(await screen.findByText(new RegExp(message.slice(0, 40)))).toBeInTheDocument();
  });
});
