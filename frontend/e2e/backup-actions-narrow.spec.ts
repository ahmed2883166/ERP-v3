import { expect, test } from "@playwright/test";
import path from "node:path";

/**
 * جدول «النسخ المجدولة» في شاشة النسخ: عمود «إجراءات» على ١٤٠٠px و١٢٨٠px.
 *
 * الشكوى (مراجعة ٢٧ ديسمبر ٢٠٢٦): أزرار «تفعيل/تعديل/حذف» كانت بتتقصّ عند
 * ١٤٠٠px. السبب كان `.table-wrap` بيمرّر نفسه أفقيًا مع `scrollbar-gutter`
 * في RTL، فيُقتطع طرف العمود الأخير. اتصلح في ٢٨/١٢ (`.table-wrap` بقى
 * `overflow: visible` والحاوية الداخلية هي اللي بتمرّر) — والفحص ده يمنع
 * رجوع العيب: كل زرار إجراءات لازم يكون جوّه عرض النافذة بالكامل، ومفيش
 * تمرير أفقي على مستوى الصفحة.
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
  company: 1,
  must_change_password: false,
  mfa_enrolled: true,
};
const PERMS = ["backup:view", "backup:manage", "backup:download", "core:branch_all"];

const SCHEDULES = [1, 2].map((i) => ({
  id: i,
  frequency: i === 1 ? "daily" : "weekly",
  frequency_display: i === 1 ? "يومي" : "أسبوعي",
  weekday_display: i === 1 ? "" : "الجمعة",
  time_of_day: "02:30",
  keep_n: 14,
  last_run_at: "2026-12-29T02:30:00+02:00",
  last_success_at: "2026-12-29T02:31:00+02:00",
  next_due_at: "2026-12-30T02:30:00+02:00",
  is_active: true,
  consecutive_failures: 0,
  last_error: null,
  overdue: false,
}));

// صف فاشل برسالة خطأ طويلة: أوسع حالة واقعية للخلية — هي اللي كانت بتقصّ
// العمود في الشكوى الأصلية.
SCHEDULES.push({
  ...SCHEDULES[0],
  id: 3,
  frequency_display: "أسبوعي",
  weekday_display: "الجمعة",
  consecutive_failures: 3,
  last_error: "pg_dump: error: connection to server at \"127.0.0.1\", port 5432 failed: FATAL: password authentication failed",
  overdue: true,
});

async function openBackup(page: import("@playwright/test").Page, width: number) {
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
    if (url.includes("/backup/status/"))
      return route.fulfill({
        json: {
          database: "erp_v3",
          host: "localhost",
          pg_tools: true,
          system_admin: true,
          auto_backups: [],
          package: null,
        },
      });
    if (url.includes("/backup/schedules/")) return route.fulfill({ json: SCHEDULES });
    return route.fulfill({ json: { count: 0, results: [], next: null, previous: null } });
  });
  await page.goto("/backup", { waitUntil: "domcontentloaded" });
  await page.getByText("النسخ المجدولة").first().waitFor();
}

for (const width of [1400, 1280]) {
  test(`أزرار إجراءات النسخ كاملة عند ${width}px`, async ({ page }) => {
    await openBackup(page, width);
    const table = page.locator("table", { hasText: "الجدول" }).first();
    await table.scrollIntoViewIfNeeded();

    const actions = page.locator("td .row-actions");
    const count = await actions.count();
    expect(count).toBeGreaterThan(0);
    for (let i = 0; i < count; i += 1) {
      const box = await actions.nth(i).boundingBox();
      expect(box, `خلية إجراءات ${i} غير مرسومة`).not.toBeNull();
      expect(box!.x).toBeGreaterThanOrEqual(0);
      expect(box!.x + box!.width).toBeLessThanOrEqual(width + 1);
    }

    // ومفيش تمرير أفقي على مستوى الصفحة (قرار ٢٨/١٢: سكرول واحد فقط).
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(1);

    await page.screenshot({ path: path.join(OUT, `backup-actions-${width}.png`) });
  });
}
