import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { apiGet, contractingApi, type MaterialIssue, type MaterialIssueReturn } from "../../api";
import MaterialIssuesPage from "./MaterialIssues";
import MaterialIssueReturnsPage from "./MaterialIssueReturns";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({ user: { id: 1, company: 7 }, loading: false }),
}));
const permissions = { canReverse: true };
vi.mock("../../permissions", () => ({
  usePermissions: () => ({
    loading: false,
    hasPerm: (permission: string) => permission === "contracting:reverse" && permissions.canReverse,
  }),
}));

const issuesPath = "/contracting/material-issues";
const returnsPath = "/contracting/material-issue-returns";
const first: MaterialIssue = {
  id: 11, branch: 4, project: 1, project_name: "مشروع أ", product: 1, product_name: "حديد",
  number: "MI-0011", quantity: 100, returned_quantity: 0, remaining_quantity: 100,
  unit_cost: 20, total_cost: 2000, issue_date: "2025-12-01", status: "POSTED",
};
const exhausted: MaterialIssue = {
  ...first, id: 22, number: "MI-0022", project_name: "مشروع ب", returned_quantity: 100, remaining_quantity: 0,
};
const posted: MaterialIssueReturn = {
  id: 51, branch: 4, material_issue: 11, material_issue_number: first.number,
  number: "MIR-0051", project_name: first.project_name, product: 1, product_name: "حديد",
  quantity: 30, warehouse: 9, warehouse_name: "مخزن المشروع", total_cost: 600,
  return_date: "2025-12-01", journal_entry: 93, status: "POSTED",
};
const older: MaterialIssueReturn = {
  ...posted, id: 62, material_issue: 22, material_issue_number: exhausted.number,
  number: "MIR-0062", project_name: exhausted.project_name, quantity: 100, total_cost: 2000,
};

let issueRows: MaterialIssue[];
let firstReturns: MaterialIssueReturn[];
const issueList = vi.spyOn(contractingApi.materialIssues, "list");
const returnList = vi.spyOn(contractingApi.materialIssueReturns, "list");
const createReturn = vi.spyOn(contractingApi.materialIssues, "partialReturn");
const confirm = vi.spyOn(window, "confirm");

function CurrentQuery() {
  return <output aria-label="اختيار الرابط">{useLocation().search}</output>;
}
function renderAt(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={issuesPath} element={<MaterialIssuesPage />} />
        <Route path={returnsPath} element={<MaterialIssueReturnsPage />} />
      </Routes>
      <CurrentQuery />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  permissions.canReverse = true;
  issueRows = [first, exhausted];
  firstReturns = [];
  issueList.mockImplementation(async () => issueRows);
  returnList.mockImplementation(async (_company, opts) => {
    if (opts?.material_issue === first.id) return firstReturns;
    if (opts?.material_issue === exhausted.id) return [older];
    throw new Error("قائمة المرتجعات يجب أن تُطلب لصرفية محددة");
  });
  vi.mocked(apiGet).mockImplementation(async (path) =>
    path === "/warehouses/warehouses/?company=7&branch=4" ? [{ id: 9, name: "مخزن المشروع" }] : [],
  );
  confirm.mockReturnValue(true);
  createReturn.mockImplementation(async () => {
    issueRows = [{ ...first, returned_quantity: 30, remaining_quantity: 70 }, exhausted];
    firstReturns = [posted];
    return { ...posted, remaining_quantity: "70.000", returned_quantity: "30.000" };
  });
});

describe("مرتجعات صرفيات المواد", () => {
  it("يرحّل 30 من صرفية 100 من رابطها، ويعرض المتبقي 70 ومرتجع هذه الصرفية فقط", async () => {
    renderAt(issuesPath);
    fireEvent.click(await screen.findByRole("link", { name: "مرتجع جزئي" }));
    const quantity = await screen.findByRole("spinbutton", { name: /الكمية المرتجعة/ });
    expect(screen.getByLabelText("اختيار الرابط")).toHaveTextContent("?issue=11");
    expect(quantity).toHaveAttribute("max", "100");
    await screen.findByRole("option", { name: "مخزن المشروع" });
    fireEvent.change(quantity, { target: { value: "30" } });
    fireEvent.change(screen.getByRole("combobox", { name: /المخزن المستلم/ }), { target: { value: "9" } });
    fireEvent.click(screen.getByRole("button", { name: "حفظ وترحيل المرتجع" }));
    expect(createReturn).toHaveBeenCalledExactlyOnceWith(11, expect.objectContaining({
      quantity: "30.000", warehouse: 9,
    }));
    const history = await screen.findByRole("table");
    expect(within(history).getByText("MIR-0051")).toBeInTheDocument();
    expect(within(history).queryByText("MIR-0062")).not.toBeInTheDocument();
    expect(quantity).toHaveAttribute("max", "70");
  });

  it("يفتح رابط الصرفية ثم يغيّر الاختيار ويعرض تاريخ الصرفية المستنفدة من غير نموذج إنشاء", async () => {
    firstReturns = [posted];
    renderAt(`${returnsPath}?issue=11`);
    expect(await screen.findByText("MIR-0051")).toBeInTheDocument();
    const picker = screen.getByRole("combobox", { name: "الصرفية" });
    fireEvent.change(picker, { target: { value: "22" } });
    expect(await screen.findByText("MIR-0062")).toBeInTheDocument();
    expect(screen.getByLabelText("اختيار الرابط")).toHaveTextContent("?issue=22");
    expect(picker).toHaveValue("22");
    expect(screen.queryByText("MIR-0051")).not.toBeInTheDocument();
    expect(screen.queryByRole("spinbutton")).not.toBeInTheDocument();
    expect(returnList.mock.calls).toEqual([[7, { material_issue: 11 }], [7, { material_issue: 22 }]]);
  });

  it("يتيح للمشاهد فتح مرتجعات صرفية مستنفدة من قائمتها دون إنشاء أو عكس", async () => {
    permissions.canReverse = false;
    renderAt(issuesPath);
    const exhaustedRow = (await screen.findByText("MI-0022")).closest("tr");
    if (!exhaustedRow) throw new Error("صف الصرفية غير موجود");
    fireEvent.click(within(exhaustedRow).getByRole("link", { name: "المرتجعات" }));
    expect(await screen.findByText("MIR-0062")).toBeInTheDocument();
    expect(screen.queryByRole("spinbutton")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "عكس المرتجع" })).not.toBeInTheDocument();
  });
});
