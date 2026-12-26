import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiGetPage: vi.fn(),
    apiDownload: vi.fn(),
  };
});

vi.mock("../../../auth", () => ({
  useAuth: () => ({ user: { id: 1, username: "owner", company: 7 } }),
}));

import { apiDownload, apiGet, apiGetPage } from "../../../api";
import AuditLogPage from "../AuditLog";

const mockedGet = vi.mocked(apiGet);
const mockedPage = vi.mocked(apiGetPage);
const mockedDownload = vi.mocked(apiDownload);

const ENTRY = {
  id: 11,
  user: 1,
  user_name: "أحمد الشاعر",
  action: "update",
  action_label: "تعديل",
  resource_type: "sales_invoice",
  resource_label: "فاتورة مبيعات",
  module: "retail",
  module_label: "تجارة وتجزئة",
  object_id: 3,
  label: "SI-00012",
  sentence: "أحمد الشاعر عدّل فاتورة مبيعات رقم SI-00012 — غيّر السعر من 100 إلى 120",
  changes: [{ field: "unit_price", label: "السعر", old: "100", new: "120" }],
  status: null,
  details_rows: [],
  details: {},
  created_at: "2026-12-26T10:15:00+02:00",
};

const FILTERS = {
  modules: [{ value: "retail", label: "تجارة وتجزئة", resource_types: ["sales_invoice"] }],
  resources: [{ value: "sales_invoice", label: "فاتورة مبيعات", module: "retail" }],
  actions: [
    { value: "create", label: "إنشاء", used: true },
    { value: "update", label: "تعديل", used: true },
  ],
};

function routeGet(logs: unknown[]) {
  mockedGet.mockImplementation((path: string) => {
    if (path.includes("/audit/logs/filters/")) return Promise.resolve(FILTERS as never);
    if (path.includes("/core/users/")) return Promise.resolve([] as never);
    return Promise.resolve([] as never);
  });
  mockedPage.mockImplementation((path: string) => {
    if (path.includes("/audit/logs/")) {
      return Promise.resolve({ count: logs.length, next: null, previous: null, results: logs } as never);
    }
    return Promise.resolve({ count: 0, next: null, previous: null, results: [] } as never);
  });
}

beforeEach(() => {
  mockedGet.mockReset();
  mockedPage.mockReset();
  mockedDownload.mockReset();
});

describe("سجل التدقيق — العرض والتصفية", () => {
  it("يعرض الحدث كجملة عربية واحدة بدل كود الحركة", async () => {
    routeGet([ENTRY]);

    render(<AuditLogPage />);

    expect(await screen.findByText(/عدّل فاتورة مبيعات رقم SI-00012/)).toBeInTheDocument();
    expect(screen.queryByText("update")).not.toBeInTheDocument();
  });

  it("يفتح سطر «قبل/بعد» بالحقل بالعربي والقيمتين", async () => {
    routeGet([ENTRY]);
    render(<AuditLogPage />);

    await screen.findByText(/عدّل فاتورة مبيعات/);
    fireEvent.click(screen.getByRole("button", { name: "عرض التفصيل" }));

    expect(screen.getByText("الحقل")).toBeInTheDocument();
    expect(screen.getByText("السعر")).toBeInTheDocument();
    // القيم داخل جدول «قبل/بعد» نفسه (لا في سطر الجملة ولا في قائمة حجم الصفحة).
    const cells = [...document.querySelectorAll(".audit-changes td")].map((cell) => cell.textContent);
    expect(cells).toEqual(["السعر", "100", "120"]);
  });

  it("يرسل الفلاتر للخادم (الموديول والحركة والفترة) عند البحث", async () => {
    routeGet([ENTRY]);
    render(<AuditLogPage />);

    await screen.findByText(/عدّل فاتورة مبيعات/);
    fireEvent.change(screen.getByLabelText("الموديول"), { target: { value: "retail" } });
    fireEvent.change(screen.getByLabelText("نوع الحركة"), { target: { value: "update" } });
    fireEvent.click(screen.getByRole("button", { name: "بحث" }));

    await waitFor(() => {
      const called = mockedPage.mock.calls.map(([path]) => path).filter((path) => path.includes("/audit/logs/?"));
      expect(called.at(-1)).toContain("module=retail");
      expect(called.at(-1)).toContain("action=update");
      expect(called.at(-1)).toContain("page=1");
    });
  });

  it("يبحث برقم المستند", async () => {
    routeGet([ENTRY]);
    render(<AuditLogPage />);

    await screen.findByText(/عدّل فاتورة مبيعات/);
    fireEvent.change(screen.getByLabelText("المستند (رقمه)"), { target: { value: "SI-00012" } });
    fireEvent.click(screen.getByRole("button", { name: "بحث" }));

    await waitFor(() => {
      const called = mockedPage.mock.calls.map(([path]) => path).filter((path) => path.includes("/audit/logs/?"));
      expect(called.at(-1)).toContain("q=SI-00012");
    });
  });

  it("يصدّر بنفس الفلاتر المطبَّقة", async () => {
    routeGet([ENTRY]);
    render(<AuditLogPage />);

    await screen.findByText(/عدّل فاتورة مبيعات/);
    fireEvent.change(screen.getByLabelText("الموديول"), { target: { value: "retail" } });
    fireEvent.click(screen.getByRole("button", { name: "بحث" }));
    fireEvent.click(screen.getByRole("button", { name: "تصدير Excel" }));

    await waitFor(() => expect(mockedDownload).toHaveBeenCalled());
    const [path] = mockedDownload.mock.calls[0];
    expect(path).toContain("module=retail");
    expect(path).toContain("export=xlsx");
  });

  it("يعرض «لا توجد أحداث مطابقة» عند سجل فارغ", async () => {
    routeGet([]);
    render(<AuditLogPage />);

    expect(await screen.findByText("لا توجد أحداث مطابقة.")).toBeInTheDocument();
  });

  it("يمنع البحث عند فترة مقلوبة", async () => {
    routeGet([ENTRY]);
    render(<AuditLogPage />);

    await screen.findByText(/عدّل فاتورة مبيعات/);
    const from = screen.getByLabelText("من تاريخ");
    const to = screen.getByLabelText("إلى تاريخ");
    fireEvent.change(from, { target: { value: "2026-12-31" } });
    fireEvent.change(to, { target: { value: "2026-12-01" } });

    expect(await screen.findByText(/تاريخ «من» أكبر من تاريخ «إلى»/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "بحث" })).toBeDisabled();
  });
});
