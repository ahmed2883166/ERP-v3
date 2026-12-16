// حارس: الشاشات المتعمولة لازم تكون موصولة فعلًا.
// كل صفحة في pages/logistics لها ذكر في App.tsx (مسار أو lazy import)،
// ولا شاشة تُرندَر من pages/Stubs وفيه لها تنفيذ حقيقي في pages/.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const srcDir = join(dirname(fileURLToPath(import.meta.url)), "..");
const appSource = readFileSync(join(srcDir, "App.tsx"), "utf8");

function tsxFiles(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) out.push(...tsxFiles(full));
    else if (name.endsWith(".tsx")) out.push(full);
  }
  return out;
}

function exportedPages(file: string): string[] {
  const source = readFileSync(file, "utf8");
  return [...source.matchAll(/export function (\w+Page)\s*\(/g)].map((match) => match[1]);
}

describe("الشاشات المتعمولة موصولة", () => {
  it("كل صفحة في pages/logistics مذكورة في App.tsx", () => {
    const missing: string[] = [];
    for (const file of tsxFiles(join(srcDir, "pages/logistics"))) {
      for (const name of exportedPages(file)) {
        if (!appSource.includes(name)) missing.push(`${file} → ${name}`);
      }
    }
    expect(missing).toEqual([]);
  });

  it("لا تُرندَر شاشة من Stubs وفيه لها تنفيذ حقيقي", () => {
    const stubbed = [
      ...appSource.matchAll(/pages\/Stubs"\)\.then\(\(m\) => \(\{ default: m\.(\w+) \}\)\)/g),
    ].map((match) => match[1]);
    const real = new Set<string>();
    for (const file of tsxFiles(join(srcDir, "pages"))) {
      if (file.endsWith("Stubs.tsx")) continue;
      for (const name of exportedPages(file)) real.add(name);
    }
    expect(stubbed.filter((name) => real.has(name))).toEqual([]);
  });
});
