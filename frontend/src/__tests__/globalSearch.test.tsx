/** البحث العام Ctrl+K: الفتح (بالاختصار والزر)، النداء بعد debounce، التنقّل بالأسهم، والمسار. */
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
import { isSearchShortcut, isSlashShortcut } from "../searchShortcut";

const mockedGet = vi.mocked(apiGet);
const SEARCH_DIALOG = { name: "بحث عام" } as const;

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

function setup(extra?: ReactNode) {
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <Routes>
        <Route
          path="*"
          element={
            <>
              <GlobalSearch screens={[{ label: "فواتير البيع", path: "/retail/invoices" }]} />
              {extra}
            </>
          }
        />
        <Route path="/partners" element={<div>شاشة العملاء</div>} />
        <Route path="/retail/invoices" element={<div>شاشة فواتير البيع</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

/** ضغط مفتاح على الصفحة نفسها (لا على نافذة المتصفح). */
function pressOnPage(init: KeyboardEventInit) {
  return fireEvent.keyDown(document.body, init);
}

describe("GlobalSearch", () => {
  it("Ctrl+K يفتح اللوحة وEsc يقفلها", () => {
    setup();
    pressOnPage({ key: "k", ctrlKey: true });
    const dialog = screen.getByRole("dialog", SEARCH_DIALOG);
    expect(dialog).toBeTruthy();
    fireEvent.keyDown(screen.getByLabelText("نص البحث"), { key: "Escape" });
    expect(screen.queryByRole("dialog", SEARCH_DIALOG)).toBeNull();
  });

  it("Ctrl+K يعمل بلوحة المفاتيح العربية: الحرف «ن» والموضع KeyK", () => {
    setup();
    // لوحة عربية على ويندوز: موضع K يعطي «ن»، فالاعتماد على الحرف وحده كان يُسقط الاختصار.
    pressOnPage({ key: "ن", code: "KeyK", ctrlKey: true });
    expect(screen.getByRole("dialog", SEARCH_DIALOG)).toBeTruthy();
  });

  it("Ctrl+K يمنع المتصفح من أخذ المفتاح (preventDefault + stopPropagation)", () => {
    setup();
    const outside = vi.fn();
    document.addEventListener("keydown", outside);
    const event = new KeyboardEvent("keydown", {
      key: "k",
      code: "KeyK",
      ctrlKey: true,
      bubbles: true,
      cancelable: true,
    });
    act(() => {
      document.body.dispatchEvent(event);
    });
    document.removeEventListener("keydown", outside);
    expect(event.defaultPrevented).toBe(true);
    expect(outside).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", SEARCH_DIALOG)).toBeTruthy();
  });

  it("Ctrl+Shift+K اختصار بديل", () => {
    setup();
    pressOnPage({ key: "K", code: "KeyK", ctrlKey: true, shiftKey: true });
    expect(screen.getByRole("dialog", SEARCH_DIALOG)).toBeTruthy();
  });

  it("Ctrl+K يفتح وأنت تكتب في خانة (لا يسرق الحرف، بل يفتح البحث)", () => {
    setup(<input aria-label="خانة العميل" defaultValue="" />);
    const field = screen.getByLabelText("خانة العميل");
    field.focus();
    pressOnPage({ key: "k", code: "KeyK", ctrlKey: true });
    expect(screen.getByRole("dialog", SEARCH_DIALOG)).toBeTruthy();
  });

  it("«/» يفتح اللوحة حين لا يكون المؤشر في خانة كتابة", () => {
    setup();
    pressOnPage({ key: "/", code: "Slash" });
    expect(screen.getByRole("dialog", SEARCH_DIALOG)).toBeTruthy();
  });

  it("«/» لا يختطف الكتابة داخل حقل", () => {
    setup(<input aria-label="خانة العميل" defaultValue="" />);
    const field = screen.getByLabelText("خانة العميل");
    field.focus();
    const event = new KeyboardEvent("keydown", {
      key: "/",
      code: "Slash",
      bubbles: true,
      cancelable: true,
    });
    act(() => {
      field.dispatchEvent(event);
    });
    expect(event.defaultPrevented).toBe(false);
    expect(screen.queryByRole("dialog", SEARCH_DIALOG)).toBeNull();
  });

  it("«/» لا يأخذ المفتاح من شاشة الفواتير (قارئ الباركود)", () => {
    setup(<input data-kbd="barcode" aria-label="باركود" />);
    pressOnPage({ key: "/", code: "Slash" });
    expect(screen.queryByRole("dialog", SEARCH_DIALOG)).toBeNull();
  });

  it("زر البحث الظاهر في الشريط العلوي يفتح اللوحة", () => {
    setup();
    fireEvent.click(screen.getByRole("button", { name: "بحث عام (Ctrl+K)" }));
    expect(screen.getByRole("dialog", SEARCH_DIALOG)).toBeTruthy();
  });

  it("ينادي الخادم بعد debounce فقط، ويعرض النتائج مجمّعة", async () => {
    setup();
    pressOnPage({ key: "k", ctrlKey: true });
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
    pressOnPage({ key: "k", ctrlKey: true });
    fireEvent.change(screen.getByLabelText("نص البحث"), { target: { value: "ن" } });
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(mockedGet).not.toHaveBeenCalled();
  });

  it("نتيجة عميل تفتح شاشة العملاء بالفلتر", async () => {
    setup();
    pressOnPage({ key: "k", ctrlKey: true });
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

  it("مطابقة الاختصارات: Ctrl+K وCtrl+Shift+K و«/» فقط", () => {
    const key = (init: KeyboardEventInit) =>
      new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init });
    expect(isSearchShortcut(key({ key: "k", ctrlKey: true }))).toBe(true);
    expect(isSearchShortcut(key({ key: "ن", code: "KeyK", ctrlKey: true }))).toBe(true);
    expect(isSearchShortcut(key({ key: "K", code: "KeyK", metaKey: true }))).toBe(true);
    expect(isSearchShortcut(key({ key: "k" }))).toBe(false);
    expect(isSearchShortcut(key({ key: "k", ctrlKey: true, altKey: true }))).toBe(false);
    expect(isSearchShortcut(key({ key: "j", code: "KeyJ", ctrlKey: true }))).toBe(false);
    expect(isSlashShortcut(key({ key: "/", code: "Slash" }))).toBe(true);
    expect(isSlashShortcut(key({ key: "/", code: "Slash", ctrlKey: true }))).toBe(false);
    expect(isSlashShortcut(key({ key: "ك" }))).toBe(false);
  });
});
