// بند ٧ من تقرير ١٧ ديسمبر العميق (شاشات وتجربة بصرية) — اختبارات البنود
// ٢ و٣ و٤ و٥ و٨ و٩. البند ١ له اختباره في pagesRouted.test.ts.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  permissions: [] as string[],
  branch: 2 as number | null,
  treasury: [] as { id: number; name: string; kind: string }[],
  post: vi.fn(),
}));

vi.mock("../auth", () => ({
  useAuth: () => ({ user: { id: 1, company: 42, branch: mocks.branch }, authed: true, loading: false }),
}));
vi.mock("../permissions", () => ({
  usePermissions: () => ({
    loading: false,
    hasPerm: (code: string) => mocks.permissions.includes(code),
  }),
}));
vi.mock("../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../api")>();
  return {
    ...original,
    apiGet: vi.fn((path: string) => {
      if (path.includes("/core/branches/"))
        return Promise.resolve([
          { id: 1, name: "فرع الإسكندرية" },
          { id: 2, name: "الفرع الرئيسي" },
          { id: 3, name: "فرع طنطا" },
        ]);
      if (path.includes("/treasury/accounts/")) return Promise.resolve(mocks.treasury);
      if (path.includes("/currency/list/"))
        return Promise.resolve({
          base_currency: { id: 1, code: "EGP", name_ar: "جنيه" },
          currencies: [{ id: 1, code: "EGP", name_ar: "جنيه" }],
        });
      return Promise.resolve([]);
    }),
    apiPost: mocks.post,
  };
});

import InvoicesPage from "../pages/Invoices";
import { useBusyGuard } from "../hooks/useBusyGuard";
import { localizeDetail } from "../api";

function renderInvoiceForm(permissions: string[]) {
  mocks.permissions = permissions;
  return render(
    <MemoryRouter initialEntries={["/retail/invoices/new"]}>
      <Routes>
        <Route path="/retail/invoices/new" element={<InvoicesPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("بند ٢ — تفاصيل DRF الإنجليزية الخام", () => {
  it("يعرّب التفاصيل القياسية ويترك نص الخادم العربي", () => {
    expect(localizeDetail("Not found.")).toBe("العنصر غير موجود.");
    expect(localizeDetail("Method \"POST\" not allowed.")).toBe(
      "هذا الإجراء (POST) غير مسموح على هذا العنوان.",
    );
    expect(localizeDetail("You do not have permission to perform this action.")).toBe(
      "ليس لديك صلاحية لتنفيذ هذا الإجراء.",
    );
    expect(localizeDetail("الفرع مغلق في هذه الفترة")).toBe("الفرع مغلق في هذه الفترة");
    expect(localizeDetail("detail: You do not have permission to perform this action.")).toBe(
      "ليس لديك صلاحية لتنفيذ هذا الإجراء.",
    );
    expect(localizeDetail("detail: server denial")).toBe("server denial");
  });
});

describe("بند ٣ — مشاهدة فقط على مسار الإنشاء", () => {
  it("يفسّر للمستخدم سبب الصفحة الفارغة بدل نموذج مختفٍ", async () => {
    renderInvoiceForm(["retail:view"]);
    expect(await screen.findByText("لا يمكن إنشاء فاتورة")).toBeInTheDocument();
    expect(screen.getByText(/retail:create/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "العودة إلى قائمة الفواتير" })).toBeInTheDocument();
    expect(screen.queryByText("بيانات الفاتورة")).not.toBeInTheDocument();
  });
});

describe("بند ٤ — منتقي الفرع", () => {
  it("لا يعرض إلا فرع المستخدم لغير حامل core:branch_all", async () => {
    renderInvoiceForm(["retail:view", "retail:create"]);
    const select = await screen.findByLabelText("الفرع");
    const options = within(select).getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual(["— اختر الفرع —", "الفرع الرئيسي"]);
  });

  it("يعرض كل الفروع لحامل core:branch_all", async () => {
    renderInvoiceForm(["retail:view", "retail:create", "core:branch_all"]);
    const select = await screen.findByLabelText("الفرع");
    expect(within(select).getAllByRole("option")).toHaveLength(4);
  });
});

describe("بند ٩ — شركة بلا حساب خزينة", () => {
  it("تشرح لماذا قائمة النقدي فارغة وتدل على إنشاء حساب", async () => {
    mocks.treasury = [];
    renderInvoiceForm(["retail:view", "retail:create"]);
    expect(await screen.findByText(/لا يوجد حساب خزينة أو بنك لهذه الشركة/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "أنشئ حساب خزينة أولًا" })).toBeInTheDocument();
  });
});

describe("بند ٥ — حارس الانشغال (شاشتا النقل)", () => {
  // الشاشات تلتقط خطأ العملية داخل الدالة المحروسة (كما في run وsubmit)،
  // فالحارس لا يرمي شيئًا للخارج — وهذا ما يحاكيه هذا المكوّن.
  function Probe({ fn }: { fn: () => Promise<unknown> }) {
    const [error, setError] = useState("");
    const { busy, guard } = useBusyGuard();
    const onClick = () => {
      void guard(async () => {
        try {
          await fn();
        } catch {
          setError("فشل الحفظ");
        }
      });
    };
    return (
      <div>
        <button onClick={onClick} disabled={busy}>
          {busy ? "جارٍ…" : "حفظ"}
        </button>
        {error && <span>{error}</span>}
      </div>
    );
  }

  it("ضغطتان متتاليتان = نداء واحد", async () => {
    let resolve!: () => void;
    const fn = vi.fn(() => new Promise<void>((r) => { resolve = r; }));
    render(<Probe fn={fn} />);
    const button = screen.getByRole("button");
    fireEvent.click(button);
    fireEvent.click(button);
    fireEvent.click(button);
    expect(fn).toHaveBeenCalledTimes(1);
    await act(async () => { resolve(); });
    await waitFor(() => expect(screen.getByRole("button")).toBeEnabled());
    fireEvent.click(screen.getByRole("button"));
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("الفشل لا يترك القفل مقفولًا", async () => {
    const fn = vi.fn().mockRejectedValue(new Error("خطأ"));
    render(<Probe fn={fn} />);
    fireEvent.click(screen.getByRole("button"));
    expect(await screen.findByText("فشل الحفظ")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button")).toBeEnabled());
    fireEvent.click(screen.getByRole("button"));
    expect(fn).toHaveBeenCalledTimes(2);
  });
});
