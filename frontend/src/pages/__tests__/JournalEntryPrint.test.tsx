import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
    apiPut: vi.fn(),
    apiDelete: vi.fn(),
  };
});
vi.mock("../../auth", () => ({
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
vi.mock("../../permissions", () => ({
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: () => true,
  }),
}));

import { apiGet } from "../../api";
import { PrintDocumentButton } from "../../components/PrintDocumentButton";
import type { PrintDocument } from "../../components/PrintPreview";
import JournalsPage from "../Journals";

const mockedGet = vi.mocked(apiGet);

/** ورقة قيد كما يبنيها الخادم (printing/documents.py::build_journal_entry). */
const journalSheet: PrintDocument = {
  doc_type: "journal_entry",
  title: "قيد يومية رقم JE-0001",
  template: "classic",
  company: { name: "شركة النور", tax_number: "123-456-789" },
  branch: { name: "الفرع الرئيسي", address: "شارع البحر" },
  currency: { code: "EGP", name_ar: "جنيه مصري", symbol: "ج.م" },
  meta: [
    { label: "التاريخ", value: "01/12/2026" },
    { label: "البيان", value: "قيد افتتاحي" },
    { label: "الحالة", value: "مرحّل" },
  ],
  columns: ["الحساب", "مدين", "دائن", "مركز التكلفة", "البيان"],
  column_widths: [38, 14, 14, 16, 18],
  numeric_columns: [1, 2],
  rows: [
    { cells: ["1000 — النقدية بالخزينة", "50,000.00", "0.00", "", "رصيد افتتاحي"] },
    { cells: ["3100 — رأس المال", "0.00", "50,000.00", "", ""] },
  ],
  totals: [
    { label: "إجمالي المدين", value: "50,000.00", strong: true },
    { label: "إجمالي الدائن", value: "50,000.00", strong: true },
  ],
  amount_in_words: "فقط خمسون ألف جنيه مصري لا غير",
  qr_svg: "",
};

const journalRow = {
  id: 4,
  number: "JE-0004",
  entry_date: "2026-12-01",
  status: "POSTED",
  description: "قيد افتتاحي",
  source_type: "",
  lines: [
    { account_name: "النقدية بالخزينة", debit: 50000, credit: 0 },
    { account_name: "رأس المال", debit: 0, credit: 50000 },
  ],
};

function mockApi() {
  mockedGet.mockImplementation((url: string) => {
    if (url.startsWith("/printing/documents/journal_entry/")) {
      return Promise.resolve(journalSheet);
    }
    if (url.startsWith("/accounting/journals/source-groups/")) {
      return Promise.resolve({ groups: [], total: 0 });
    }
    if (url.startsWith("/accounting/journals/")) {
      return Promise.resolve([journalRow]);
    }
    if (url.startsWith("/core/periods/")) return Promise.resolve([]);
    if (url.startsWith("/accounting/accounts/")) return Promise.resolve([]);
    return Promise.resolve([]);
  });
}

describe("طباعة قيد اليومية", () => {
  beforeEach(() => {
    mockedGet.mockReset();
    mockApi();
  });

  it("تعرض ورقة القيد أعمدة ثابتة وأرقامًا في أعمدة محاذاة", async () => {
    render(
      <MemoryRouter>
        <PrintDocumentButton docType="journal_entry" id={4} open onClose={() => {}} />
      </MemoryRouter>,
    );

    expect(await screen.findByText("قيد يومية رقم JE-0001")).toBeTruthy();
    expect(mockedGet).toHaveBeenCalledWith("/printing/documents/journal_entry/4/?company=1");

    const table = document.querySelector(".print-area table");
    expect(table?.className).toContain("print-table-fixed");
    // عرض ثابت لكل عمود: بطول عدد الأعمدة نفسه، فلا عمود يخرج عن الورقة.
    expect(document.querySelectorAll(".print-area colgroup col")).toHaveLength(5);

    const firstRow = document.querySelectorAll(".print-area tbody tr")[0];
    const cells = firstRow.querySelectorAll("td");
    expect(cells[1].className).toContain("num");
    expect(cells[2].className).toContain("num");
    expect(cells[0].className).not.toContain("num");

    expect(screen.getByText("إجمالي المدين")).toBeTruthy();
    expect(screen.getByText("فقط خمسون ألف جنيه مصري لا غير")).toBeTruthy();
  });

  it("زر الطباعة في صف القيد يفتح معاينة القيد نفسه", async () => {
    render(
      <MemoryRouter>
        <JournalsPage />
      </MemoryRouter>,
    );

    // زر الطباعة داخل قائمة إجراءات الصف (الأساسي هو «عرض»).
    fireEvent.click(await screen.findByTitle("إجراءات أخرى"));
    fireEvent.click(await screen.findByRole("button", { name: "طباعة" }));

    await waitFor(() =>
      expect(mockedGet).toHaveBeenCalledWith("/printing/documents/journal_entry/4/?company=1"),
    );
    expect(await screen.findByText("قيد يومية رقم JE-0001")).toBeTruthy();
  });
});
