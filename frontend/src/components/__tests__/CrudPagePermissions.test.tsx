import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CrudPage } from "../ui";

const grants = vi.hoisted(() => ({ codes: [] as string[] }));
vi.mock("../../permissions", () => ({ usePermissions: () => ({ hasPerm: (code: string) => grants.codes.includes(code) }) }));
vi.mock("../../api", async (original) => ({
  ...await original<typeof import("../../api")>(),
  apiGet: vi.fn().mockResolvedValue([{ id: 1, name: "بيان تجريبي" }]),
}));

function renderCrud(codes: string[], requireAllBranches = false) {
  grants.codes = codes;
  return render(<CrudPage title="قائمة" endpoint="/restaurant/menu-items/" companyId={1}
    fields={[{ key: "name", label: "الاسم", type: "text" }]}
    createPerm="restaurant:create" editPerm="restaurant:edit" deletePerm="restaurant:delete"
    requireAllBranches={requireAllBranches} />);
}

describe("generic CRUD write grants", () => {
  it("does not imply edit or delete from create", async () => {
    renderCrud(["restaurant:create"]);
    await screen.findByText("بيان تجريبي");
    expect(screen.getByRole("button", { name: "حفظ" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "تعديل" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "حذف" })).not.toBeInTheDocument();
  });

  it("requires the declared company scope without hiding the list", async () => {
    renderCrud(["restaurant:create", "restaurant:edit", "restaurant:delete"], true);
    expect(await screen.findByText("بيان تجريبي")).toBeVisible();
    expect(screen.queryByRole("columnheader", { name: "إجراءات" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "حفظ" })).not.toBeInTheDocument();
  });
});
