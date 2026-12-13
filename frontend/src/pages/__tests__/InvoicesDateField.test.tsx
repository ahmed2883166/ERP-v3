// شاشة «فاتورة بيع جديدة»: تاريخ الفاتورة ظاهر بقيمة اليوم (كان غير موجود).
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
    apiPatch: vi.fn(),
    apiDelete: vi.fn(),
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

import { apiGet } from "../../api";
import { isoToDMYInput } from "../../dates";
import { today } from "../commercial";
import InvoicesPage from "../Invoices";

describe("InvoicesPage — تاريخ الفاتورة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/currency/list/")) {
        return Promise.resolve({ base_currency: { id: 1, code: "EGP", name_ar: "جنيه" }, currencies: [] });
      }
      return Promise.resolve([]);
    });
  });

  it("يعرض حقل تاريخ بقيمة اليوم", async () => {
    render(
      <MemoryRouter initialEntries={["/retail/invoices/new"]}>
        <InvoicesPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText("تاريخ الفاتورة")).toBeTruthy();
    expect(screen.getByDisplayValue(isoToDMYInput(today()))).toBeTruthy();
  });
});
