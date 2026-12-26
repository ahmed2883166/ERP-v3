// إثبات: شاشة النسخ تقرأ الحالة من `backup_health` بعد إزالة الحقول القديمة
// من رد مدير النسخ الفرعي — وإلا يفتحها فلا يرى أي حالة نسخ.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiGetPage: vi.fn(async () => ({ count: 0, next: null, previous: null, results: [] })),
    apiPost: vi.fn(),
    apiDownload: vi.fn(),
    apiDownloadServerNamed: vi.fn(),
  };
});
const ctx = vi.hoisted(() => ({
  isSuperuser: false,
  perms: ["backup:view", "backup:manage"] as string[],
}));
vi.mock("../../../auth", () => ({
  useAuth: () => ({
    user: {
      id: 2,
      username: "backup-admin",
      role: "manager",
      company: 1,
      is_superuser: ctx.isSuperuser,
    },
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../../../permissions", () => ({
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: (code: string) => ctx.perms.includes(code),
  }),
}));

import { apiGet } from "../../../api";
import BackupPage from "../Backup";

const get = vi.mocked(apiGet);

function mockStatus(status: Record<string, unknown>) {
  get.mockImplementation((path: string) => {
    if (path === "/backup/status/") return Promise.resolve(status as never);
    return Promise.resolve([] as never);
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  ctx.isSuperuser = false;
  ctx.perms = ["backup:view", "backup:manage"];
});

describe("حالة النسخ من backup_health", () => {
  it("تعرض الوجهة الثانية والمجدول من backup_health وحدها", async () => {
    mockStatus({
      // مدير نسخ فرعي: بلا system_admin وبلا الحقول القديمة.
      system_admin: false,
      auto_backups: [],
      backup_health: {
        secondary: {
          secondary_dir: "/mnt/backup2",
          warning: null,
          last_status: "OK",
          last_error: "",
          last_at: "2026-12-16T22:00:00Z",
        },
        scheduler: {
          configured: true,
          active_schedules: 1,
          setup_ok: true,
          overdue: false,
          failed_schedules: 0,
          last_run_at: "2026-12-16T22:00:00Z",
          last_status: "OK",
          last_error: "",
          last_success_at: "2026-12-16T22:00:00Z",
          next_due_at: "2026-12-17T22:00:00Z",
          command: "python manage.py run_scheduled_backups",
          setup_hint: "شغّل المجدول كل ساعة.",
        },
      },
    });

    render(
      <MemoryRouter initialEntries={["/backup"]}>
        <BackupPage />
      </MemoryRouter>,
    );

    expect(await screen.findByText(/آخر نسخة ثانية/)).toBeTruthy();
    expect(screen.getAllByText(/ناجحة/).length).toBeGreaterThan(0);
    expect(screen.getByText(/المجدول يعمل/)).toBeTruthy();
  });

  it("بلا backup_health وبلا الحقول القديمة تعرض حالة افتراضية بلا كسر", async () => {
    mockStatus({ system_admin: false, auto_backups: [] });

    render(
      <MemoryRouter initialEntries={["/backup"]}>
        <BackupPage />
      </MemoryRouter>,
    );

    expect(
      await screen.findByText(/لا توجد وجهة نسخة ثانية مضبوطة/),
    ).toBeTruthy();
  });

  it("خادم قديم يرسل الحقول القديمة فقط: تبقى الشاشة تعمل", async () => {
    mockStatus({
      system_admin: false,
      auto_backups: [],
      secondary: {
        secondary_dir: "/mnt/old",
        warning: null,
        last_status: "FAILED",
        last_error: "القرص غير متاح",
        last_at: null,
      },
    });

    render(
      <MemoryRouter initialEntries={["/backup"]}>
        <BackupPage />
      </MemoryRouter>,
    );

    expect(await screen.findByText(/آخر نسخة ثانية/)).toBeTruthy();
    expect(screen.getAllByText(/فاشلة/).length).toBeGreaterThan(0);
    expect(screen.getByText(/القرص غير متاح/)).toBeTruthy();
  });
});

describe("صلاحية تنزيل النسخة", () => {
  it("مشرف عام بلا backup:download لا يرى أزرار التحميل", async () => {
    ctx.isSuperuser = true; // مشرف عام، لكن بلا backup:download
    mockStatus({
      system_admin: true,
      auto_backups: [
        {
          filename: "backup-1.zip",
          size: 1024,
          created_at: "2026-12-16T10:00:00Z",
          download_url: "/backup/files/1/",
        },
      ],
    });

    render(
      <MemoryRouter initialEntries={["/backup"]}>
        <BackupPage />
      </MemoryRouter>,
    );

    // الخادم يشترط backup:download؛ الزر كان يظهر ثم يأخذ 403.
    expect(await screen.findByText("backup-1.zip")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "تحميل" })).toBeNull();
  });

  it("وبالصلاحية يظهر الزر", async () => {
    ctx.isSuperuser = true;
    ctx.perms = ["backup:view", "backup:manage", "backup:download"];
    mockStatus({
      system_admin: true,
      auto_backups: [
        {
          filename: "backup-2.zip",
          size: 1024,
          created_at: "2026-12-16T10:00:00Z",
          download_url: "/backup/files/2/",
        },
      ],
    });

    render(
      <MemoryRouter initialEntries={["/backup"]}>
        <BackupPage />
      </MemoryRouter>,
    );

    expect(await screen.findByRole("button", { name: "تحميل" })).toBeTruthy();
  });

  it("تعرض مكان النسخ الفعلي وتجربة الاستعادة المستحقة لما يرسلهم الخادم", async () => {
    // العيب: الحقلان كانا في رد الخادم ولا يمرّان من readBackupHealth،
    // فما كانش فيه حاجة تقول إن النسخ اتنقلت بره مجلد البرنامج أو إن
    // تجربة الاستعادة وقفت.
    mockStatus({
      system_admin: false,
      auto_backups: [],
      backup_health: {
        scheduler: {
          configured: true,
          active_schedules: 1,
          setup_ok: true,
          overdue: false,
          failed_schedules: 0,
          last_run_at: "2026-12-26T02:00:00Z",
          last_status: "OK",
          last_error: "",
          last_success_at: "2026-12-26T02:00:41Z",
          next_due_at: "2026-12-27T02:00:00Z",
          command: "erp-backend.exe run_scheduled_backups",
          setup_hint: "شغّل المجدول كل ساعة.",
          backup_dir: "C:\\ProgramData\\Admrail\\Backups",
          backup_dir_configured: "C:\\ERP-v3\\backups",
          backup_dir_moved: true,
          backup_dir_message: "مجلد النسخ جوه مجلد البرنامج — النسخ بتتحفظ في ProgramData.",
          restore_trial_due: true,
          restore_trial_age_days: 34,
          restore_trial_message: "آخر تجربة استعادة ناجحة من 34 يوم — التجربة المفروض تتكرر كل 30 يوم.",
        },
      },
    });

    render(
      <MemoryRouter initialEntries={["/backup"]}>
        <BackupPage />
      </MemoryRouter>,
    );

    expect(await screen.findByText(/النسخ بتتحفظ في ProgramData/)).toBeTruthy();
    expect(screen.getByText(/المفروض تتكرر كل 30 يوم/)).toBeTruthy();
  });
});
