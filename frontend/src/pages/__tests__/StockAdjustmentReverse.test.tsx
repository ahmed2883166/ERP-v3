// عكس تسوية مخزون مرحّلة من شاشة التسويات: الزر يظهر على POSTED وحدها،
// وبصلاحية retail:approve — لأن permission_map في retail/views.py يربط
// reverse بـ("retail","approve") لا retail:reverse.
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
import AdjustmentsPage from "../Adjustments";

const adjustment = (id: number, status: string, number: string) => ({
  id,
  branch: 1,
  number,
  adjustment_date: "2026-12-27",
  status,
  kind: "COUNT",
  reason_kind: "CORRECTION",
  lines: [{ id, product: 7, product_name: "صنف التسوية", counted_quantity: "3.000", difference: "-1.000" }],
});

const posted = adjustment(21, "POSTED", "ADJ-00021");
const draft = adjustment(22, "DRAFT", "ADJ-00022");

const renderPage = () =>
  render(
    <MemoryRouter initialEntries={["/retail/adjustments"]}>
      <AdjustmentsPage />
    </MemoryRouter>,
  );

describe("AdjustmentsPage — عكس تسوية مرحّلة", () => {

  beforeEach(() => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });
  beforeEach(() => {
    perms["retail:approve"] = true;
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/retail/adjustments/")) return Promise.resolve([posted, draft]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPostNoBody).mockReset();
    vi.mocked(apiPostNoBody).mockResolvedValue({ id: 23, number: "ADJ-00023", status: "POSTED" });
  });

  it("يعرض زر العكس على التسوية المرحّلة وحدها", async () => {
    renderPage();
    const buttons = await screen.findAllByRole("button", { name: "عكس" });
    expect(buttons).toHaveLength(1);
    expect(screen.getByText("ADJ-00021")).toBeInTheDocument();
    expect(screen.getByText("ADJ-00022")).toBeInTheDocument();
  });

  it("لا يعرض الزر لمن لا يملك retail:approve", async () => {
    perms["retail:approve"] = false;
    renderPage();
    await screen.findByText("ADJ-00021");
    expect(screen.queryByRole("button", { name: "عكس" })).toBeNull();
  });

  it("ينادي endpoint العكس على الخادم", async () => {
    renderPage();
    const [button] = await screen.findAllByRole("button", { name: "عكس" });
    fireEvent.click(button);
    await waitFor(() => expect(apiPostNoBody).toHaveBeenCalledWith("/retail/adjustments/21/reverse/"));
  });
});
