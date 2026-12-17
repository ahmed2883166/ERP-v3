import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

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
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../../permissions", () => ({
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: () => true,
  }),
}));

import { apiGet } from "../../api";
import { TripProfitabilityPage } from "../logistics/trips";

const report = {
  date_from: "",
  date_to: "",
  basis: "two-bases",
  basis_note:
    "جدول «ربحية كل رحلة» يجمع كل مصروفات الرحلة حتى ما سُجّل خارج الفترة (تكلفة الرحلة كاملة)، والإجماليات مصروفات الفترة وحدها.",
  totals: {
    trips: 2,
    vehicles: 1,
    revenue: "15000.00",
    expenses_total: "4000.00",
    profit: "11000.00",
    margin_percent: "73.33",
    distance_km: "800.0",
    cost_per_km: "5.00",
  },
  by_trip: [
    {
      id: 1,
      trip_date: "2026-12-01",
      vehicle_plate: "أ ب ج 123",
      route: "القاهرة → الإسكندرية",
      revenue: "10000.00",
      expenses_total: "2000.00",
      expenses_by_kind: { FUEL: "1500.00", MAINTENANCE: "500.00", TIRES: "0.00", TOLLS: "0.00", DRIVER: "0.00", OTHER: "0.00" },
      profit: "8000.00",
      margin_percent: "80.00",
      distance_km: "500.0",
      cost_per_km: "4.00",
    },
    {
      id: 2,
      trip_date: "2026-12-03",
      vehicle_plate: "أ ب ج 123",
      route: "طنطا → القاهرة",
      revenue: "5000.00",
      expenses_total: "2000.00",
      expenses_by_kind: { FUEL: "2000.00", MAINTENANCE: "0.00", TIRES: "0.00", TOLLS: "0.00", DRIVER: "0.00", OTHER: "0.00" },
      profit: "-1000.00",
      margin_percent: "-20.00",
      distance_km: "300.0",
      cost_per_km: "6.67",
    },
  ],
  by_vehicle: [
    {
      vehicle_id: 7,
      plate_number: "أ ب ج 123",
      model: "مرسيدس",
      trips: 2,
      revenue: "15000.00",
      expenses_total: "4000.00",
      profit: "11000.00",
      margin_percent: "73.33",
      distance_km: "800.0",
      cost_per_km: "5.00",
      revenue_per_km: "18.75",
      fuel_cost_per_km: "4.38",
      expenses_by_kind: { FUEL: "3500.00", MAINTENANCE: "500.00", TIRES: "0.00", TOLLS: "0.00", DRIVER: "0.00", OTHER: "0.00" },
    },
  ],
};

describe("TripProfitabilityPage — ربحية الرحلات وتكلفة الكيلومتر", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiGet).mockResolvedValue(report);
  });

  it("يعرض الإجمالي وربح/خسارة كل رحلة وتكلفة الكيلومتر", async () => {
    render(<TripProfitabilityPage />);
    expect(await screen.findByText("ربحية الرحلات وتكلفة الكيلومتر")).toBeInTheDocument();
    await waitFor(() => expect(apiGet).toHaveBeenCalled());
    expect(apiGet).toHaveBeenCalledWith(
      expect.stringContaining("/logistics/reports/trip-profitability/"),
    );
    // الربح الإجمالي وهامشه
    expect(await screen.findByText("73.33%")).toBeInTheDocument();
    // رحلة خاسرة
    expect(await screen.findByText("(1,000.00)")).toBeInTheDocument();
    // تكلفة الكيلومتر لكل عربية
    expect(screen.getByText("تكلفة الكيلومتر لكل عربية")).toBeInTheDocument();
    expect(screen.getAllByText("5.00").length).toBeGreaterThan(0);
    expect(screen.getByText("4.38")).toBeInTheDocument();
    // تفاصيل المصروفات تحت إجمالي المصروفات في جدول الرحلات
    expect(screen.getByText(/وقود 1,500.00/)).toBeInTheDocument();
    // سطر توضيح الأساسين ظاهر تحت إجمالي الفترة (قرار بند ٤٣)
    expect(screen.getByText(/تكلفة الرحلة كاملة/)).toBeInTheDocument();
  });

  it("يعيد التحميل بفلتر الفترة عند تغيير التاريخ", async () => {
    render(<TripProfitabilityPage />);
    await waitFor(() => expect(apiGet).toHaveBeenCalledTimes(1));
    const from = screen.getAllByLabelText("من")[0];
    fireEvent.change(from, { target: { value: "2026-12-01" } });
    await waitFor(() =>
      expect(apiGet).toHaveBeenCalledWith(expect.stringContaining("date_from=2026-12-01")),
    );
  });
});
