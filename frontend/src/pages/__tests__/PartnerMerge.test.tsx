// تاب «دمج مكرر»: المعاينة تعرض كل مستند مرة واحدة. جهات الاتصال لها صفها
// المستقل بعددها من `contacts`، فوجودها كذلك داخل `moved` كان يطلع صفين
// لنفس الرقم بمسميين مختلفين («جهات اتصال» و«جهات الاتصال»).
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../../api", () => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
}));

import { apiGet } from "../../api";
import { PartnerMerge } from "../partnerMerge";

const PARTNER = {
  id: 1,
  name: "محمد عبد الرحمن للعمالة",
  code: "C-001",
} as never;

const CANDIDATES = [
  PARTNER,
  { id: 2, name: "محمد عبدالرحمن للعمالة (مكرر)", code: "C-014" } as never,
];

const PREVIEW = {
  primary_id: 1,
  primary_name: "محمد عبد الرحمن للعمالة",
  duplicate_id: 2,
  duplicate_name: "محمد عبدالرحمن للعمالة (مكرر)",
  moved: {
    "retail.SalesInvoice": 3,
    "partners.PartnerContact": 2,
  },
  contacts: 2,
  balances: { primary: "456.00", duplicate: "120.00", total: "576.00" },
  conflicts: [],
  needs_confirmation: false,
};

describe("PartnerMerge", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockResolvedValue(PREVIEW);
  });

  it("يعرض جهات الاتصال مرة واحدة في المعاينة", async () => {
    render(
      <PartnerMerge
        partner={PARTNER}
        isCustomer
        companyId={1}
        candidates={CANDIDATES}
        onMerged={async () => {}}
      />,
    );

    const select = document.querySelector("select") as HTMLSelectElement;
    fireEvent.change(select, { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: /معاينة/ }));

    await waitFor(() => expect(apiGet).toHaveBeenCalled());
    await screen.findByText("فواتير بيع");

    // صف واحد لجهات الاتصال بعددها، ولا صف «جهات اتصال» من moved.
    expect(screen.queryByText("جهات اتصال")).toBeNull();
    expect(screen.getAllByText("جهات الاتصال")).toHaveLength(1);
    expect(screen.getByText("2")).toBeTruthy();
  });
});
