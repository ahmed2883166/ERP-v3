import { describe, expect, it } from "vitest";

const components = import.meta.glob("../*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

const ACCOUNTING_COMPONENTS = [
  "CategoryAccountLinks.tsx",
  "InvoiceAdjustments.tsx",
  "JournalEntryDetail.tsx",
  "TreasuryReconciliation.tsx",
];

describe("DataTable guard — accounting batch B", () => {
  it.each(ACCOUNTING_COMPONENTS)("%s uses DataTable cards, not handwritten tables", (name) => {
    const key = Object.keys(components).find((path) => path.endsWith(`/${name}`));
    expect(key, `${name}: source not found`).toBeTruthy();
    const source = components[key ?? ""] ?? "";
    expect(source).toMatch(/<DataTable\b/);
    expect(source).not.toMatch(/<table\b/);
    expect(source).toMatch(/tableClassName="[^"]*table--mobile-cards/);
  });
});
