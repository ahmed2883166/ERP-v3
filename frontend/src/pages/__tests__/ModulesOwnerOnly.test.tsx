// تفعيل الوحدات بيد مالك الشركة وحده: الواجهة تعطّل الزر وتوضح السبب.
// الخادم هو الحكم (403 لغير المالك) — هذا الاختبار يغطي التوضيح في الواجهة فقط.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

type TestUser = { id: number; username: string; company: number; is_owner?: boolean; is_superuser?: boolean };
const userRef: { current: TestUser } = { current: { id: 1, username: "owner", company: 1, is_owner: true } };

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: userRef.current,
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
// مدير الشركة: كل الصلاحيات + كل الفروع — وبرضه مش مالك.
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import { apiGet, apiPost } from "../../api";
import ModulesPage from "../Modules";

const MODULES = [
  {
    code: "restaurant",
    name_ar: "مطعم",
    name_en: "Restaurant",
    description_ar: "شاشات المطعم",
    is_core: false,
    is_active: false,
    activity: "restaurant",
    version: "1.0",
  },
  {
    code: "backup",
    name_ar: "النسخ الاحتياطي",
    name_en: "Backup",
    description_ar: "",
    is_core: true,
    is_active: true,
    version: "1.0",
  },
];

function renderPage() {
  return render(
    <MemoryRouter>
      <ModulesPage />
    </MemoryRouter>,
  );
}

describe("ModulesPage — التفعيل بإيد المالك", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    (apiGet as unknown as ReturnType<typeof vi.fn>).mockResolvedValue(MODULES);
    userRef.current = { id: 1, username: "owner", company: 1, is_owner: true };
  });

  it("حساب المالك يرى زر التفعيل مفعّلًا وبلا تنبيه", async () => {
    renderPage();
    const button = await screen.findByRole("button", { name: "تفعيل" });
    expect((button as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByText(/من صلاحية حساب مالك الشركة وحده/)).toBeNull();
  });

  it("مدير الشركة (بكل الصلاحيات) يرى الزر معطّلًا مع سبب واضح", async () => {
    userRef.current = { id: 2, username: "manager", company: 1, is_owner: false };
    renderPage();
    const button = await screen.findByRole("button", { name: "التفعيل بإيد المالك" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/من صلاحية حساب مالك الشركة وحده/)).toBeTruthy();
  });

  it("مدير الشركة لا يرسل أي طلب تفعيل عند الضغط", async () => {
    userRef.current = { id: 2, username: "manager", company: 1, is_owner: false };
    renderPage();
    const button = await screen.findByRole("button", { name: "التفعيل بإيد المالك" });
    fireEvent.click(button);
    await waitFor(() => expect(apiPost).not.toHaveBeenCalled());
  });
});
