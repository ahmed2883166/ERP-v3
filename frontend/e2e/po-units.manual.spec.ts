import { expect, test } from "@playwright/test";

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

const PERMS = [
  "purchasing:create",
  "purchasing:approve",
  "purchasing:post",
  "purchasing:reverse",
  "purchasing:view",
];

// الوحدات: كرتونة (1) معامل 12، القطعة (2) هي الوحدة الأساسية للصنف.
const PRODUCTS = [
  {
    id: 1,
    name: "صنف بالكرتونة",
    sku: "UOM-1",
    unit: "قطعة",
    base_unit: 2,
    base_unit_name: "قطعة",
    purchase_price: "8.3333",
    cost_price: "8.3333",
    sale_price: "12",
    tax_rate: "0",
    cost_method: "FIFO",
    tracking_mode: "NONE",
    is_service: false,
    is_active: true,
  },
];

const PRODUCT_UNITS = [
  {
    id: 1,
    product: 1,
    unit: 1,
    unit_name: "كرتونة",
    factor: "12",
    purchase_price: "100",
    sale_price: "150",
    barcode: null,
    is_active: true,
  },
];

test("عمود الوحدة في أمر الشراء", async ({ page }) => {
  let posted: Record<string, unknown> | null = null;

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
    const method = route.request().method();
    if (url.includes("/permissions/me/")) {
      return route.fulfill({ json: { roles: ["admin"], permissions: PERMS, company_permissions: PERMS } });
    }
    if (url.includes("/auth/me") || url.includes("/users/me")) {
      return route.fulfill({ json: USER });
    }
    if (url.includes("/retail/product-units/")) return route.fulfill({ json: PRODUCT_UNITS });
    if (url.includes("/retail/products/")) return route.fulfill({ json: PRODUCTS });
    if (url.includes("/core/branches/")) {
      return route.fulfill({ json: [{ id: 1, name: "الفرع الرئيسي" }] });
    }
    if (url.includes("/partners/suppliers/")) {
      return route.fulfill({ json: [{ id: 1, name: "مورد وحدات" }] });
    }
    if (url.includes("/purchasing/orders/") && method === "POST") {
      posted = route.request().postDataJSON() as Record<string, unknown>;
      return route.fulfill({
        json: {
          id: 7,
          number: "PO-000007",
          order_date: "2026-12-22",
          status: "DRAFT",
          supplier: 1,
          supplier_name: "مورد وحدات",
          total: 1000,
          lines: [
            {
              id: 11,
              product: 1,
              product_name: "صنف بالكرتونة",
              quantity: 10,
              unit: 1,
              unit_name: "كرتونة",
              unit_factor: "12",
              received_quantity: 0,
              unit_cost: 100,
              tax_rate: 0,
              line_total: 1000,
            },
          ],
        },
      });
    }
    if (url.includes("/purchasing/orders/")) {
      // بعد الحفظ: القائمة تعرض الأمر الذي حُفظ فعلًا.
      return route.fulfill({
        json: posted
          ? [
              {
                id: 7,
                number: "PO-000007",
                order_date: "2026-12-22",
                status: "DRAFT",
                supplier: 1,
                supplier_name: "مورد وحدات",
                total: 1000,
                lines: [
                  {
                    id: 11,
                    product: 1,
                    product_name: "صنف بالكرتونة",
                    quantity: 10,
                    unit: 1,
                    unit_name: "كرتونة",
                    unit_factor: "12",
                    received_quantity: 0,
                    unit_cost: 100,
                    tax_rate: 0,
                    line_total: 1000,
                  },
                ],
              },
            ]
          : [],
      });
    }
    if (method !== "GET") return route.fulfill({ json: { id: 1 } });
    return route.fulfill({ json: [] });
  });

  await page.goto("/purchasing/orders/new");
  await expect(page.getByRole("heading", { name: "أمر شراء جديد" })).toBeVisible();

  // المورد والفرع
  await page.locator(".form-grid select").first().selectOption("1");
  await page.locator(".form-grid select").nth(1).selectOption("1");

  // بند: الصنف
  await page.getByLabel("المنتج", { exact: true }).selectOption("1");

  // عمود الوحدة ظاهر ومختار (القطعة = الوحدة الأساسية)
  const unit = page.getByLabel("الوحدة", { exact: true });
  await expect(unit).toBeVisible();
  await expect(unit.locator("option")).toHaveCount(2);
  await expect(unit.locator("option", { hasText: "كرتونة" })).toHaveCount(1);

  await page.getByLabel("الكمية", { exact: true }).fill("10");
  await page.getByLabel("تكلفة الوحدة", { exact: true }).fill("100");
  await unit.selectOption("1"); // كرتونة

  await page.screenshot({ path: "/downloads/po-unit-1-selected.png", fullPage: true });

  await page.getByRole("button", { name: "حفظ أمر الشراء" }).click();
  await expect(page.getByRole("heading", { name: "أوامر الشراء", exact: true })).toBeVisible();

  // ما أُرسل للـAPI: الوحدة مبعوتة مع البند
  expect(posted, "لم يُرسل أمر الشراء").not.toBeNull();
  const lines = (posted as unknown as { lines: Record<string, unknown>[] }).lines;
  expect(lines[0].unit).toBe(1);
  expect(lines[0].quantity).toBe(10);
  expect(lines[0].unit_cost).toBe(100);

  await page.screenshot({ path: "/downloads/po-unit-2-saved.png", fullPage: true });
  console.log("POSTED PAYLOAD:", JSON.stringify(posted));
});
