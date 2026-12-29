import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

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
  it("كل حدث سطر واحد: التاريخ · العملية · المستخدم · الموديول · المستند", async () => {
    routeGet([ENTRY]);

    render(<AuditLogPage />);

    for (const header of ["التاريخ", "العملية", "المستخدم", "الموديول", "المستند", "التفاصيل"]) {
      expect(await screen.findByRole("columnheader", { name: header })).toBeInTheDocument();
    }
    // صف واحد للحدث (+ صف الرأس) — مفيش صف تفاصيل منفصل تحته.
    const rows = screen.getAllByRole("row");
    expect(rows).toHaveLength(2);
    const row = within(rows[1]);
    // العملية بالعربي لا بكود الحركة، وكل الأعمدة في نفس السطر.
    expect(row.getByText("تعديل")).toBeInTheDocument();
    expect(row.queryByText("update")).toBeNull();
    expect(row.getByText("أحمد الشاعر")).toBeInTheDocument();
    expect(row.getByText("تجارة وتجزئة")).toBeInTheDocument();
    expect(row.getByText("SI-00012")).toBeInTheDocument();
  });

  it("«قبل/بعد» سطر واحد مختصر يتفتح جوه الخلية", async () => {
    routeGet([ENTRY]);
    render(<AuditLogPage />);

    const details = await screen.findByRole("button", { name: /السعر: 100 ← 120/ });
    // قبل الضغط: سطر واحد مقصوص بنفس نص التفاصيل، ومفيش جدول «قبل/بعد».
    expect(document.querySelectorAll(".audit-changes")).toHaveLength(0);
    expect(details).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(details);
    expect(details).toHaveAttribute("aria-expanded", "true");
    expect(details.className).toContain("is-open");
  });

  it("أكثر من حقلين: العدد وأول حقلين ثم «…»", async () => {
    routeGet([
      {
        ...ENTRY,
        changes: [
          { field: "a", label: "الإجمالي", old: "1000", new: "900" },
          { field: "b", label: "الخصم", old: "0", new: "100" },
          { field: "c", label: "الضريبة", old: "140", new: "126" },
        ],
      },
    ]);
    render(<AuditLogPage />);

    expect(
      await screen.findByText(/3 حقول: الإجمالي: 1000 ← 900 · الخصم: 0 ← 100 …/),
    ).toBeInTheDocument();
  });

  it("يرسل الفلاتر للخادم (الموديول والحركة والفترة) عند البحث", async () => {
    routeGet([ENTRY]);
    render(<AuditLogPage />);

    // السطر بقى أعمدة منفصلة (العملية · المستند) مش جملة واحدة، فمفيش
    // «عدّل فاتورة مبيعات» كنص واحد — ننتظر رقم المستند الظاهر في عمود المستند.
    await screen.findByText("SI-00012");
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

    // السطر بقى أعمدة منفصلة (العملية · المستند) مش جملة واحدة، فمفيش
    // «عدّل فاتورة مبيعات» كنص واحد — ننتظر رقم المستند الظاهر في عمود المستند.
    await screen.findByText("SI-00012");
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

    // السطر بقى أعمدة منفصلة (العملية · المستند) مش جملة واحدة، فمفيش
    // «عدّل فاتورة مبيعات» كنص واحد — ننتظر رقم المستند الظاهر في عمود المستند.
    await screen.findByText("SI-00012");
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

    // السطر بقى أعمدة منفصلة (العملية · المستند) مش جملة واحدة، فمفيش
    // «عدّل فاتورة مبيعات» كنص واحد — ننتظر رقم المستند الظاهر في عمود المستند.
    await screen.findByText("SI-00012");
    const from = screen.getByLabelText("من تاريخ");
    const to = screen.getByLabelText("إلى تاريخ");
    fireEvent.change(from, { target: { value: "2026-12-31" } });
    fireEvent.change(to, { target: { value: "2026-12-01" } });

    expect(await screen.findByText(/تاريخ «من» أكبر من تاريخ «إلى»/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "بحث" })).toBeDisabled();
  });
});
