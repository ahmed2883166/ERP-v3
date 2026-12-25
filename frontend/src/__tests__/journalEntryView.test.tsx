// شاشة قيود اليومية: فتح القيد من الصف، وبحث محلي داخل الجدول.
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const journal = {
  id: 1,
  number: "JE-0001",
  entry_date: "2026-12-20",
  status: "POSTED",
  description: "بيع فاتورة INV-500",
  source_type: "sales_invoice",
  source_id: "500",
  source_label: "فاتورة بيع",
  source_document_type: "sales_invoice",
  source_number: "INV-500",
  lines: [
    { account: 1, account_code: "1100", account_name: "العملاء", debit: "1000.00", credit: "0.00" },
    { account: 2, account_code: "4000", account_name: "إيرادات المبيعات", debit: "0.00", credit: "1000.00" },
  ],
};

const manualJournal = {
  id: 2,
  number: "JE-0002",
  entry_date: "2026-12-21",
  status: "POSTED",
  description: "مصروف إيجار",
  source_type: "",
  source_label: "قيد يدوي",
  lines: [
    { account: 3, account_code: "6100", account_name: "مصروف إيجار", debit: "300.00", credit: "0.00" },
    { account: 4, account_code: "1200", account_name: "البنك", debit: "0.00", credit: "300.00" },
  ],
};

vi.mock("../auth", () => ({
  useAuth: () => ({ user: { id: 1, company: 42, branch: 1 }, authed: true, loading: false }),
}));

vi.mock("../permissions", () => ({
  usePermissions: () => ({ loading: false, hasPerm: () => true }),
}));

vi.mock("../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../api")>();
  return {
    ...original,
    apiGet: vi.fn((path: string) => {
      const detail = path.match(/^\/accounting\/journals\/(\d+)\//);
      if (detail) return Promise.resolve(detail[1] === "2" ? manualJournal : journal);
      if (path.startsWith("/accounting/journals/")) return Promise.resolve([journal, manualJournal]);
      if (path.startsWith("/accounting/journals/source-groups/")) return Promise.resolve({ groups: [], total: 0 });
      return Promise.resolve([]);
    }),
  };
});

import JournalsPage from "../pages/Journals";

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/accounting/journals"]}>
      <JournalsPage />
    </MemoryRouter>,
  );
}

describe("فتح قيد من شاشة القيود", () => {
  it("الضغط على الصف يفتح القيد كاملًا بسطوره وإجماليه", async () => {
    renderPage();
    const row = await screen.findByText("JE-0001");
    fireEvent.click(row);

    expect(await screen.findByText("القيد رقم JE-0001")).toBeInTheDocument();
    // السطور بالحساب والمدين/الدائن
    expect(screen.getByText("1100 — العملاء")).toBeInTheDocument();
    expect(screen.getByText("4000 — إيرادات المبيعات")).toBeInTheDocument();
    // الإجمالي في ذيل الجدول وشريط التوازن
    expect(screen.getAllByText("1,000.00").length).toBeGreaterThan(0);
    expect(screen.getByText(/القيد متوازن/)).toBeInTheDocument();
    // المصدر ورابط المستند الأصلي
    expect(screen.getByText("فاتورة بيع — INV-500")).toBeInTheDocument();
    expect(screen.getByText("فتح المستند")).toBeInTheDocument();
  });

  it("زرار «عرض» يفتح نفس القيد، و«إغلاق» يقفله", async () => {
    renderPage();
    const buttons = await screen.findAllByText("عرض");
    fireEvent.click(buttons[0]);
    expect(await screen.findByText("القيد رقم JE-0001")).toBeInTheDocument();

    fireEvent.click(screen.getByText("إغلاق"));
    await waitFor(() => expect(screen.queryByText("القيد رقم JE-0001")).not.toBeInTheDocument());
  });

  it("القيود اليدوية تُسمّى بلا مستند", async () => {
    renderPage();
    fireEvent.click(await screen.findByText("JE-0002"));
    expect(await screen.findByText("القيد رقم JE-0002")).toBeInTheDocument();
    expect(screen.getByText("قيد يدوي — بلا مستند")).toBeInTheDocument();
  });
});

describe("البحث المحلي داخل جدول القيود", () => {
  it("يبحث باسم الحساب لا بالبيان فقط", async () => {
    renderPage();
    await screen.findByText("JE-0001");
    const box = screen.getByLabelText("بحث في قيود اليومية");
    fireEvent.change(box, { target: { value: "إيرادات" } });
    expect(screen.getByText("JE-0001")).toBeInTheDocument();
    expect(screen.queryByText("JE-0002")).not.toBeInTheDocument();
  });

  it("يبحث برقم المستند الأصلي", async () => {
    renderPage();
    await screen.findByText("JE-0001");
    fireEvent.change(screen.getByLabelText("بحث في قيود اليومية"), { target: { value: "INV-500" } });
    expect(screen.getByText("JE-0001")).toBeInTheDocument();
    expect(screen.queryByText("JE-0002")).not.toBeInTheDocument();
  });

  it("مسح البحث يرجع كل الصفوف", async () => {
    renderPage();
    await screen.findByText("JE-0001");
    const box = screen.getByLabelText("بحث في قيود اليومية");
    fireEvent.change(box, { target: { value: "إيجار" } });
    expect(screen.queryByText("JE-0001")).not.toBeInTheDocument();
    fireEvent.change(box, { target: { value: "" } });
    expect(screen.getByText("JE-0001")).toBeInTheDocument();
    expect(screen.getByText("JE-0002")).toBeInTheDocument();
  });

  it("لا نتائج = رسالة واضحة", async () => {
    renderPage();
    await screen.findByText("JE-0001");
    fireEvent.change(screen.getByLabelText("بحث في قيود اليومية"), { target: { value: "غير موجود" } });
    expect(screen.getByText("لا توجد قيود مطابقة للبحث.")).toBeInTheDocument();
  });
});
