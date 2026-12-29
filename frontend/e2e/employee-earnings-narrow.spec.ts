import { expect, test } from "@playwright/test";

/**
 * بيان استحقاقات الموظفين على ٣٩٠px و١٢٨٠px: بلا تمرير أفقي وبلا خلية مقصوصة.
 *
 * الشكوى (٢٧ ديسمبر ٢٠٢٦): على الموبايل الجدول كان بيزحلق ٢٢px والصفحة كلها
 * بتتزحلق، وخلية الإجمالي بتخرج بره الشمال. القاعدة المشتركة في tables.css
 * (وضع الكروت + min-width:0 للأعمدة الرقمية) هي الحل المتجرّب في الشاشات
 * التانية، والفحص ده يثبت إن الشاشة بتحترمها.
 */

const USER = {
  id: 1,
  username: "e2e",
  first_name: "مراجع",
  role: "admin",
  is_superuser: true,
  is_owner: true,
  branch: 1,
  company: 1,
  must_change_password: false,
  mfa_enrolled: true,
};

const REPORT = {
  company: 1,
  date_from: "2027-01-01",
  date_to: "2027-01-31",
  basis: "cycles",
  branch_id: 1,
  branch_name: "الفرع الرئيسي",
  cycle_ids: [7],
  rows: [
    {
      employee_id: 1,
      employee_code: "E001",
      employee_name: "أحمد محمود عبد الرحمن السيد",
      basic: "12000.00",
      allowances: "1897.00",
      total: "13897.00",
      items: [{ name: "بدل سكن", amount: "1897.00" }],
    },
    {
      employee_id: 2,
      employee_code: "E002",
      employee_name: "منى سعيد إبراهيم",
      basic: "9000.00",
      allowances: "829.00",
      total: "9829.00",
      items: [],
    },
  ],
  totals: { basic: "21000.00", allowances: "2726.00", total: "23726.00", employee_count: 2 },
};

const FIXTURES: Array<{ match: RegExp; json: unknown }> = [
  { match: /\/reports\/employee-earnings\//, json: REPORT },
  { match: /\/hr\/employees\//, json: [] },
  { match: /\/core\/branches\//, json: [{ id: 1, name: "الفرع الرئيسي", is_main: true }] },
  { match: /\/core\/companies\//, json: [{ id: 1, name: "شركة الاختبار", currency_code: "EGP", country: "EG" }] },
];

async function mockApi(page: import("@playwright/test").Page) {
  await page.addInitScript((user) => {
    localStorage.setItem("erp_user", JSON.stringify(user));
    localStorage.setItem("erp_session", "1");
    localStorage.setItem("erp_token", "e2e-token");
    localStorage.setItem("erp_branch", "1");
  }, USER);
  await page.route("**/api/**", async (route) => {
    const url = route.request().url();
    if (url.includes("/permissions/me/")) {
      return route.fulfill({ json: { roles: ["admin"], permissions: [], company_permissions: [] } });
    }
    if (url.includes("/auth/me") || url.includes("/users/me")) return route.fulfill({ json: USER });
    for (const fixture of FIXTURES) {
      if (fixture.match.test(url)) return route.fulfill({ json: fixture.json });
    }
    if (route.request().method() !== "GET") return route.fulfill({ json: { id: 1 } });
    return route.fulfill({ json: { count: 0, results: [], next: null, previous: null } });
  });
}

async function metrics(page: import("@playwright/test").Page) {
  return page.evaluate(() => {
    const wrap = document.querySelector(".table-wrap") as HTMLElement | null;
    const table = document.querySelector("table.table") as HTMLTableElement | null;
    const clipped: string[] = [];
    // في وضع الكروت (الموبايل) الجدول display:block وخلاياه flex بعرض تلقائي،
    // و scrollWidth فيه يشمل الحشو فيعطي «قصًا» وهميًا. القياس الحقيقي هناك
    // هو تمرير الصفحة/الحاوية؛ القص يُقاس في وضع الجدول فقط.
    const cardMode = table ? getComputedStyle(table).display === "block" : false;
    if (table && !cardMode) {
      const headers = [...table.querySelectorAll("thead th")].map((th) => (th.textContent ?? "").trim());
      [...table.querySelectorAll("tbody tr")].slice(0, 2).forEach((row) => {
        [...row.querySelectorAll("td")].forEach((td, index) => {
          if (td.scrollWidth - td.clientWidth > 1) clipped.push(`${headers[index] ?? index}: ${td.scrollWidth - td.clientWidth}px`);
        });
      });
    }
    return {
      hasTable: Boolean(table),
      cardMode,
      wrapOverflow: wrap ? wrap.scrollWidth - wrap.clientWidth : 0,
      docOverflow: document.documentElement.scrollWidth - window.innerWidth,
      clipped,
    };
  });
}

for (const [width, height] of [
  [390, 844],
  [1280, 900],
] as const) {
  test(`بيان استحقاقات الموظفين على ${width}px: بلا تمرير أفقي`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await mockApi(page);
    await page.goto("/reports/employee-earnings", { waitUntil: "domcontentloaded" });
    await page.waitForSelector("table.table tbody tr", { timeout: 20_000 });
    await page.waitForTimeout(300);

    const result = await metrics(page);
    expect(result.hasTable, "الجدول لم يُرسم").toBe(true);
    if (!result.cardMode) {
      expect(result.clipped, `خلايا مقصوصة: ${result.clipped.join(" · ")}`).toEqual([]);
    }
    expect(result.wrapOverflow, "الجدول أوسع من حاويته").toBeLessThanOrEqual(0);
    expect(result.docOverflow, "الصفحة فيها تمرير أفقي").toBeLessThanOrEqual(0);
  });
}
