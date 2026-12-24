import puppeteer from "puppeteer-core";
const USER = { id: 1, username: "e2e", role: "admin", is_superuser: true, is_owner: true, branch: 1, company: 1 };
const TRIAL = {
  rows: [{ account: "النقدية بالخزينة", code: "1000", kind: "asset", opening_debit: "100000.00", opening_credit: "0.00", movement_debit: "50000.00", movement_credit: "20000.00", closing_debit: "130000.00", closing_credit: "0.00" }],
  totals: { opening: { debit: "100000.00", credit: "0.00" }, movement: { debit: "50000.00", credit: "20000.00" }, closing: { debit: "130000.00", credit: "0.00" } },
};
const browser = await puppeteer.launch({ executablePath: "/usr/bin/google-chrome", headless: true, args: ["--no-sandbox"] });
const page = await browser.newPage();
await page.setViewport({ width: 1440, height: 1000 });
await page.evaluateOnNewDocument((user) => {
  localStorage.setItem("erp_user", JSON.stringify(user));
  localStorage.setItem("erp_session", "1");
  localStorage.setItem("erp_token", "t");
  localStorage.setItem("erp_branch", "1");
  window.print = () => {};
}, USER);
await page.setRequestInterception(true);
page.on("request", (req) => {
  const url = req.url();
  if (!url.includes("/api/")) return req.continue();
  const json = (b) => req.respond({ status: 200, contentType: "application/json", body: JSON.stringify(b) });
  if (url.includes("/accounting/trial-balance/")) return json(TRIAL);
  if (url.includes("/printing/company-header/")) return json({ name: "شركة النور" });
  if (url.includes("/core/branches/")) return json([{ id: 1, name: "الفرع الرئيسي" }]);
  if (url.includes("/permissions/me/")) return json({ roles: ["admin"], permissions: [], company_permissions: [] });
  if (url.includes("/auth/me") || url.includes("/users/me")) return json(USER);
  return json({ count: 0, results: [], next: null, previous: null });
});
await page.goto("http://127.0.0.1:5199/accounting/trial-balance", { waitUntil: "domcontentloaded" });
await page.waitForFunction(() => document.body.innerText.includes("الإجمالي"), { timeout: 20000 });
await page.evaluate(() => Array.from(document.querySelectorAll("button")).find((b) => b.textContent?.includes("طباعة / PDF"))?.click());
await page.waitForSelector(".report-print-host .stmt-page", { timeout: 15000 });
await new Promise((r) => setTimeout(r, 500));
await page.emulateMediaType("print");
const geom = await page.evaluate(() => {
  const rect = (sel) => {
    const el = document.querySelector(sel);
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return { left: Math.round(r.left), right: Math.round(r.right), width: Math.round(r.width), padding: cs.padding, margin: cs.margin, dir: cs.direction, pos: cs.position };
  };
  return {
    bodyMargin: getComputedStyle(document.body).margin,
    bodyWidth: Math.round(document.body.getBoundingClientRect().width),
    html: Math.round(document.documentElement.getBoundingClientRect().width),
    content: rect(".content"),
    host: rect(".report-print-host"),
    area: rect(".report-print-host .print-area"),
    sheet: rect(".report-print-host .stmt-sheet"),
    page1: rect(".report-print-host .stmt-page"),
    table: rect(".report-print-host .stmt-page .stmt-table"),
    pageComputedWidth: getComputedStyle(document.querySelector(".report-print-host .stmt-page")).width,
    hostPos: getComputedStyle(document.querySelector(".report-print-host")).position,
  };
});
console.log(JSON.stringify(geom, null, 2));
await browser.close();
