import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const { applyAuthMock, apiPostMock, apiGetMock } = vi.hoisted(() => ({
  applyAuthMock: vi.fn(),
  apiPostMock: vi.fn(),
  apiGetMock: vi.fn(),
}));

vi.mock("../../auth", () => ({
  useAuth: () => ({ applyAuth: applyAuthMock, user: null }),
}));

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiPost: apiPostMock, apiGet: apiGetMock };
});

import SetupPage from "../Setup";

function renderSetup() {
  return render(
    <MemoryRouter>
      <SetupPage />
    </MemoryRouter>,
  );
}

async function fillStepsAndSubmit(license: string) {
  fireEvent.change(screen.getByLabelText("اسم الشركة *"), { target: { value: "شركة الترخيص" } });
  fireEvent.click(screen.getByRole("button", { name: "التالي" }));

  fireEvent.change(screen.getByLabelText("اسم المستخدم *"), { target: { value: "admin" } });
  fireEvent.change(screen.getByLabelText("كلمة المرور *"), { target: { value: "Pass-1234-x" } });
  fireEvent.click(screen.getByRole("button", { name: "التالي" }));

  await waitFor(() => expect(screen.getByLabelText("مفتاح الترخيص")).toBeInTheDocument());
  if (license) {
    fireEvent.change(screen.getByLabelText("مفتاح الترخيص"), { target: { value: license } });
  }
  fireEvent.click(screen.getByRole("button", { name: "إنشاء الشركة وبدء العمل" }));
}

describe("إعداد شركة — مفتاح الترخيص", () => {
  beforeEach(() => {
    applyAuthMock.mockReset();
    apiGetMock.mockReset().mockResolvedValue([{ code: "retail", name_ar: "تجزئة", name_en: "Retail" }]);
    apiPostMock.mockReset().mockResolvedValue({
      company: { id: 1, name: "شركة الترخيص" },
      user: { id: 1, username: "admin" },
      token: "t",
      auth_mode: "token",
    });
  });

  it("يظهر حقل مفتاح الترخيص في خطوة الأنشطة", async () => {
    renderSetup();
    await fillStepsAndSubmit("");
    expect(screen.getByLabelText("مفتاح الترخيص")).toBeInTheDocument();
  });

  it("يُرسل المفتاح الملصوق مع طلب الإنشاء", async () => {
    renderSetup();
    const key = '{"payload":"{}","signature":"abc"}';
    await fillStepsAndSubmit(key);
    await waitFor(() => expect(apiPostMock).toHaveBeenCalled());
    const [path, body] = apiPostMock.mock.calls[0] as [string, Record<string, unknown>];
    expect(path).toBe("/setup/");
    expect(body.license).toBe(key);
  });

  it("لا يُرسل حقل license إطلاقًا حين لا يلصق المستخدم شيئًا (نسخة المالك)", async () => {
    // غياب الحقل هو ما يعني «بلا ترخيص»: إرسال "" كان يُقرأ كترخيص فارغ
    // فيُرفض، فيمنع نسخة المالك من الإعداد بلا مفتاح.
    renderSetup();
    await fillStepsAndSubmit("");
    await waitFor(() => expect(apiPostMock).toHaveBeenCalled());
    const [, body] = apiPostMock.mock.calls[0] as [string, Record<string, unknown>];
    expect("license" in body).toBe(false);
  });
});
