// حارس: الشاشات المتعمولة لازم تكون موصولة فعلًا.
// كل صفحة في pages/logistics لها ذكر في App.tsx (مسار أو lazy import)،
// ولا شاشة تُرندَر من pages/Stubs وفيه لها تنفيذ حقيقي في pages/.
import { describe, expect, it } from "vitest";
import { KNOWN_ROUTES as knownRoutes } from "../nav";

// نقرأ الملفات كنص عبر Vite بدل وحدات Node، حتى يبقى الفحص داخل tsconfig.app.
const raw = <T extends Record<string, string>>(files: T) => files;

const appSource = raw(
  import.meta.glob("../App.tsx", { query: "?raw", import: "default", eager: true }) as Record<string, string>,
)["../App.tsx"];

const pageSources = raw(
  import.meta.glob("../pages/**/*.tsx", { query: "?raw", import: "default", eager: true }) as Record<string, string>,
);

const exportedPages = (source: string) =>
  [...source.matchAll(/export function (\w+Page)\s*\(/g)].map((match) => match[1]);

describe("الشاشات المتعمولة موصولة", () => {
  it("كل صفحة في pages/logistics مذكورة في App.tsx", () => {
    const missing: string[] = [];
    for (const [path, source] of Object.entries(pageSources)) {
      if (!path.startsWith("../pages/logistics/")) continue;
      for (const name of exportedPages(source)) {
        if (!appSource.includes(name)) missing.push(`${path} → ${name}`);
      }
    }
    expect(missing).toEqual([]);
  });

  it("لا تُرندَر شاشة من Stubs وفيه لها تنفيذ حقيقي", () => {
    const stubbed = [
      ...appSource.matchAll(/pages\/Stubs"\)\.then\(\(m\) => \(\{ default: m\.(\w+) \}\)\)/g),
    ].map((match) => match[1]);
    const real = new Set<string>();
    for (const [path, source] of Object.entries(pageSources)) {
      if (path.endsWith("Stubs.tsx")) continue;
      for (const name of exportedPages(source)) real.add(name);
    }
    expect(stubbed.filter((name) => real.has(name))).toEqual([]);
  });
});

// بند ٧/١ (تقرير ١٧ ديسمبر العميق): ثلاث شاشات HR مبنية ومصدّرة من
// pages/hr/index.ts لكنها غير موصولة بأي مسار — الرابط يعرض «الصفحة غير
// موجودة» من الشريط الجانبي. الحارس: كل صفحة مصدّرة هناك لها مسار في App.tsx.
const hrRegistry =
  raw(
    import.meta.glob("../pages/hr/index.ts", { query: "?raw", import: "default", eager: true }) as Record<
      string,
      string
    >,
  )["../pages/hr/index.ts"];

// نتحقق من ملف الشاشة نفسه (pages/hr/X) لا من اسم المكوّن — الاسم قد يظهر
// في App.tsx لشاشة أخرى (InsurancePage مقابل AssetsInsuranceClaimsPage).
// الشاشات تُستورد من البرميل pages/hr ثم تُوصل بمسار: نتحقق من الاثنين.
const registeredHrPages = [...hrRegistry.matchAll(/export \{ default as (\w+) \}/g)].map(
  (match) => match[1],
);

describe("شاشات الموارد البشرية موصولة بمسارات", () => {
  it("كل صفحة في pages/hr/index.ts لها مسار في App.tsx", () => {
    const missing = registeredHrPages.filter(
      (name) =>
        !appSource.includes(`m.${name}`) || !new RegExp(`<${name}[\\s/>]`).test(appSource),
    );
    expect(missing).toEqual([]);
  });

  it("مسارات hr المبنية موجودة في KNOWN_ROUTES حتى لا تُخفى من القائمة", () => {
    const hrRoutes = [
      ...appSource.matchAll(/<Route\s+path="(\/hr\/[^"]*)"/g),
    ]
      .map((match) => match[1])
      .filter(
        (path) =>
          !path.includes(":") && !path.endsWith("/new") && !path.endsWith("/edit"),
      );
    const hidden = [...new Set(hrRoutes)].filter((path) => !knownRoutes.has(path));
    expect(hidden).toEqual([]);
  });
});
