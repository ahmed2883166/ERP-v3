/** البحث العام Ctrl+K: الفتح، النداء بعد debounce، التنقّل بالأسهم، والمسار. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";

vi.mock("../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../api")>();
  return { ...original, apiGet: vi.fn() };
});
vi.mock("../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));

import { apiGet } from "../api";
import { GlobalSearch, routeForItem } from "../components/GlobalSearch";

const mockedGet = vi.mocked(apiGet);

beforeEach(() => {
  mockedGet.mockReset();
  mockedGet.mockResolvedValue({
    groups: [
      {
        key: "customers",
        label: "العملاء",
        items: [{ kind: "customer", id: 7, title: "شركة النور", subtitle: "0100" }],
      },
    ],
  } as never);
});

afterEach(() => {
  vi.useRealTimers();
});

function setup() {
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <Routes>
        <Route path="*" element={<GlobalSearch screens={[{ label: "فواتير البيع", path: "/retail/invoices" }]} />} />
        <Route path="/partners" element={<div>شاشة العملاء</div>} />
        <Route path="/retail/invoices" element={<div>شاشة فواتير البيع</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("GlobalSearch", () => {
  it("Ctrl+K يفتح اللوحة وEsc يقفلها", () => {
    setup();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const dialog = screen.getByRole("dialog", { name: "بحث عام" });
    expect(dialog).toBeTruthy();
    fireEvent.keyDown(screen.getByLabelText("نص البحث"), { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "بحث عام" })).toBeNull();
  });

  it("ينادي الخادم بعد debounce فقط، ويعرض النتائج مجمّعة", async () => {
    setup();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const input = screen.getByLabelText("نص البحث");
    fireEvent.change(input, { target: { value: "النور" } });
    await waitFor(() => expect(mockedGet).toHaveBeenCalledTimes(1));
    expect(String(mockedGet.mock.calls[0][0])).toContain("/core/global-search/");
    expect(String(mockedGet.mock.calls[0][0])).toContain("q=%D8%A7%D9%84%D9%86%D9%88%D8%B1");
    expect(await screen.findByText("شركة النور")).toBeTruthy();
    expect(screen.getByText("العملاء")).toBeTruthy();
  });

  it("حرف واحد لا ينادي الخادم", async () => {
    setup();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    fireEvent.change(screen.getByLabelText("نص البحث"), { target: { value: "ن" } });
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(mockedGet).not.toHaveBeenCalled();
  });

  it("نتيجة عميل تفتح شاشة العملاء بالفلتر", async () => {
    setup();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    fireEvent.change(screen.getByLabelText("نص البحث"), { target: { value: "النور" } });
    await screen.findByText("شركة النور");
    fireEvent.keyDown(screen.getByLabelText("نص البحث"), { key: "ArrowDown" });
    fireEvent.keyDown(screen.getByLabelText("نص البحث"), { key: "Enter" });
    expect(await screen.findByText("شاشة العملاء")).toBeTruthy();
  });

  it("مسار كل نوع نتيجة", () => {
    expect(routeForItem({ kind: "customer", id: 1, title: "أ" })).toBe(
      "/partners?tab=customers&search=%D8%A3",
    );
    expect(routeForItem({ kind: "supplier", id: 1, title: "ب" })).toBe(
      "/partners?tab=suppliers&search=%D8%A8",
    );
    expect(routeForItem({ kind: "product", id: 9, title: "صنف" })).toBe("/retail/products/9/card");
    expect(routeForItem({ kind: "sales_invoice", id: 4, title: "INV-1" })).toBe("/retail/invoices/4");
    expect(routeForItem({ kind: "purchase_invoice", id: 5, title: "PI-1" })).toBe(
      "/purchasing/invoices/5",
    );
    expect(routeForItem({ kind: "account", id: 3, title: "1200 — مخزون" })).toBe(
      "/accounting/accounts?search=1200",
    );
  });
});
