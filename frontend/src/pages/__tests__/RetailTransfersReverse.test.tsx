// عكس تحويل مخزون مرحّل/مستلم من شاشة التحويلات: الزر يظهر في الحالات التي
// يقبلها الخادم وحده (POSTED / RECEIVED / PARTIALLY_RECEIVED /
// RECEIVED_WITH_DISCREPANCY)، ولا يظهر للمسودة (تُحذف) ولا للمشحون (يُستلم
// أولًا) ولا لمن لا يملك retail:reverse — نفس permission_map في
// retail/views.py (reverse ← retail:reverse).
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
  };
});

const perms: Record<string, boolean> = {};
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
    hasPerm: (perm: string) => perms[perm] ?? true,
  }),
}));

import { apiGet, apiPostNoBody } from "../../api";
import TransfersPage from "../Transfers";

const transfer = (id: number, status: string, number: string) => ({
  id,
  branch: 1,
  from_branch: 1,
  from_warehouse: 1,
  from_warehouse_name: "مخزن أ",
  to_branch: 1,
  to_warehouse: 2,
  to_warehouse_name: "مخزن ب",
  number,
  transfer_date: "2026-12-27",
  status,
  lines: [{ id, product: 7, product_name: "صنف التحويل", quantity: "4.000", unit_cost: "50.0000" }],
});

const posted = transfer(11, "POSTED", "TR-00011");
const received = transfer(12, "RECEIVED", "TR-00012");
const inTransit = transfer(13, "IN_TRANSIT", "TR-00013");
const draft = transfer(14, "DRAFT", "TR-00014");

const renderPage = () =>
  render(
    <MemoryRouter initialEntries={["/retail/transfers"]}>
      <TransfersPage />
    </MemoryRouter>,
  );

describe("TransfersPage — عكس تحويل مخزون", () => {

  beforeEach(() => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });
  beforeEach(() => {
    perms["retail:reverse"] = true;
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/retail/transfers/")) return Promise.resolve([posted, received, inTransit, draft]);
      if (path.includes("/warehouses/warehouses/")) {
        return Promise.resolve([{ id: 1, code: "A", name: "مخزن أ" }, { id: 2, code: "B", name: "مخزن ب" }]);
      }
      return Promise.resolve([]);
    });
    vi.mocked(apiPostNoBody).mockReset();
    vi.mocked(apiPostNoBody).mockResolvedValue({ id: 15, number: "TR-00015", status: "POSTED" });
  });

  it("يعرض زر العكس للمرحّل والمستلم فقط، لا للمسودة ولا للمشحون", async () => {
    renderPage();
    const buttons = await screen.findAllByRole("button", { name: "عكس" });
    expect(buttons).toHaveLength(2);
  });

  it("لا يعرض الزر لمن لا يملك retail:reverse", async () => {
    perms["retail:reverse"] = false;
    renderPage();
    await screen.findByText("TR-00011");
    expect(screen.queryByRole("button", { name: "عكس" })).toBeNull();
  });

  it("ينادي endpoint العكس على الخادم للتحويل الصحيح", async () => {
    renderPage();
    const [first] = await screen.findAllByRole("button", { name: "عكس" });
    fireEvent.click(first);
    await waitFor(() => expect(apiPostNoBody).toHaveBeenCalledWith("/retail/transfers/11/reverse/"));
  });
});
