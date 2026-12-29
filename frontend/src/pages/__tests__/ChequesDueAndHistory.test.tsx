// بند ٣٦: الشيكات المودعة للتحصيل ولم تُصفَّ بعد — كان الخادم يرسلها في
// `under_collection` والشاشة تتجاهلها، والعدد المعروض كان طول الصفحة لا العدد.
// بند ٣٧: تاريخ التصفية وتاريخ الارتداد والقيد العكسي — سجل تاريخي في الجدول.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import { apiGet } from "../../api";
import ChequesPage from "../cheques/Cheques";

const cleared = {
  id: 1,
  kind: "RECEIVED",
  cheque_number: "CH-CLEARED",
  bank_name: "بنك القاهرة",
  amount: "1500.00",
  issue_date: "2026-01-05",
  due_date: "2026-02-05",
  partner_name: "شركة النور",
  status: "CLEARED",
  journal_entry_number: "JV-70",
  cleared_date: "2026-02-06",
};
const bounced = {
  ...cleared,
  id: 2,
  cheque_number: "CH-BOUNCED",
  status: "BOUNCED",
  cleared_date: null,
  bounced_date: "2026-02-12",
  reversal_entry_number: "JV-77",
  bounce_fees_total: "150.00",
};
const deposited = {
  ...cleared,
  id: 3,
  cheque_number: "CH-DEPOSITED",
  status: "UNDER_COLLECTION",
  cleared_date: null,
  journal_entry_number: null,
};

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.startsWith("/cheques/cheques/due/")) {
      return Promise.resolve({
        due_today: [],
        overdue: [],
        due_soon: [],
        under_collection_overdue: [],
        // الشيك المودع للتحصيل: صف واحد في الصفحة، وسبعة على الخادم.
        under_collection: [deposited],
        counts: {
          due_today: 0,
          overdue: 0,
          due_soon: 0,
          under_collection_overdue: 0,
          under_collection: 7,
        },
        has_next: { under_collection: true },
      } as never);
    }
    if (path.startsWith("/cheques/cheques/")) {
      return Promise.resolve([cleared, bounced, deposited] as never);
    }
    return Promise.resolve([] as never);
  });
});

describe("شاشة الشيكات", () => {
  it("تعرض الشيكات المودعة للتحصيل بعددها الحقيقي من الخادم", async () => {
    render(
      <MemoryRouter>
        <ChequesPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText(/مودعة للتحصيل ولم تُصفَّ بعد \(7\)/)).toBeTruthy();
    expect(screen.getAllByText(/CH-DEPOSITED/).length).toBeGreaterThan(0);
    // القائمة صفحة أولى فقط، فيُقال ذلك بدل إيهام المستخدم أنها كلها.
    expect(screen.getByText(/تُعرض أول صفحة من كل مجموعة/)).toBeTruthy();
  });

  it("تعرض تاريخ التصفية وتاريخ الارتداد والقيد العكسي", async () => {
    render(
      <MemoryRouter>
        <ChequesPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText(/تصفية 06\/02\/2026/)).toBeTruthy();
    expect(screen.getByText(/ارتداد 12\/02\/2026/)).toBeTruthy();
    // القيد العكسي انتقل من نص تحت الحالة إلى عمود «القيد» كرابط يُفتح.
    expect(screen.getByText(/عكسي JV-77/)).toBeTruthy();
    // بند ٣١: رسوم الارتداد من حركات الخزينة، لا عمود في الشيك.
    expect(screen.getByText(/رسوم ارتداد 150\.00/)).toBeTruthy();
  });
});
