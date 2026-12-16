// حماية من أخطاء HTML الجدولية: <tr> جوّه <tr> يُنتج تحذير React في كل جدول
// فارغ (كان TableEmpty يُستدعى داخل <tr> في 17 موضعًا).
import { describe, expect, it } from "vitest";

const sources = import.meta.glob("../**/*.tsx", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

describe("بنية جداول HTML", () => {
  it("لا يُستدعى TableEmpty داخل <tr> (فهو يرجع <tr> كاملة)", () => {
    const offenders: string[] = [];
    for (const [path, text] of Object.entries(sources)) {
      if (path.includes("__tests__")) continue;
      const pattern = /<tr>\s*<TableEmpty\b[\s\S]*?\/>\s*<\/tr>/g;
      if (pattern.test(text)) offenders.push(path);
    }
    expect(offenders).toEqual([]);
  });
});
