// شاشة ربط الحسابات الموحّدة: تعرض كل الأقسام (حسابات المراقبة أولًا) من
// الخادم، وتحفظ كل ربط تغيّر على مسار account-links، وتُبقي الصفوف التي لها
// شاشة خاصة للعرض فقط مع لينك لشاشتها.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import AccountMappingPage from "../accounting/AccountMapping";

const mocks = vi.hoisted(() => ({ get: vi.fn(), patch: vi.fn() }));

vi.mock("../../auth", () => ({ useAuth: () => ({ user: { company: 42 } }) }));
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ loading: false, hasPerm: () => true }),
}));
vi.mock("../../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api")>()),
  apiGet: mocks.get,
  apiPatch: mocks.patch,
}));

const row = (over: Record<string, unknown>) => ({
  source: "accounting",
  source_label: "الإعدادات المحاسبية",
  required_kind: null,
  configured: true,
  editable: true,
  own_screen_path: null,
  own_screen_label: null,
  ...over,
});

const SECTIONS = [
  {
    key: "control",
    label_ar: "حسابات المراقبة (العملاء والموردين)",
    rows: [
      row({
        field: "customer_control_account",
        label_ar: "حساب مراقبة العملاء",
        account: null,
        required_kind: "asset",
        configured: false,
      }),
    ],
  },
  {
    key: "invoicing",
    label_ar: "الفوترة المستحقة",
    rows: [
      row({
        field: "unbilled_revenue_account",
        label_ar: "الإيراد غير المفوتر",
        account: { id: 7, code: "4000", name_ar: "إيرادات المبيعات" },
        editable: false,
        own_screen_path: "/accounting/accounts",
        own_screen_label: "دليل الحسابات",
      }),
      row({
        field: "leave_provision_account",
        label_ar: "مخصص الإجازات",
        account: null,
        required_kind: "liability",
        configured: false,
      }),
    ],
  },
];

function setup() {
  mocks.get.mockImplementation((path: string) => {
    if (path.includes("account-links")) return Promise.resolve({ sections: SECTIONS });
    if (path.includes("accounting/accounts"))
      return Promise.resolve([
        { id: 7, code: "4000", name_ar: "إيرادات المبيعات", kind: "revenue", is_active: true },
        { id: 9, code: "2300", name_ar: "مخصص إجازات", kind: "liability", is_active: true },
      ]);
    return Promise.resolve({});
  });
}

function pick(label: string, text: string) {
  const input = screen.getByLabelText(label) as HTMLInputElement;
  fireEvent.focus(input);
  fireEvent.change(input, { target: { value: text } });
  const list = document.getElementById(input.getAttribute("aria-controls") as string) as HTMLElement;
  fireEvent.click(within(list).getByText(new RegExp(text)));
}

describe("ربط الحسابات المحاسبية", () => {
  it("يعرض حسابات المراقبة أولًا", async () => {
    setup();
    render(
      <MemoryRouter>
        <AccountMappingPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("حسابات المراقبة (العملاء والموردين)")).toBeTruthy());
    const headings = screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(headings[0]).toBe("حسابات المراقبة (العملاء والموردين)");
  });

  it("الصف اللي ليه شاشة خاصة للعرض فقط مع لينك للشاشة", async () => {
    setup();
    render(
      <MemoryRouter>
        <AccountMappingPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("الإيراد غير المفوتر")).toBeTruthy());
    // مفيش خانة اختيار للحقل ده — بيتعدّل من دليل الحسابات
    expect(screen.queryByLabelText("الإيراد غير المفوتر")).toBeNull();
    const readonly = document.querySelector('[data-readonly="true"]') as HTMLElement;
    expect(readonly.textContent).toContain("4000");
    const link = readonly.parentElement!.querySelector("a") as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe("/accounting/accounts");
    expect(screen.getByText("للعرض فقط")).toBeTruthy();
  });

  it("يحفظ كل ربط تغيّر على مسار account-links", async () => {
    setup();
    mocks.patch.mockResolvedValue({});
    render(
      <MemoryRouter>
        <AccountMappingPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByLabelText("مخصص الإجازات")).toBeTruthy());
    pick("مخصص الإجازات", "مخصص إجازات");
    fireEvent.click(screen.getByRole("button", { name: /حفظ الربط/ }));
    await waitFor(() => expect(mocks.patch).toHaveBeenCalled());
    const [path, body] = mocks.patch.mock.calls[0];
    expect(path).toBe("/accounting/account-links/");
    expect(body).toMatchObject({ source: "accounting", field: "leave_provision_account", account: 9 });
  });

  it("يعرض رفض الخادم كما هو", async () => {
    setup();
    mocks.patch.mockRejectedValue(new Error("الحساب تابع لشركة أخرى — اختر حسابًا من دليل شركتك."));
    render(
      <MemoryRouter>
        <AccountMappingPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByLabelText("مخصص الإجازات")).toBeTruthy());
    pick("مخصص الإجازات", "مخصص إجازات");
    fireEvent.click(screen.getByRole("button", { name: /حفظ الربط/ }));
    await waitFor(() => expect(screen.getByText(/تابع لشركة أخرى/)).toBeTruthy());
  });
});
