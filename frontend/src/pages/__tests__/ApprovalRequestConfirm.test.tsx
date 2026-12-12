// S9-03: اعتماد طلب موافقة يحتاج تأكيدًا صريحًا يعرض نوع الطلب والمبلغ.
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
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import { apiGet, apiPostNoBody } from "../../api";
import { RequestsPage } from "../approvals/Requests";

const pendingRequest = {
  id: 9,
  doc_type: "PURCHASE_INVOICE",
  document_id: 12,
  document_number: "PI-0007",
  requested_amount: "1250.00",
  discount_pct: null,
  discount_amount: null,
  reason: "فاتورة شراء تتجاوز حد الاعتماد",
  snapshot: {},
  status: "PENDING",
  rejection_reason: "",
  requested_by_name: "منشئ الطلب",
  approved_by_name: null,
  created_at: "2026-12-12T09:00:00",
};

describe("RequestsPage — تأكيد الاعتماد", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiGet).mockResolvedValue([pendingRequest]);
    vi.mocked(apiPostNoBody).mockReset();
    vi.mocked(apiPostNoBody).mockResolvedValue(pendingRequest);
    vi.spyOn(window, "confirm").mockReset();
  });

  it("لا تعتمد عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    render(
      <MemoryRouter initialEntries={["/approvals/requests"]}>
        <RequestsPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "اعتماد" }));
    expect(window.confirm).toHaveBeenCalledTimes(1);
    expect(apiPostNoBody).not.toHaveBeenCalled();
  }, 30000);

  it("تعرض نوع الطلب والمبلغ في نص التأكيد ثم تعتمد", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    render(
      <MemoryRouter initialEntries={["/approvals/requests"]}>
        <RequestsPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "اعتماد" }));
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/approvals/requests/9/approve/"),
    );
    const text = vi.mocked(window.confirm).mock.calls[0][0] as string;
    expect(text).toContain("فاتورة شراء");
    expect(text).toContain("PI-0007");
    expect(text).toContain("1,250.00");
  }, 30000);
});
