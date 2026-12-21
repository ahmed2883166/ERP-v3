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
  };
});
vi.mock("../../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 7, is_superuser: true },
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
    hasPerm: (code: string) => ["backup:view", "backup:manage", "backup:download"].includes(code),
  }),
}));

import { apiGet, apiGetPage } from "../../../api";
import BackupPage from "../Backup";

const MISSING_MEDIA =
  "المرفقات: مجلد المرفقات غير موجود (/srv/erp/media) — لم تُضمَّن أي مرفقات.";
const MISSING_LICENSE = "الترخيص: لا يوجد ملف ترخيص على هذا السيرفر (ERP_LICENSE_FILE).";

const readiness = (complete: boolean) => ({
  format: "erp-v3-backup-package",
  includes: { database: true, media: complete, keys: true, license: complete },
  media: { files: complete ? 12 : 0, bytes: complete ? 4096 : 0 },
  complete,
  missing: complete ? [] : [MISSING_MEDIA, MISSING_LICENSE],
  warning: complete
    ? null
    : ["تحذير: هذه النسخة غير مكتملة — ليست كل ما تحتاجه لاستعادة كاملة.", `• ${MISSING_MEDIA}`, `• ${MISSING_LICENSE}`].join(
        "\n",
      ),
  backup_key_included: false,
  backup_key_note: "مفتاح تشفير النسخة (BACKUP_ENCRYPTION_KEY) لا يُضمَّن داخل الحزمة عمدًا.",
});

const runWith = (complete: boolean, id = 1) => ({
  id,
  filename: "erp-v3-scheduled-backup-c7-20261219_020000_000000-abcdef01.dump",
  size_bytes: 1024,
  status: "OK",
  status_display: "ناجحة",
  error: "",
  package: {
    format: "erp-v3-backup-package",
    complete,
    parts: { database: { included: true, files: 1, bytes: 100 } },
    missing: complete ? [] : [MISSING_LICENSE],
  },
  started_at: "2026-12-19T02:00:00",
  finished_at: "2026-12-19T02:00:05",
});

function mockApi(packageReadiness: ReturnType<typeof readiness> | null, runs: unknown[] = []) {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.includes("/backup/status/")) {
      return Promise.resolve({
        database: "erp_v3",
        host: "localhost",
        size_bytes: 2048,
        pg_tools: { pg_dump: true, pg_restore: true },
        system_admin: true,
        auto_backups: [],
        secondary: null,
        scheduler: null,
        package: packageReadiness,
      });
    }
    if (path.includes("/backup/schedules/")) return Promise.resolve([]);
    if (path.includes("/backup/previous-databases/")) return Promise.resolve({ previous_databases: [] });
    return Promise.reject(new Error(`unexpected ${path}`));
  });
  vi.mocked(apiGetPage).mockImplementation((path: string) => {
    if (path.includes("/backup/runs/"))
      return Promise.resolve({ count: runs.length, next: null, previous: null, results: runs } as never);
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

describe("BackupPage — تحذير الحزمة الناقصة", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("حزمة ناقصة: تحذير صريح يقول ما الناقص، لا سطر مبهم", async () => {
    mockApi(readiness(false));
    renderPage();
    await screen.findByText("تحذير: النسخة الحالية غير مكتملة.");
    expect(screen.getByText(/المرفقات: مجلد المرفقات غير موجود/)).toBeTruthy();
    expect(screen.getByText(/الترخيص: لا يوجد ملف ترخيص/)).toBeTruthy();
    expect(screen.getByText(/BACKUP_ENCRYPTION_KEY/)).toBeTruthy();
  });

  it("حزمة كاملة: لا تحذير ناقص، ويُذكر ما تشمله النسخة", async () => {
    mockApi(readiness(true));
    renderPage();
    await screen.findByText(/النسخة تشمل قاعدة البيانات والمرفقات/);
    expect(screen.queryByText("تحذير: النسخة الحالية غير مكتملة.")).toBeNull();
  });

  it("سجل التشغيل: سطر لكل نسخة ناقصة يسمّي ما غاب", async () => {
    mockApi(readiness(true), [runWith(false, 1), runWith(true, 2)]);
    renderPage();
    await screen.findByText(/الحزمة ناقصة:/);
    expect(screen.getByText(new RegExp(MISSING_LICENSE.slice(0, 20)))).toBeTruthy();
    await screen.findByText(/الحزمة كاملة: قاعدة البيانات \+ المرفقات/);
  });
});
