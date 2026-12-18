import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiDownload: vi.fn(),
    apiUploadForm: vi.fn(),
  };
});
vi.mock("../../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: { id: 7, name: "شركة النور" } },
    token: "test",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));

import { apiDownload, apiGet, apiPost } from "../../../api";
import CompanyBackups from "../CompanyBackups";

const row = {
  id: 5,
  filename: "erp-v3-company-c7-20261217_091500.zip",
  size_bytes: 4217344,
  size_display: "4.0 م.ب",
  rows_count: 18432,
  files_count: 57,
  status: "OK" as const,
  status_display: "ناجحة",
  error: "",
  created_by_name: "admin",
  created_at: "2026-12-17T09:15:00+02:00",
  restored_at: null,
  download_url: "/api/backup/company-backups/5/download/",
};

const listPayload = { results: [row] };

beforeEach(() => {
  vi.mocked(apiGet).mockReset();
  vi.mocked(apiPost).mockReset();
  vi.mocked(apiDownload).mockReset();
  vi.mocked(apiGet).mockResolvedValue(listPayload);
});

describe("CompanyBackups", () => {
  it("يعرض قائمة النسخ السابقة بتاريخها وحجمها", async () => {
    render(<CompanyBackups />);
    expect(await screen.findByText(row.filename)).toBeInTheDocument();
    expect(screen.getByText("4.0 م.ب")).toBeInTheDocument();
    expect(screen.getByText(/18[.,٬]?432|١٨[٬,]?٤٣٢/)).toBeInTheDocument();
    expect(screen.getByText("ناجحة")).toBeInTheDocument();
  });

  it("زر «نسخة احتياطية الآن» ينادي الـAPI ثم ينزّل الملف", async () => {
    vi.mocked(apiPost).mockResolvedValue(row);
    render(<CompanyBackups />);
    fireEvent.click(await screen.findByRole("button", { name: "نسخة احتياطية الآن" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith("/backup/company-backups/", {}));
    await waitFor(() =>
      expect(apiDownload).toHaveBeenCalledWith("/backup/company-backups/5/download/", row.filename),
    );
    expect(await screen.findByText(/تم إنشاء النسخة/)).toBeInTheDocument();
  });

  it("زر الاسترجاع لا يبعت الطلب قبل كتابة اسم الشركة حرفيًا", async () => {
    render(<CompanyBackups />);
    fireEvent.click(await screen.findByRole("button", { name: "استرجاع" }));
    const confirmButton = await screen.findByRole("button", { name: "استرجاع إلى شركة جديدة" });
    expect(confirmButton).toBeDisabled();

    const input = screen.getByPlaceholderText("شركة النور");
    fireEvent.change(input, { target: { value: "شركة" } });
    expect(confirmButton).toBeDisabled();
    expect(apiPost).not.toHaveBeenCalled();

    fireEvent.change(input, { target: { value: "شركة النور" } });
    expect(confirmButton).toBeEnabled();
    vi.mocked(apiPost).mockResolvedValue({
      company_id: 9,
      company: "شركة النور (مستعادة)",
      tables: 257,
      rows: 18432,
      files: 57,
    });
    fireEvent.click(confirmButton);
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/backup/company-backups/5/restore/", { target: "new" }),
    );
    expect(await screen.findByText(/تم الاسترجاع إلى شركة جديدة/)).toBeInTheDocument();
  });

  it("لا يعرض أي خيار استبدال لشركة قائمة", async () => {
    render(<CompanyBackups />);
    await screen.findByText(row.filename);
    expect(screen.queryByText(/استبدال/)).toBeNull();
  });
});
