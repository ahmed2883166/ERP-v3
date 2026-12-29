// بند الخزينة ٥ (منخفض — شاشة): عنوان شاشة الشيكات كان يقول «بلا قيد» حتى مع
// تفعيل الشيكات المؤجلة، بينما القيود تُرحَّل عند الإصدار/الاستلام — نص ثابت
// يُضلّل المحاسب عن توقيت الأثر. العنوان الآن يتبع مفتاح الشركة.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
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
import ChequesPage from "../cheques/Cheques";

function mockCompany(postDatedEnabled: boolean) {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path === "/core/companies/1/") {
      return Promise.resolve({ id: 1, name: "شركة", post_dated_cheques_enabled: postDatedEnabled } as never);
    }
    if (path.startsWith("/cheques/cheques/due/")) {
      return Promise.resolve({
        due_today: [],
        overdue: [],
        due_soon: [],
        under_collection_overdue: [],
        under_collection: [],
        counts: {},
        has_next: {},
      } as never);
    }
    return Promise.resolve([] as never);
  });
}

beforeEach(() => {
  vi.mocked(apiGet).mockReset();
});

describe("عنوان شاشة الشيكات يتبع مفتاح المؤجل", () => {
  it("مع المؤجل مفعّلًا لا يقول «بلا قيد»", async () => {
    mockCompany(true);
    render(
      <MemoryRouter>
        <ChequesPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText(/الشيكات المؤجلة مفعّلة/)).toBeTruthy();
    expect(screen.queryByText(/تسجيل الشيكات بلا قيد/)).toBeNull();
  });

  it("ومع إطفائه يبقى النص الأصلي كما هو", async () => {
    mockCompany(false);
    render(
      <MemoryRouter>
        <ChequesPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText(/تسجيل الشيكات بلا قيد/)).toBeTruthy();
  });

  it("وفشل قراءة إعداد الشركة لا يكسر الشاشة", async () => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path === "/core/companies/1/") return Promise.reject(new Error("403"));
      if (path.startsWith("/cheques/cheques/due/")) {
        return Promise.resolve({
          due_today: [],
          overdue: [],
          due_soon: [],
          under_collection_overdue: [],
          under_collection: [],
          counts: {},
          has_next: {},
        } as never);
      }
      return Promise.resolve([] as never);
    });
    render(
      <MemoryRouter>
        <ChequesPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText(/تسجيل الشيكات بلا قيد/)).toBeTruthy();
  });
});
