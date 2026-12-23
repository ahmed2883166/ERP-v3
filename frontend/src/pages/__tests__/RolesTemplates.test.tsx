// بند ٧ (قوالب الأدوار الجاهزة): القائمة تعرض كل دور بوصفه وصلاحياته،
// وتفرّق بين قالب النظام الجاهز والدور المخصص الذي بناه المالك.
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import RolesPage from "../Roles";

vi.mock("../../permissions", () => ({
  usePermissions: () => ({ loading: false, hasPerm: () => true }),
}));
vi.mock("../../auth", () => ({ useAuth: () => ({ user: { company: 7 } }) }));

const ROLES = [
  {
    id: 1,
    code: "cashier",
    name_ar: "كاشير",
    description: "نقطة البيع: بيع وترحيل فواتير وإقفال الوردية وإضافة عميل.",
    is_default: true,
    permissions: ["retail:view", "retail:create", "retail:post"],
  },
  {
    id: 2,
    code: "east_till",
    name_ar: "كاشير الفرع الشرقي",
    description: "",
    is_default: false,
    permissions: ["retail:view"],
  },
];

const PERMISSIONS = [
  { id: 10, code: "retail:view", name_ar: "التجزئة — عرض", module_code: "retail", module_name: "التجزئة", action: "view" },
  { id: 11, code: "retail:create", name_ar: "التجزئة — إنشاء", module_code: "retail", module_name: "التجزئة", action: "create" },
  { id: 12, code: "retail:post", name_ar: "التجزئة — ترحيل", module_code: "retail", module_name: "التجزئة", action: "post" },
];

vi.mock("../../api", async (original) => {
  const api = await original<typeof import("../../api")>();
  return {
    ...api,
    apiGet: vi.fn((url: string) =>
      Promise.resolve(url.includes("/permissions/permissions/") ? PERMISSIONS : ROLES),
    ),
  };
});

describe("role templates screen", () => {
  it("shows each role with its description and marks the ready-made templates", async () => {
    render(
      <MemoryRouter initialEntries={["/permissions/roles"]}>
        <RolesPage />
      </MemoryRouter>,
    );

    expect(await screen.findByText("كاشير")).toBeTruthy();
    expect(
      screen.getByText("نقطة البيع: بيع وترحيل فواتير وإقفال الوردية وإضافة عميل."),
    ).toBeTruthy();
    expect(screen.getByText("قالب جاهز")).toBeTruthy();
    expect(screen.getByText("مخصص")).toBeTruthy();
    expect(screen.getByText("كاشير الفرع الشرقي")).toBeTruthy();
  });

  it("opens the permission summary of a template by module in Arabic", async () => {
    render(
      <MemoryRouter initialEntries={["/permissions/roles"]}>
        <RolesPage />
      </MemoryRouter>,
    );

    const summary = await screen.findByText(/3 صلاحية في 1 موديول/);
    fireEvent.click(summary);
    // الأسماء العربية للصلاحيات مجمّعة بالموديول، لا أكواد إنجليزية خام.
    expect(
      screen.getByText("التجزئة — عرض، التجزئة — إنشاء، التجزئة — ترحيل"),
    ).toBeTruthy();
  });
});
