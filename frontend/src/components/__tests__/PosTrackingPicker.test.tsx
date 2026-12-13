import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import { PosTrackingPicker } from "../PosTrackingPicker";
import type { ProductBatch, ProductSerial } from "../../api";

const batch = (over: Partial<ProductBatch>): ProductBatch => ({
  id: 1,
  product: 7,
  batch_number: "B-1",
  expiry_date: "2027-01-31",
  quantity: 5,
  is_expired: false,
  ...over,
});

const serial = (over: Partial<ProductSerial>): ProductSerial => ({
  id: 1,
  product: 7,
  serial_number: "SN-1",
  status: "AVAILABLE",
  ...over,
});

describe("PosTrackingPicker — تشغيلة", () => {
  it("يعرض التشغيلات بالأقدم صلاحية ويعطّل الإضافة قبل الاختيار", () => {
    const onConfirm = vi.fn();
    render(
      <PosTrackingPicker
        productName="صنف متتبع"
        mode="BATCH"
        batches={[batch({ id: 1, batch_number: "B-1" }), batch({ id: 2, batch_number: "B-2", quantity: 3 })]}
        serials={[]}
        onConfirm={onConfirm}
        onCancel={() => {}}
      />,
    );
    expect(screen.getByText("B-1")).toBeTruthy();
    expect(screen.getByText("B-2")).toBeTruthy();
    const confirm = screen.getByRole("button", { name: "إضافة بالتشغيلة" }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);

    fireEvent.click(screen.getByLabelText("تشغيلة B-2"));
    expect(confirm.disabled).toBe(false);
    fireEvent.click(confirm);
    expect(onConfirm).toHaveBeenCalledWith({ batch: 2, quantity: 1 });
  });

  it("يعطّل التشغيلة المنتهية ويعرض رسالة عربية عند عدم وجود تشغيلات", () => {
    const { rerender } = render(
      <PosTrackingPicker
        productName="صنف متتبع"
        mode="BATCH"
        batches={[batch({ id: 9, batch_number: "B-9", is_expired: true })]}
        serials={[]}
        onConfirm={() => {}}
        onCancel={() => {}}
      />,
    );
    expect((screen.getByLabelText("تشغيلة B-9") as HTMLInputElement).disabled).toBe(true);

    rerender(
      <PosTrackingPicker
        productName="صنف متتبع"
        mode="BATCH"
        batches={[]}
        serials={[]}
        onConfirm={() => {}}
        onCancel={() => {}}
      />,
    );
    expect(screen.getByText("لا توجد تشغيلات متاحة لهذا الصنف في هذا الفرع.")).toBeTruthy();
  });
});

describe("PosTrackingPicker — سيريالات", () => {
  it("العدد المحدد هو كمية البند ويعيد أرقام السيريالات", () => {
    const onConfirm = vi.fn();
    render(
      <PosTrackingPicker
        productName="صنف سيريال"
        mode="SERIAL"
        batches={[]}
        serials={[serial({ id: 1, serial_number: "SN-1" }), serial({ id: 2, serial_number: "SN-2" })]}
        onConfirm={onConfirm}
        onCancel={() => {}}
      />,
    );
    fireEvent.click(screen.getByLabelText("سيريال SN-1"));
    fireEvent.click(screen.getByLabelText("سيريال SN-2"));
    expect(screen.getByText("المحدد: 2")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "إضافة بالسيريالات" }));
    expect(onConfirm).toHaveBeenCalledWith({ serialNumbers: ["SN-1", "SN-2"], quantity: 2 });
  });

  it("رسالة عربية عند عدم وجود سيريالات متاحة", () => {
    render(
      <PosTrackingPicker
        productName="صنف سيريال"
        mode="SERIAL"
        batches={[]}
        serials={[]}
        onConfirm={() => {}}
        onCancel={() => {}}
      />,
    );
    expect(screen.getByText("لا توجد سيريالات متاحة لهذا الصنف في هذا الفرع.")).toBeTruthy();
  });
});
