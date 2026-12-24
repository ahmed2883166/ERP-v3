// شاشتا M-024: إتلاف/فاقد المواد وتكاليف العمالة والمعدات.
// المستند بلا شاشة لا يُستخدم — الاختبار يثبت أن الشاشتين تُنشئان وترحّلان وتعكسان.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { apiGet, contractingApi, type MaterialLoss, type ProjectResourceCost } from "../../api";
import MaterialLossesPage from "./MaterialLosses";
import ResourceCostsPage from "./ResourceCosts";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({ user: { id: 1, company: 7 }, loading: false }),
}));
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ loading: false, hasPerm: () => true }),
}));

const lossesPath = "/contracting/material-losses";
const lossNewPath = "/contracting/material-losses/new";
const costsPath = "/contracting/resource-costs";
const costNewPath = "/contracting/resource-costs/new";

const lossDraft: MaterialLoss = {
  id: 31,
  branch: 4,
  project: 1,
  project_name: "مشروع أ",
  product: 5,
  product_name: "أسمنت",
  quantity: 10,
  reason: "DAMAGE",
  reason_display: "تلف",
  loss_date: "2026-12-18",
  unit_cost: 50,
  total_cost: 500,
  number: "ML-0031",
  notes: "",
  status: "DRAFT",
};
const lossPosted: MaterialLoss = {
  ...lossDraft,
  id: 32,
  project: 2,
  project_name: "مشروع ب",
  number: "ML-0032",
  reason: "LOSS",
  reason_display: "فاقد",
  status: "POSTED",
};

const costDraft: ProjectResourceCost = {
  id: 41,
  branch: 4,
  project: 1,
  project_name: "مشروع أ",
  kind: "LABOR",
  kind_display: "عمالة",
  description: "نجار مسلح",
  hours: 8,
  rate: 75,
  amount: 600,
  cost_date: "2026-12-18",
  treasury_account: 3,
  number: "PRC-0041",
  notes: "",
  status: "DRAFT",
};

let lossRows: MaterialLoss[];
let costRows: ProjectResourceCost[];
const projectsList = vi.spyOn(contractingApi.projects, "list");
const contractsList = vi.spyOn(contractingApi.contracts, "list");
const subcontractorsList = vi.spyOn(contractingApi.subcontractors, "list");
const subContractsList = vi.spyOn(contractingApi.subContracts, "list");
const lossList = vi.spyOn(contractingApi.materialLosses, "list");
const lossCreate = vi.spyOn(contractingApi.materialLosses, "create");
const lossPost = vi.spyOn(contractingApi.materialLosses, "post");
const lossReverse = vi.spyOn(contractingApi.materialLosses, "reverse");
const costList = vi.spyOn(contractingApi.resourceCosts, "list");
const costCreate = vi.spyOn(contractingApi.resourceCosts, "create");
const costPost = vi.spyOn(contractingApi.resourceCosts, "post");

function CurrentPath() {
  return <output aria-label="المسار الحالي">{useLocation().pathname}</output>;
}

function renderAt(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={lossesPath} element={<MaterialLossesPage />} />
        <Route path={lossNewPath} element={<MaterialLossesPage />} />
        <Route path={costsPath} element={<ResourceCostsPage />} />
        <Route path={costNewPath} element={<ResourceCostsPage />} />
      </Routes>
      <CurrentPath />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  lossRows = [lossDraft, lossPosted];
  costRows = [costDraft];
  projectsList.mockImplementation(async () => [
    { id: 1, name: "مشروع أ" },
    { id: 2, name: "مشروع ب" },
  ] as never);
  contractsList.mockResolvedValue([] as never);
  subcontractorsList.mockResolvedValue([] as never);
  subContractsList.mockResolvedValue([] as never);
  lossList.mockImplementation(async () => lossRows);
  lossCreate.mockResolvedValue(lossDraft);
  lossPost.mockResolvedValue({ ...lossDraft, status: "POSTED" });
  lossReverse.mockResolvedValue({ ...lossPosted, status: "REVERSED" });
  costList.mockImplementation(async () => costRows);
  costCreate.mockResolvedValue(costDraft);
  costPost.mockResolvedValue({ ...costDraft, status: "POSTED" });
  vi.mocked(apiGet).mockImplementation((async (path: string) => {
    if (path.includes("/core/branches/")) return [{ id: 4, name: "فرع طنطا" }] as never;
    if (path.includes("/retail/products/")) return [{ id: 5, name: "أسمنت" }] as never;
    if (path.includes("/treasury/accounts/")) {
      return [{ id: 3, name: "خزينة رئيسية", current_balance: "9000.00" }] as never;
    }
    return [] as never;
  }) as never);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

describe("شاشة إتلاف/فاقد المواد", () => {
  it("تعرض المستندات بأسبابها وأرقامها وحالتها", async () => {
    renderAt(lossesPath);
    expect(await screen.findByText("ML-0031")).toBeTruthy();
    const draftRow = screen.getByText("ML-0031").closest("tr") as HTMLElement;
    expect(within(draftRow).getByText("تلف")).toBeTruthy();
    // المشروع نزل سطر التفاصيل تحت الصف (معيار الجداول: ٦ أعمدة في الصف)،
    // والتفاصيل بقت عند الطلب: زر «التفاصيل» في منيو الصف بيفتحها.
    fireEvent.click(within(draftRow).getByTitle("إجراءات أخرى"));
    fireEvent.click(screen.getByRole("button", { name: "التفاصيل" }));
    const draftDetail = draftRow.nextElementSibling as HTMLElement;
    expect(within(draftDetail).getByText("مشروع أ")).toBeTruthy();
    const postedRow = screen.getByText("ML-0032").closest("tr") as HTMLElement;
    expect(within(postedRow).getByText("مرحّل")).toBeTruthy();
  });

  it("ترحيل المستند من الشاشة ينادي إجراء الترحيل", async () => {
    renderAt(lossesPath);
    const row = (await screen.findByText("ML-0031")).closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "ترحيل" }));
    await waitFor(() => expect(lossPost).toHaveBeenCalledWith(31));
  });

  it("فلتر المشروع يذهب للخادم ويعيد مستندات المشروع وحده", async () => {
    lossList.mockImplementation(async (_company: number, opts?: { project?: number }) =>
      opts?.project ? lossRows.filter((row) => row.project === opts.project) : lossRows,
    );
    renderAt(lossesPath);
    await screen.findByText("ML-0031");
    fireEvent.change(screen.getByLabelText("المشروع"), { target: { value: "2" } });
    await waitFor(() => expect(lossList).toHaveBeenCalledWith(7, { project: 2 }));
    await waitFor(() => expect(screen.queryByText("ML-0031")).toBeNull());
    expect(screen.getByText("ML-0032")).toBeTruthy();
  });

  it("شاشة الإنشاء ترسل الكمية والسبب والتاريخ", async () => {
    renderAt(lossNewPath);
    await screen.findByRole("option", { name: "فرع طنطا" });
    await screen.findByRole("option", { name: "أسمنت" });
    fireEvent.change(screen.getByLabelText("الفرع *"), { target: { value: "4" } });
    fireEvent.change(screen.getByLabelText("المشروع (اختياري)"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("الصنف *"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("الكمية *"), { target: { value: "10" } });
    fireEvent.click(screen.getByRole("button", { name: /تسجيل المستند/ }));
    await waitFor(() =>
      expect(lossCreate).toHaveBeenCalledWith(
        expect.objectContaining({ branch: 4, project: 1, product: 5, quantity: 10, reason: "DAMAGE" }),
      ),
    );
    await waitFor(() => expect(screen.getByLabelText("المسار الحالي").textContent).toBe(lossesPath));
  });
});

describe("شاشة تكاليف العمالة والمعدات", () => {
  it("تعرض الساعات وسعر الساعة والإجمالي", async () => {
    renderAt(costsPath);
    const row = (await screen.findByText("PRC-0041")).closest("tr") as HTMLElement;
    expect(within(row).getByText("عمالة")).toBeTruthy();
    // الإجمالي يبقى في الصف، والساعات وسعر الساعة ينزلوا سطر التفاصيل.
    expect(within(row).getByText("600.00")).toBeTruthy();
    fireEvent.click(within(row).getByTitle("إجراءات أخرى"));
    fireEvent.click(screen.getByRole("button", { name: "التفاصيل" }));
    const detail = row.nextElementSibling as HTMLElement;
    expect(within(detail).getByText("8.000")).toBeTruthy();
    expect(within(detail).getByText("75.00")).toBeTruthy();
  });

  it("ترحيل التكلفة من الشاشة ينادي إجراء الترحيل", async () => {
    renderAt(costsPath);
    const row = (await screen.findByText("PRC-0041")).closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "ترحيل" }));
    await waitFor(() => expect(costPost).toHaveBeenCalledWith(41));
  });

  it("الإجمالي يُحسب قبل الحفظ من الساعات × السعر", async () => {
    renderAt(costNewPath);
    fireEvent.change(await screen.findByLabelText("الساعات *"), { target: { value: "3" } });
    fireEvent.change(screen.getByLabelText("سعر الساعة *"), { target: { value: "100" } });
    expect((screen.getByLabelText("الإجمالي") as HTMLInputElement).value).toBe("300.00");
  });

  it("شاشة الإنشاء ترسل الساعات والسعر والفرع والخزينة", async () => {
    renderAt(costNewPath);
    fireEvent.change(await screen.findByLabelText("الفرع *"), { target: { value: "4" } });
    fireEvent.change(screen.getByLabelText("المشروع *"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("البيان *"), { target: { value: "نجار مسلح" } });
    fireEvent.change(screen.getByLabelText("الساعات *"), { target: { value: "8" } });
    fireEvent.change(screen.getByLabelText("سعر الساعة *"), { target: { value: "75" } });
    fireEvent.change(screen.getByLabelText("حساب الخزينة *"), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: /تسجيل التكلفة/ }));
    await waitFor(() =>
      expect(costCreate).toHaveBeenCalledWith(
        expect.objectContaining({
          branch: 4,
          project: 1,
          kind: "LABOR",
          description: "نجار مسلح",
          hours: 8,
          rate: 75,
          treasury_account: 3,
        }),
      ),
    );
    await waitFor(() => expect(screen.getByLabelText("المسار الحالي").textContent).toBe(costsPath));
  });
});
