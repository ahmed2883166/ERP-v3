import { describe, expect, it } from "vitest";
import { filterNavGroups, KNOWN_ROUTES, type NavGroup } from "../nav";
import type { MenuItem } from "../api";

const item = (key: string, label_ar: string): MenuItem =>
  ({ key, label_ar, path: `/${key}`, module: "retail" }) as MenuItem;

const groups: NavGroup[] = [
  {
    key: "sales",
    label: "المبيعات",
    items: [item("invoices", "فواتير المبيعات"), item("pos", "نقطة البيع")],
  },
  {
    key: "hr",
    label: "الموارد البشرية",
    items: [item("employees", "الموظفون")],
  },
];

describe("filterNavGroups", () => {
  it("returns all groups for an empty search", () => {
    expect(filterNavGroups(groups, "  ")).toBe(groups);
  });

  it("filters by item label and hides groups without matches", () => {
    expect(filterNavGroups(groups, "فواتير")).toEqual([
      { ...groups[0], items: [groups[0].items[0]], children: [] },
    ]);
  });

  it("keeps every item when the group label matches", () => {
    expect(filterNavGroups(groups, "المبيعات")).toEqual([groups[0]]);
  });
});

describe("KNOWN_ROUTES", () => {
  it("includes chart of accounts and companies screens", () => {
    expect(KNOWN_ROUTES.has("/accounting/accounts")).toBe(true);
    expect(KNOWN_ROUTES.has("/core/companies")).toBe(true);
  });
});
