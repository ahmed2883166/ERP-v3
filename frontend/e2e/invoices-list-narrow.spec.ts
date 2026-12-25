import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/**
 * قائمة فواتير البيع على شاشة ١٠٢٤px: العمود الرقمي واسم العميل.
 *
 * الشكوى (٢٤ ديسمبر ٢٠٢٦): بعد حفظ فاتورة، قائمة الفواتير على شاشة المستخدم
 * (١٠٢٤px) كان عمود «العميل» بينضغط لصفر، فينكسر اسم العميل حرفًا تحت حرف
 * ويرتفع الصف لعشرين سطرًا، وعمود «الإجمالي» بيتقصّ طرفه.
 *
 * السبب: عروض الأعمدة الثابتة (٤٥rem) كانت تتجاوز عرض الحاوية (٦٦٨px)،
 * والجدول table-layout: fixed يعطي العجز كله للعمود المرن، وoverflow-wrap:
 * anywhere يجعل أصغر عرض ممكن للخلية حرفًا واحدًا.
 *
 * الفحص يثبت الثلاثة: العميل له عرض مقروء، لا خلية مقصوصة، ولا تمرير أفقي.
 * كل الشاشات الأخرى مشمولة بالقاعدة المشتركة في tables.css وDataTable.
 */

const OUT = path.resolve(process.cwd(), "e2e/shots");
const CHANNEL = process.env.PW_CHANNEL;

test.use(CHANNEL ? { channel: CHANNEL } : {});

function permissionCodes(): string[] {
  const out = new Set<string>();
  const walk = (dir: string) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === "__tests__" || entry.name === "node_modules") continue;
        walk(full);
      } else if (/\.tsx?$/.test(entry.name) && !entry.name.endsWith(".test.tsx")) {
        const text = fs.readFileSync(full, "utf8");
        for (const m of text.matchAll(/(?:hasPerm|hasCompanyPerm)\(\s*"([\w:]+)"/g)) out.add(m[1]);
        for (const m of text.matchAll(/perms=\{\[([^\]]+)\]/g)) {
          for (const c of m[1].matchAll(/"([\w:]+)"/g)) out.add(c[1]);
        }
        for (const m of text.matchAll(/perm="([\w:]+)"/g)) out.add(m[1]);
      }
    }
  };
  walk(path.resolve(process.cwd(), "src"));
  return [...out];
}

const PERMS = permissionCodes();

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

/** نفس شكل الصفوف اللي ظهرت عند المستخدم: مسودة، ومرحّلة، ومعكوسة. */
const INVOICES = [
  {
    id: 2,
    number: "مسودة #2",
    invoice_date: "2026-12-24",
    due_date: "2026-12-24",
    customer_name: "محمد عبد الرحمن للعمالة",
    customer: 1,
    branch_name: "الفرع الرئيسي",
    total: "456.00",
    subtotal: "456.00",
    tax_total: "0.00",
    paid_amount: "0.00",
    remaining_amount: "456.00",
    status: "DRAFT",
    payment_status: "UNPAID",
    lines: [],
  },
  {
    id: 1,
    number: "INV-00001",
    invoice_date: "2026-12-22",
    due_date: "2026-12-22",
    customer_name: "شركة النيل للتجارة والتوريدات العمومية",
    customer: 2,
    branch_name: "الفرع الرئيسي",
    total: "171.00",
    subtotal: "171.00",
    tax_total: "0.00",
    paid_amount: "0.00",
    remaining_amount: "171.00",
    status: "REVERSED",
    payment_status: "UNPAID",
    lines: [],
  },
  {
    id: 3,
    number: "INV-00002",
    invoice_date: "2026-12-23",
    due_date: "2026-12-23",
    customer_name: "مؤسسة الدلتا للمقاولات والتوريدات",
    customer: 3,
    branch_name: "الفرع الرئيسي",
    total: "1234567.89",
    subtotal: "1234567.89",
    tax_total: "0.00",
    paid_amount: "500000.00",
    remaining_amount: "734567.89",
    status: "POSTED",
    payment_status: "PARTIAL",
    lines: [
      {
        id: 1,
        product: 1,
        product_name: "صنف تجريبي طويل الاسم لقياس التفاف النص في الجدول",
        unit_name: "كرتونة",
        quantity: "12.000",
        unit_price: "123456.78",
        line_total: "1481481.36",
        discount_amount: "0.00",
        tax_rate: "14.00",
      },
    ],
  },
];

const FIXTURES: Array<{ match: RegExp; json: unknown }> = [
  { match: /\/retail\/invoices\/\d+\//, json: INVOICES[2] },
  { match: /\/retail\/invoices\/\?/, json: { count: INVOICES.length, results: INVOICES, next: null, previous: null } },
  { match: /\/retail\/invoices\/next-number\//, json: { next_number: "INV-00003" } },
  {
    match: /\/partners\/customers\//,
    json: [
      { id: 1, name: "محمد عبد الرحمن للعمالة", opening_balance: "0.00", credit_limit: "0.00", discount_percent: "0.00", discount_fixed: "0.00", outstanding: "456.00", credit_status: "ok" },
      { id: 2, name: "شركة النيل للتجارة والتوريدات العمومية", opening_balance: "0.00", credit_limit: "0.00", discount_percent: "0.00", discount_fixed: "0.00", outstanding: "0.00", credit_status: "ok" },
    ],
  },
  { match: /\/core\/branches\//, json: [{ id: 1, name: "الفرع الرئيسي", is_main: true }] },
  { match: /\/core\/companies\//, json: [{ id: 1, name: "شركة النيل للتجارة والتوريدات", currency_code: "EGP", country: "EG" }] },
];

async function mockApi(page: import("@playwright/test").Page) {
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
    if (url.includes("/permissions/me/")) {
      return route.fulfill({ json: { roles: ["admin"], permissions: PERMS, company_permissions: PERMS } });
    }
    if (url.includes("/auth/me") || url.includes("/users/me")) {
      return route.fulfill({ json: USER });
    }
    for (const fixture of FIXTURES) {
      if (fixture.match.test(url)) return route.fulfill({ json: fixture.json });
    }
    if (route.request().method() !== "GET") return route.fulfill({ json: { id: 1 } });
    return route.fulfill({ json: { count: 0, results: [], next: null, previous: null } });
  });
}

/** قياس الجدول: عرض كل عمود، وأي خلية محتواها مقصوص أو فايض. */
async function tableMetrics(page: import("@playwright/test").Page) {
  return page.evaluate(() => {
    const table = document.querySelector("table.table") as HTMLTableElement | null;
    if (!table) return null;
    const headers = [...table.querySelectorAll("thead th")].map((th) => ({
      text: (th.textContent ?? "").trim(),
      width: Math.round(th.getBoundingClientRect().width),
    }));
    const clipped: string[] = [];
    const cells = [...table.querySelectorAll("tbody tr:first-child td")];
    cells.forEach((td, index) => {
      const label = headers[index]?.text ?? `عمود ${index + 1}`;
      if (td.scrollWidth - td.clientWidth > 1) clipped.push(`${label}: ${td.scrollWidth - td.clientWidth}px`);
    });
    const wrap = document.querySelector(".table-wrap") as HTMLElement | null;
    return {
      headers,
      clipped,
      wrapOverflow: wrap ? wrap.scrollWidth - wrap.clientWidth : 0,
      docOverflow: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
}

for (const [width, height] of [
  [1024, 768],
  [1280, 560],
] as const) {
  test(`قائمة فواتير البيع على ${width}px: أعمدة مقروءة بلا قص`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await mockApi(page);
    await page.goto("/retail/invoices", { waitUntil: "domcontentloaded" });
    await page.waitForSelector("table.table tbody tr", { timeout: 20_000 });
    await page.waitForTimeout(300);

    const metrics = await tableMetrics(page);
    expect(metrics, "جدول الفواتير لم يُرسم").not.toBeNull();
    if (!metrics) return;

    fs.mkdirSync(OUT, { recursive: true });
    fs.writeFileSync(path.join(OUT, `invoices-${width}.json`), JSON.stringify(metrics, null, 2));
    await page.screenshot({ path: path.join(OUT, `invoices-${width}.png`) });

    const customer = metrics.headers.find((h) => h.text === "العميل");
    const total = metrics.headers.find((h) => h.text === "الإجمالي");
    expect(customer?.width ?? 0, `عمود العميل انضغط: ${JSON.stringify(metrics.headers)}`).toBeGreaterThanOrEqual(96);
    expect(total?.width ?? 0, `عمود الإجمالي انضغط: ${JSON.stringify(metrics.headers)}`).toBeGreaterThanOrEqual(88);
    expect(metrics.clipped, `خلايا مقصوصة: ${metrics.clipped.join(" · ")}`).toEqual([]);
    expect(metrics.wrapOverflow, "الجدول أوسع من حاويته").toBeLessThanOrEqual(0);
    expect(metrics.docOverflow, "الشاشة فيها تمرير أفقي").toBeLessThanOrEqual(0);
  });
}

test("صفحة عرض الفاتورة على 1024px: البيانات والبنود بلا قص", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await mockApi(page);
  await page.goto("/retail/invoices/3", { waitUntil: "domcontentloaded" });
  await page.waitForSelector("table.table tbody tr", { timeout: 20_000 });
  await page.waitForTimeout(300);

  const metrics = await tableMetrics(page);
  expect(metrics, "جداول صفحة العرض لم تُرسم").not.toBeNull();
  if (!metrics) return;

  fs.mkdirSync(OUT, { recursive: true });
  await page.screenshot({ path: path.join(OUT, "invoice-detail-1024.png"), fullPage: true });

  expect(metrics.clipped).toEqual([]);
  expect(metrics.docOverflow, "الشاشة فيها تمرير أفقي").toBeLessThanOrEqual(0);
});
