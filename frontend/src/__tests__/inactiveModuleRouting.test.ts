// شاشة نشاط غير مفعّل: المسار يتحوّل لصفحة «النشاط مش مفعّل» بدل شاشة فاضية
// يرد عليها الـAPI بـ403 (البانر الأحمر اللي شافه أحمد على شاشتي الخدمات
// والمقاولات في شركة نشاطها تجزئة).
import { describe, expect, it } from "vitest";

import type { MenuItem } from "../api";
import { inactiveModuleForPath, moduleForPath } from "../nav";

const INACTIVE = [
  { path: "/services/contracts", module: "services", label_ar: "عقود الخدمة" },
  { path: "/services", module: "services", label_ar: "الخدمات" },
  { path: "/reports/project-profitability", module: "contracting", label_ar: "ربحية المشاريع" },
];

const ACTIVE: MenuItem[] = [
  { key: "invoices", label_ar: "فواتير المبيعات", path: "/retail/invoices", module: "retail" },
] as MenuItem[];

describe("inactiveModuleForPath", () => {
  it("يطابق المسار الفرعي لموديول غير مفعّل", () => {
    expect(inactiveModuleForPath("/services/contracts/new", INACTIVE)?.module).toBe("services");
  });

  it("يختار أطول مسار مطابق (الأخص أولًا)", () => {
    expect(inactiveModuleForPath("/services/contracts", INACTIVE)?.label_ar).toBe("عقود الخدمة");
  });

  it("لا يلمس مسار موديول مفعّل", () => {
    expect(inactiveModuleForPath("/retail/invoices", INACTIVE)).toBeNull();
    expect(moduleForPath("/retail/invoices", ACTIVE)).toBe("retail");
  });

  it("مسارات التقارير غير المفعّلة تُلتقط أيضًا", () => {
    expect(inactiveModuleForPath("/reports/project-profitability", INACTIVE)?.module).toBe("contracting");
  });
});
