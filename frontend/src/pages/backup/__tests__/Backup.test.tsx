import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiGetPage: vi.fn(async () => ({ count: 0, next: null, previous: null, results: [] })),
    apiPost: vi.fn(),
  };
});
const actor = vi.hoisted(() => ({ superuser: true, canManage: true }));
vi.mock("../../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 7, is_superuser: actor.superuser },
    token: "test",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../../../permissions", () => ({
  usePermissions: () => ({
    roles: ["admin"],
    permissions: ["backup:view", "backup:manage", "backup:download"],
    loading: false,
    // الخادم يشترط backup:download لتنزيل النسخة الكاملة، فالمشرف العام في
    // هذا الاختبار يملكها (مشرف بلا الصلاحية له اختبار مستقل).
    hasPerm: (code: string) =>
      code === "backup:view" ||
      code === "backup:download" ||
      (code === "backup:manage" && actor.canManage),
  }),
}));

import { apiGet, apiPost } from "../../../api";
import BackupPage from "../Backup";

const statusPayload = (systemAdmin: boolean) => ({
  ...(systemAdmin ? { database: "erp_v3", host: "localhost", size_bytes: 2048, pg_tools: { pg_dump: true, pg_restore: true } } : {}),
  system_admin: systemAdmin,
  auto_backups: systemAdmin
    ? [
        {
          filename: "erp-v3-auto-backup-20261209_120000_000000-abcdef01.dump",
          size: 1024,
          created_at: "2026-12-09T12:00:00",
          download_url: "/backup/auto/erp-v3-auto-backup-20261209_120000_000000-abcdef01.dump/",
        },
      ]
    : [],
  secondary: null,
  scheduler: null,
});

function mockApi(systemAdmin: boolean) {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.includes("/backup/status/")) return Promise.resolve(statusPayload(systemAdmin));
    if (path.includes("/backup/schedules/")) return Promise.resolve([]);
    if (path.includes("/backup/previous-databases/")) return Promise.resolve({ previous_databases: [] });
    if (path.includes("/backup/runs/")) return Promise.resolve([]);
    return Promise.reject(new Error(`unexpected ${path}`));
  });
}

function renderPage() {
  return render(
    <MemoryRouter>
      <BackupPage />
    </MemoryRouter>,
  );
}

describe("BackupPage — أزرار تتجاوز الفرع", () => {
  beforeEach(() => {
    actor.superuser = true;
    actor.canManage = true;
    vi.clearAllMocks();
  });

  it("دور فرعي (system_admin = false): التنزيل والاستعادة والتصفير مخفية", async () => {
    mockApi(false);
    renderPage();
    await screen.findByText("صلاحية محدودة");
    expect(screen.queryByRole("button", { name: "تحميل نسخة احتياطية" })).toBeNull();
    expect(screen.queryByText("استعادة نسخة احتياطية")).toBeNull();
    expect(screen.queryByText("تصفير البرنامج — منطقة خطر")).toBeNull();
    expect(screen.queryByRole("button", { name: "إضافة جدول" })).toBeNull();
    expect(screen.queryByText("erp_v3")).not.toBeInTheDocument();
    expect(screen.getByText("النسخ المجدولة")).toBeInTheDocument();
  });

  it("المشرف العام يرى التنزيل والاستعادة والتصفير والجداول", async () => {
    mockApi(true);
    renderPage();
    await screen.findByRole("button", { name: "تحميل نسخة احتياطية" });
    expect(screen.getByText("استعادة نسخة احتياطية")).toBeInTheDocument();
    expect(screen.getByText("تصفير البرنامج — منطقة خطر")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "إضافة جدول" })).toBeInTheDocument();
  });

  it("يحتفظ مدير الشركة بالجداول والتصفير ولا يرى تنزيل القاعدة الكاملة أو استعادتها", async () => {
    actor.superuser = false;
    mockApi(true);
    renderPage();
    expect(await screen.findByRole("button", { name: "إضافة جدول" })).toBeVisible();
    expect(screen.getByText("تصفير البرنامج — منطقة خطر")).toBeVisible();
    expect(screen.queryByRole("button", { name: /تحميل/ })).not.toBeInTheDocument();
    expect(screen.queryByText("استعادة نسخة احتياطية")).not.toBeInTheDocument();
  });

  it("دور العرض يرى الجداول والحالة دون بيانات البنية أو أزرار الكتابة", async () => {
    actor.superuser = false;
    actor.canManage = false;
    mockApi(false);
    renderPage();
    expect(await screen.findByText("النسخ المجدولة")).toBeVisible();
    expect(screen.queryByText("erp_v3")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "إضافة جدول" })).not.toBeInTheDocument();
    expect(screen.queryByText("تصفير البرنامج — منطقة خطر")).not.toBeInTheDocument();
  });

  it("إضافة جدول ترسل company مع الطلب", async () => {
    mockApi(true);
    vi.mocked(apiPost).mockResolvedValue({});
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "إضافة جدول" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalled());
    const [path, body] = vi.mocked(apiPost).mock.calls[0];
    expect(path).toBe("/backup/schedules/");
    expect(body).toMatchObject({ company: 7, frequency: "daily", time_of_day: "02:00" });
  });
});
