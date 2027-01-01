import { expect, test } from "@playwright/test";
import path from "node:path";

/**
 * شاشة «نسخة احتياطية للشركة» (/backup/company): عمود الإجراءات عند ١٤٠٠px و١٢٨٠px.
 *
 * بند م١٢ في «إعادة فحص الجزء ب» (٢٧ ديسمبر ٢٠٢٦): عمود إجراءات النسخ مقصوص
 * عند 1400px. الشاشة كانت تعرض ثلاثة أزرار (تنزيل · استرجاع · حذف) كلها ظاهرة
 * في خلية واحدة، فيزيد عرض العمود عن حصته وينقصّ آخرها.
 *
 * الإصلاح: ثلاثة إجراءات = إجراءان ظاهران + «حذف» داخل زر «…» (معيار الجداول §8)،
 * فبقى عرض الخلية في حدود حصتها. الفحص يمنع رجوع العيب: كل زرار ظاهر جوّه عرض
 * النافذة، مفيش تمرير أفقي على مستوى الصفحة، و«حذف» يوصل من القائمة.
 */

const OUT = path.resolve(process.cwd(), "e2e/shots");

const USER = {
  id: 1,
  username: "admin",
  first_name: "مدير",
  role: "admin",
  is_superuser: true,
  is_owner: true,
  branch: 1,
  company: { id: 1, name: "شركة الاختبار" },
  must_change_password: false,
  mfa_enrolled: true,
};

const PERMS = ["backup:view", "backup:manage", "backup:download", "core:branch_all"];

const ROWS = [
  {
    id: 1,
    filename: "company-backup-2026-12-31-0230-full.dump.enc",
    size_bytes: 12345678,
    size_display: "12.3 MB",
    rows_count: 12345,
    files_count: 42,
    status: "OK",
    status_display: "ناجحة",
    error: "",
    created_by_name: "مدير النظام",
    created_at: "2026-12-31T02:30:00+02:00",
    restored_at: null,
    download_url: "#",
  },
  {
    id: 2,
    filename: "company-backup-2026-12-30-0230-full.dump.enc",
    size_bytes: 12340000,
    size_display: "12.3 MB",
    rows_count: 12000,
    files_count: 40,
    status: "FAILED",
    status_display: "فاشلة",
    error: "pg_dump: error: connection to server failed: password authentication failed for user \"erp\"",
    created_by_name: "مدير النظام",
    created_at: "2026-12-30T02:30:00+02:00",
    restored_at: null,
    download_url: "#",
  },
];

async function openCompanyBackups(page: import("@playwright/test").Page, width: number) {
  await page.setViewportSize({ width, height: 1000 });
  await page.addInitScript(
    ([user, perms]) => {
      localStorage.setItem("erp_user", JSON.stringify(user));
      localStorage.setItem("erp_session", "1");
      localStorage.setItem("erp_token", "e2e-token");
      localStorage.setItem("erp_branch", "1");
      (window as unknown as { __E2E_PERMS__: string[] }).__E2E_PERMS__ = perms as string[];
    },
    [USER, PERMS] as const,
  );
  await page.route("**/api/**", async (route) => {
    const url = route.request().url();
    if (url.includes("/permissions/me/"))
      return route.fulfill({ json: { roles: ["admin"], permissions: PERMS, company_permissions: PERMS } });
    if (url.includes("/auth/me") || url.includes("/users/me")) return route.fulfill({ json: USER });
    if (url.includes("/backup/company-backups/")) return route.fulfill({ json: { results: ROWS } });
    if (url.includes("/backup/status/"))
      return route.fulfill({
        json: { database: "erp_v3", host: "localhost", pg_tools: true, system_admin: true, auto_backups: [], package: null },
      });
    return route.fulfill({ json: { count: 0, results: [], next: null, previous: null } });
  });
  await page.goto("/backup/company", { waitUntil: "domcontentloaded" });
  await page.getByText("النسخ السابقة").first().waitFor();
}

for (const width of [1400, 1280]) {
  test(`أزرار إجراءات النسخة تظهر كاملة عند ${width}px`, async ({ page }) => {
    await openCompanyBackups(page, width);

    const actions = page.locator("td.row-actions");
    expect(await actions.count()).toBe(2);
    await actions.first().scrollIntoViewIfNeeded();

    // كل زرار ظاهر داخل خلية الإجراءات لازم يكون جوّه عرض النافذة بالكامل.
    const buttons = page.locator("td.row-actions button");
    const count = await buttons.count();
    expect(count).toBeGreaterThan(0);
    for (let i = 0; i < count; i += 1) {
      const box = await buttons.nth(i).boundingBox();
      expect(box, `زرار إجراءات ${i} غير مرسوم`).not.toBeNull();
      expect(box!.x).toBeGreaterThanOrEqual(-1);
      expect(box!.x + box!.width).toBeLessThanOrEqual(width + 1);
    }

    // مفيش تمرير أفقي على مستوى الصفحة (قرار ٢٨/١٢: سكرول واحد فقط).
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(1);

    await page.screenshot({ path: path.join(OUT, `company-backup-actions-${width}.png`) });
  });
}

test("«حذف» يوصل من قائمة الإجراءات", async ({ page }) => {
  await openCompanyBackups(page, 1400);
  const firstRow = page.locator("tbody tr").first();
  await firstRow.locator(".row-actions button").last().click();
  const menu = page.locator(".row-actions-pop");
  await expect(menu).toBeVisible();
  await expect(menu.getByRole("button", { name: "حذف" })).toBeVisible();
  await page.screenshot({ path: path.join(OUT, "company-backup-actions-menu.png") });
});
