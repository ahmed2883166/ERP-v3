import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const authState = { user: { id: 1, username: "admin", role: "admin", company: 1, is_superuser: false } };

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPatch: vi.fn(),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: authState.user,
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));

import { apiGet, apiPatch } from "../../api";
import CompaniesPage from "../Companies";

const company = {
  id: 1,
  name: "شركة الاختبار",
  tax_number: "",
  phone: "",
  email: "",
  currency_code: "EGP",
  country: "EG",
  address: "",
  prevent_self_approval: true,
};

const mockedGet = vi.mocked(apiGet);

beforeEach(() => {
  mockedGet.mockReset();
  vi.mocked(apiPatch).mockReset();
  mockedGet.mockImplementation((path: string) => {
    if (path.startsWith("/core/companies")) return Promise.resolve([company]);
    return Promise.resolve([]);
  });
});

describe("شركة: إعداد منع الاعتماد الذاتي", () => {
  it("لا يعرض مفتاح التغيير لغير المشرف العام", async () => {
    authState.user = { ...authState.user, is_superuser: false };
    render(
      <MemoryRouter>
        <CompaniesPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText(/منع اعتماد المنشئ لمستنده:/)).toBeTruthy());
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("يعرض المفتاح للمشرف العام", async () => {
    authState.user = { ...authState.user, is_superuser: true };
    render(
      <MemoryRouter>
        <CompaniesPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByRole("checkbox")).toBeTruthy());
  });
});
