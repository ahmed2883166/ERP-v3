// لقطات كارت القيد من هارنس المعاينة — أداة عمل داخلية، ليست جزءًا من التطبيق.
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const puppeteer = require("/workspace/erp/frontend/node_modules/puppeteer-core");

const DIST = "/workspace/erp/frontend/preview-journal-dist";
const OUT = "/downloads";
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2", ".png": "image/png", ".svg": "image/svg+xml" };

const server = http.createServer((req, res) => {
  const url = new URL(req.url, "http://x");
  let file = path.join(DIST, decodeURIComponent(url.pathname));
  if (!fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(DIST, "journal-card.html");
  res.writeHead(200, { "Content-Type": TYPES[path.extname(file)] || "application/octet-stream" });
  fs.createReadStream(file).pipe(res);
});

(async () => {
  await new Promise((r) => server.listen(8099, r));
  const browser = await puppeteer.launch({
    executablePath: "/opt/google/chrome/chrome",
    args: ["--no-sandbox", "--disable-dev-shm-usage", "--font-render-hinting=none"],
    defaultViewport: { width: 1600, height: 1000 },
  });
  const page = await browser.newPage();
  page.on("pageerror", (e) => console.error("pageerror:", e.message));
  page.on("console", (m) => { if (m.type() === "error") console.error("console:", m.text()); });

  // القيد فى صف التفاصيل: يُفتح منيو الصف («…» أو «⋯») ثم «التفاصيل».
  const expandDetails = async () => {
    const clickedMenu = await page.evaluate(() => {
      const btn = Array.from(document.querySelectorAll("button")).find((b) => {
        if (b.classList.contains("row-actions-more")) return true;
        return /^[.\u2026\u22ef]{1,3}$/.test((b.textContent || "").trim());
      });
      if (!btn) return false;
      btn.click();
      return true;
    });
    if (!clickedMenu) console.error("row menu button not found");
    await new Promise((r) => setTimeout(r, 450));
    const opened = await page.evaluate(() => {
      const item = Array.from(document.querySelectorAll("button, a, li")).find(
        (b) => (b.textContent || "").trim() === "التفاصيل",
      );
      if (!item) return false;
      item.click();
      return true;
    });
    if (!opened) console.error("details menu item not found");
    await new Promise((r) => setTimeout(r, 500));
  };
  // شاشة الفواتير: «التفاصيل» زرار ظاهر فى الصف مش فى المنيو.
  const openInvoiceDetails = async () => {
    const opened = await page.evaluate(() => {
      const item = Array.from(document.querySelectorAll("button")).find(
        (b) => (b.textContent || "").trim() === "التفاصيل",
      );
      if (!item) return false;
      item.click();
      return true;
    });
    if (!opened) console.error("invoice details button not found");
    await new Promise((r) => setTimeout(r, 500));
  };
  const expandNrv = expandDetails;
  const expandGrn = expandDetails;

  // أمر الشغل: بنود الخامة تظهر بعد «التنفيذ»، وصف الخامة بيتفتح بـ«التفاصيل».
  const clickByText = async (label, tries = 12) => {
    for (let i = 0; i < tries; i += 1) {
      const hit = await page.evaluate((text) => {
        const btn = Array.from(document.querySelectorAll("button")).find(
          (b) => (b.textContent || "").trim() === text,
        );
        if (!btn) return false;
        btn.click();
        return true;
      }, label);
      if (hit) return true;
      await new Promise((r) => setTimeout(r, 400));
    }
    console.error("not found:", label);
    return false;
  };
  const openServiceOrderMaterials = async () => {
    await clickByText("التنفيذ");
    await new Promise((r) => setTimeout(r, 800));
    await page.evaluate(() => {
      const all = Array.from(document.querySelectorAll("button")).filter(
        (b) => (b.textContent || "").trim() === "التفاصيل",
      );
      all[all.length - 1]?.click();
    });
    await new Promise((r) => setTimeout(r, 700));
  };

  const openFirstRow = async () => {
    await page.evaluate(() => {
      const row = document.querySelector("tbody tr");
      row?.click();
    });
    await new Promise((r) => setTimeout(r, 700));
  };

  const shots = [
    { screen: "cheques", file: "journal-cheques.png", click: "قيد JV-9001" },
    { screen: "treasury", file: "journal-treasury.png", click: "عرض القيد" },
    { screen: "eos", file: "journal-eos.png", click: "عرض القيد" },
    { screen: "custody", file: "journal-custody.png", click: "عرض القيد" },
    { screen: "accruals", file: "journal-accruals.png", click: "عرض القيد" },
    { screen: "warehouse", file: "journal-warehouse.png", click: "عرض القيد" },
    { screen: "vat", file: "journal-vat.png", click: "قيد JV-9003" },
    { screen: "billing", file: "journal-billing.png", click: "عرض القيد" },
    { screen: "medical", file: "journal-medical.png", click: "عرض القيد" },
    { screen: "shipment", file: "journal-shipment.png", click: "عرض القيد" },
    { screen: "partners", file: "journal-partners.png", click: "عرض القيد" },
    { screen: "delivery", file: "journal-delivery.png", click: "عرض القيد" },
    { screen: "adjustment", file: "journal-adjustment.png", click: "عرض القيد" },
    { screen: "returns", file: "journal-purchase-return.png", click: "JV-9013" },
    // NRV: الرابط ظاهر فى صف الجدول نفسه — مفيش كارت بيفتح (رابط لليومية).
    { screen: "nrv", file: "journal-nrv.png", click: "" },
    { screen: "stockcount", file: "journal-stockcount.png", click: "عرض القيد" },
    { screen: "goodsreceipt", file: "journal-goods-receipt.png", click: "JV-9009" },
    { screen: "customeradvances", file: "journal-advance-allocation.png", click: "JV-9020", before: expandGrn },
    { screen: "invoices", file: "journal-invoice-line-total.png", before: openInvoiceDetails },
    { screen: "subpayments", file: "journal-subpayment.png", click: "JV-9040" },
    { screen: "serviceorders", file: "journal-service-order.png", click: "JV-9050" },
    { screen: "serviceorders", file: "journal-service-return.png", click: "JV-9052", before: openServiceOrderMaterials },
    { screen: "assettransfers", file: "journal-asset-transfer.png", click: "JV-9600" },
    { screen: "materialissues", file: "journal-material-issue.png", click: "JV-9710" },
    { screen: "materiallosses", file: "journal-material-loss.png", click: "JV-9602" },
    { screen: "depreciation", file: "journal-depreciation.png", click: "JV-9601" },
    { screen: "patientpackages", file: "journal-patient-package-sale.png", click: "JV-9101" },
    { screen: "patientpackages", file: "journal-patient-package-expiry.png", click: "JV-9102" },
    { screen: "patientadvances", file: "journal-patient-advance-allocation.png", click: "JV-9103", before: openFirstRow },
    { screen: "patientadvances", file: "journal-patient-advance-fx.png", click: "JV-9105", before: openFirstRow },
  ];

  for (const shot of shots) {
    await page.goto(`http://localhost:8099/journal-card.html?screen=${shot.screen}`, { waitUntil: "networkidle0" });
    await page.addStyleTag({ content: "html,body{overflow-x:hidden;}" });
    await new Promise((r) => setTimeout(r, 600));
    if (shot.before) await shot.before();
    const clicked = shot.click ? await page.evaluate((label) => {
      const buttons = Array.from(document.querySelectorAll("button, a"));
      const target = buttons.find((b) => (b.textContent || "").trim().includes(label));
      if (!target) return false;
      target.click();
      return true;
    }, shot.click) : false;
    if (shot.click && !clicked) console.error("button not found for", shot.screen);
    await new Promise((r) => setTimeout(r, 700));
    await page.screenshot({ path: path.join(OUT, shot.file), fullPage: true });
    console.log("saved", shot.file, "clicked:", clicked);
  }

  await browser.close();
  server.close();
})();
