// إثبات بصري (لا يُشغَّل في CI): يفتح شاشات التقارير على سيرفر التطوير
// ببيانات وهمية، يلتقط الشاشة كما يراها المستخدم، ثم يطبع الورقة عبر
// page.pdf() بوسائط الطباعة (باحترام @page من CSS) ويقيس إن كان الجدول
// أعرض من الورقة — أي قيمة تُقطع.
import puppeteer from "puppeteer-core";
import fs from "node:fs";

const OUT = "/downloads/print-shots";
fs.mkdirSync(OUT, { recursive: true });

const USER = { id: 1, username: "e2e", first_name: "م", role: "admin", is_superuser: true, is_owner: true, branch: 1, company: 1 };
const HEADER = { name: "شركة النور للتجارة والتوريدات", tax_number: "123-456-789", phone: "040-333-4455", address: "شارع البحر — طنطا", email: "info@alnoor.example", logo: "" };

const BALANCE = {
  assets: "1250000.00", liabilities: "450000.00", equity: "600000.00", net_income: "200000.00",
  total_equity: "800000.00", difference: "0.00", balanced: true,
  sections: [
    { key: "non_current_assets", label: "أصول غير متداولة", total: "700000.00", lines: [
      { code: "1200", name: "سيارات النقل", balance: "900000.00", level: 1, contra_codes: ["1290"] },
      { code: "1290", name: "مجمع إهلاك السيارات", balance: "-200000.00", level: 2, contra_of: "1200" },
    ]},
    { key: "current_assets", label: "أصول متداولة", total: "550000.00", lines: [
      { code: "1000", name: "النقدية بالخزينة", balance: "150000.00", level: 1 },
      { code: "1010", name: "البنك الأهلي المصري", balance: "300000.00", level: 1 },
      { code: "1030", name: "شيكات تحت التحصيل", balance: "100000.00", level: 1 },
      { code: "1040", name: "حساب بلا حركة", balance: "0.00", is_zero: true, level: 1 },
    ]},
    { key: "current_liabilities", label: "خصوم متداولة", total: "450000.00", lines: [
      { code: "2100", name: "الموردون", balance: "300000.00", level: 1 },
      { code: "2130", name: "مصروفات مستحقة", balance: "150000.00", level: 1 },
    ]},
    { key: "equity", label: "حقوق الملكية", total: "600000.00", lines: [
      { code: "3100", name: "رأس المال المدفوع", balance: "600000.00", level: 1 },
    ]},
  ],
};

const TRIAL = {
  rows: [
    { account: "النقدية بالخزينة", code: "1000", kind: "asset", opening_debit: "100000.00", opening_credit: "0.00", movement_debit: "50000.00", movement_credit: "20000.00", closing_debit: "130000.00", closing_credit: "0.00" },
    { account: "الموردون", code: "2100", kind: "liability", opening_debit: "0.00", opening_credit: "80000.00", movement_debit: "10000.00", movement_credit: "40000.00", closing_debit: "0.00", closing_credit: "110000.00" },
    { account: "إيرادات النشاط", code: "4100", kind: "revenue", opening_debit: "0.00", opening_credit: "0.00", movement_debit: "0.00", movement_credit: "20000.00", closing_debit: "0.00", closing_credit: "20000.00" },
    { account: "مصروفات عمومية وإدارية", code: "6100", kind: "expense", opening_debit: "0.00", opening_credit: "0.00", movement_debit: "12000.00", movement_credit: "0.00", closing_debit: "12000.00", closing_credit: "0.00" },
  ],
  totals: { opening: { debit: "100000.00", credit: "80000.00" }, movement: { debit: "72000.00", credit: "80000.00" }, closing: { debit: "142000.00", credit: "130000.00" } },
};

const INCOME = {
  activity_revenue: "800000.00", revenue: "800000.00", cogs: "500000.00", project_costs: "0.00",
  gross_profit: "300000.00", other_revenue: "15000.00", standard_cost_variance: "0.00",
  stock_difference: "0.00", other_expenses: "115000.00", net_income: "200000.00",
  sections: [
    { key: "activity_revenue", label: "إيرادات النشاط", total: "800000.00", lines: [
      { code: "4100", name: "إيرادات المبيعات", balance: "750000.00" },
      { code: "4110", name: "إيرادات خدمات", balance: "50000.00" },
    ]},
    { key: "cogs", label: "تكلفة البضاعة المباعة", total: "500000.00", lines: [
      { code: "5100", name: "تكلفة المبيعات", balance: "500000.00" },
    ]},
    { key: "other_expenses", label: "مصروفات أخرى", total: "115000.00", lines: [
      { code: "6100", name: "مصروفات عمومية وإدارية", balance: "65000.00" },
      { code: "6200", name: "مرتبات وأجور", balance: "50000.00" },
    ]},
    { key: "other_revenue", label: "إيرادات أخرى", total: "15000.00", lines: [
      { code: "4900", name: "إيرادات متنوعة", balance: "15000.00" },
    ]},
  ],
};

const CF_SECTION = (inflows, outflows) => ({ inflows, outflows, net: String(Number(inflows) - Number(outflows)) });
const CASH = {
  date_from: "2026-12-01", date_to: "2026-12-24", compare_year: 2025,
  prior_date_from: "2025-12-01", prior_date_to: "2025-12-24",
  current: {
    date_from: "2026-12-01", date_to: "2026-12-24", method: "الطريقة المباشرة من القيود المرحّلة على حسابات النقدية",
    operating: CF_SECTION("520000.00", "310000.00"), investing: CF_SECTION("0.00", "150000.00"),
    financing: CF_SECTION("200000.00", "40000.00"), net_cash_flow: "220000.00",
    opening_cash: "300000.00", closing_cash: "520000.00", check_difference: "0.00",
  },
  prior: {
    date_from: "2025-12-01", date_to: "2025-12-24", method: "الطريقة المباشرة",
    operating: CF_SECTION("400000.00", "260000.00"), investing: CF_SECTION("0.00", "90000.00"),
    financing: CF_SECTION("120000.00", "30000.00"), net_cash_flow: "140000.00",
    opening_cash: "180000.00", closing_cash: "320000.00", check_difference: "0.00",
  },
  comparison: {
    operating: { current: "210000.00", prior: "140000.00", variance: "70000.00", change_pct: "50.00" },
    investing: { current: "-150000.00", prior: "-90000.00", variance: "-60000.00", change_pct: "-66.67" },
    financing: { current: "160000.00", prior: "90000.00", variance: "70000.00", change_pct: "77.78" },
    net_cash_flow: { current: "220000.00", prior: "140000.00", variance: "80000.00", change_pct: "57.14" },
    closing_cash: { current: "520000.00", prior: "320000.00", variance: "200000.00", change_pct: "62.50" },
  },
};

const browser = await puppeteer.launch({
  executablePath: "/usr/bin/google-chrome",
  headless: true,
  args: ["--no-sandbox", "--font-render-hinting=none", "--lang=ar"],
});
const page = await browser.newPage();
await page.setViewport({ width: 1440, height: 1100, deviceScaleFactor: 1.5 });

await page.evaluateOnNewDocument((user) => {
  localStorage.setItem("erp_user", JSON.stringify(user));
  localStorage.setItem("erp_session", "1");
  localStorage.setItem("erp_token", "t");
  localStorage.setItem("erp_branch", "1");
  // نافذة الطباعة الحقيقية لا تُفتح في المتصفح اللارأسي: نوقفها فقط، فتبقى
  // الورقة مركّبة ونصورها بـ page.pdf() بوسائط الطباعة.
  window.print = () => {};
}, USER);

await page.setRequestInterception(true);
page.on("request", (req) => {
  const url = req.url();
  if (!url.includes("/api/")) return req.continue();
  const json = (body) => req.respond({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  if (url.includes("/reports/balance-sheet/")) return json(BALANCE);
  if (url.includes("/reports/income-statement/")) return json(INCOME);
  if (url.includes("/reports/cash-flow/")) return json(CASH);
  if (url.includes("/accounting/trial-balance/")) return json(TRIAL);
  if (url.includes("/printing/company-header/")) return json(HEADER);
  if (url.includes("/core/branches/")) return json([{ id: 1, name: "الفرع الرئيسي" }, { id: 2, name: "فرع طنطا" }]);
  if (url.includes("/permissions/me/")) return json({ roles: ["admin"], permissions: [], company_permissions: [] });
  if (url.includes("/auth/me") || url.includes("/users/me")) return json(USER);
  return json({ count: 0, results: [], next: null, previous: null });
});

const base = "http://127.0.0.1:5199";

async function report(name, path, waitText) {
  await page.goto(base + path, { waitUntil: "domcontentloaded" });
  await page.waitForFunction((text) => document.body.innerText.includes(text), { timeout: 20000 }, waitText);
  await new Promise((r) => setTimeout(r, 700));
  await page.screenshot({ path: `${OUT}/${name}-screen.png`, fullPage: true });

  await page.evaluate(() => {
    const btn = Array.from(document.querySelectorAll("button")).find((b) => b.textContent?.includes("طباعة / PDF"));
    btn?.click();
  });
  await page.waitForSelector(".report-print-host .stmt-page", { timeout: 15000 });
  await new Promise((r) => setTimeout(r, 700));

  const info = await page.evaluate(() => {
    const pages = Array.from(document.querySelectorAll(".report-print-host .stmt-page"));
    const overflow = pages.map((p) => {
      const table = p.querySelector(".stmt-table");
      return {
        pageWidth: Math.round(p.getBoundingClientRect().width),
        tableWidth: table ? Math.round(table.getBoundingClientRect().width) : 0,
        tableScroll: table ? table.scrollWidth : 0,
      };
    });
    const cells = Array.from(document.querySelectorAll(".report-print-host .stmt-page .stmt-table td")).map(
      (c) => ({ text: c.textContent ?? "", cut: c.scrollWidth > c.clientWidth + 1 }),
    );
    return {
      paperRule: document.getElementById("print-paper-rule")?.textContent ?? "",
      dialog: Boolean(document.querySelector('[role="dialog"]')),
      overflow,
      cutCells: cells.filter((c) => c.cut).map((c) => c.text),
      screen: Array.from(
        document.querySelectorAll(".screen-statement tbody tr, .trial-balance-table tbody tr"),
      ).map((r) => r.textContent.replace(/\s+/g, " ").trim()),
      paper: Array.from(document.querySelectorAll(".report-print-host .stmt-page .stmt-table tbody tr")).map(
        (r) => r.textContent.replace(/\s+/g, " ").trim(),
      ),
    };
  });
  fs.writeFileSync(`${OUT}/${name}-rows.json`, JSON.stringify(info, null, 2));
  // preferCSSPageSize وحدها: ورقة A4 عرضي تُطلب من @page في CSS لا من format.
  await page.pdf({ path: `${OUT}/${name}-paper.pdf`, printBackground: true, preferCSSPageSize: true });
  console.log(name, JSON.stringify({ dialog: info.dialog, overflow: info.overflow, cut: info.cutCells, rule: info.paperRule }));
}

await report("balance-sheet", "/reports/balance-sheet", "إجمالي الأصول");
await report("income-statement", "/reports/income-statement", "صافي الربح");
await report("trial-balance", "/accounting/trial-balance", "الإجمالي");
await report("cash-flow", "/reports/cash-flow", "صافي التدفق النقدي");

await browser.close();
console.log("done");
