// ٢٨/١٢ — زر «تسوية الباقات المنتهية»: الباقة المنتهية بمتبقٍّ كانت تبقى
// التزامًا على 2145 للأبد. الزر ينادي مسار التسوية الجماعية بعد تأكيد يشرح
// الأثر، ويعرض النتيجة (صفر = مفيش باقة تستحق).
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../../../permissions", () => ({
  usePermissions: () => ({ hasPerm: (code: string) => code === "medical:post" }),
}));
vi.mock("../shared", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../shared")>();
  return {
    ...actual,
    useMedicalLookups: () => ({
      companyId: 1,
      patients: { data: [] },
      branches: { data: [] },
      treasury: { data: [] },
    }),
  };
});

import { medicalApi } from "../../../api";
import PatientPackagesPage from "../PatientPackages";

describe("تسوية الباقات المنتهية", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(medicalApi.packages, "list").mockResolvedValue([]);
    vi.spyOn(medicalApi.patientPackages, "list").mockResolvedValue([]);
  });

  it("يعرض الزر لصاحب صلاحية الترحيل الطبي", async () => {
    render(<PatientPackagesPage />);
    expect(await screen.findByRole("button", { name: "تسوية الباقات المنتهية" })).toBeInTheDocument();
  });

  it("يؤكد قبل التنفيذ، ينادي المسار الصح، ويعرض عدد ما سُوّي", async () => {
    const settle = vi
      .spyOn(medicalApi.patientPackages, "settleExpired")
      .mockResolvedValue({ settled: 3, ids: [1, 2, 3] });
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<PatientPackagesPage />);

    fireEvent.click(await screen.findByRole("button", { name: "تسوية الباقات المنتهية" }));

    await waitFor(() => expect(settle).toHaveBeenCalledTimes(1));
    // التأكيد بيقول الأثر قبل التنفيذ.
    expect(confirmSpy).toHaveBeenCalled();
    expect(String(confirmSpy.mock.calls[0][0])).toContain("4315");
    expect(await screen.findByText(/سُوّيت 3 باقة منتهية/)).toBeInTheDocument();
  });

  it("لا ينفّذ شيئًا لو المستخدم ألغى التأكيد", async () => {
    const settle = vi.spyOn(medicalApi.patientPackages, "settleExpired");
    vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<PatientPackagesPage />);

    fireEvent.click(await screen.findByRole("button", { name: "تسوية الباقات المنتهية" }));

    await waitFor(() => expect(settle).not.toHaveBeenCalled());
  });

  it("صفر نتيجة خبر مقصود لا صمت", async () => {
    vi.spyOn(medicalApi.patientPackages, "settleExpired").mockResolvedValue({ settled: 0, ids: [] });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<PatientPackagesPage />);

    fireEvent.click(await screen.findByRole("button", { name: "تسوية الباقات المنتهية" }));

    expect(await screen.findByText(/لا توجد باقات منتهية بمتبقٍّ/)).toBeInTheDocument();
  });
});
