import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SalesOrderConversion } from "../SalesOrderConversion";
import type { SalesOrder } from "../../api";

const order: SalesOrder = {
  id: 1,
  number: "SO-1",
  order_date: "2026-12-18",
  lines: [
    { id: 11, product: 21, product_name: "صنف أ", quantity: 2, invoiced_quantity: "0.750", unit_price: 20, tax_rate: 0 },
    { id: 12, product: 22, product_name: "صنف ب", quantity: 3, invoiced_quantity: "1.000", unit_price: 25, tax_rate: 0 },
    { id: 13, product: 23, product_name: "غير متبقٍ", quantity: 4, invoiced_quantity: "4.000", unit_price: 25, tax_rate: 0 },
  ],
};

describe("SalesOrderConversion", () => {
  const save = () => fireEvent.click(screen.getByRole("button", { name: "إنشاء مسودة الفاتورة" }));

  it("sends only the exact quantities the cashier selected", async () => {
    const submit = vi.fn().mockResolvedValue(undefined);
    render(<SalesOrderConversion order={order} onClose={() => {}} onConvert={submit} onReload={async () => {}} />);
    expect(screen.queryByRole("spinbutton", { name: /غير متبق/ })).toBeNull();
    fireEvent.change(screen.getByRole("spinbutton", { name: /صنف أ/ }), { target: { value: "0.375" } });
    save();
    await waitFor(() => expect(submit).toHaveBeenCalledWith([{ line: 11, quantity: "0.375" }]));
  });

  it("refuses an empty or over-limit request instead of billing the rest", () => {
    const submit = vi.fn().mockResolvedValue(undefined);
    render(<SalesOrderConversion order={order} onClose={() => {}} onConvert={submit} onReload={async () => {}} />);
    save();
    expect(screen.getByText(/أدخل كمية لبند واحد/)).toBeTruthy();
    fireEvent.change(screen.getByRole("spinbutton", { name: /صنف أ/ }), { target: { value: "1.251" } });
    save();
    expect(screen.getByText(/أدخل كمية موجبة/)).toBeTruthy();
    expect(submit).not.toHaveBeenCalled();
  });

  it("fills remaining amounts without submitting until the user confirms", async () => {
    const submit = vi.fn().mockResolvedValue(undefined);
    render(<SalesOrderConversion order={order} onClose={() => {}} onConvert={submit} onReload={async () => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "اختيار كل الكميات المتبقية" }));
    expect(submit).not.toHaveBeenCalled();
    save();
    await waitFor(() => expect(submit).toHaveBeenCalledWith([{ line: 11, quantity: "1.250" }, { line: 12, quantity: "2.000" }]));
  });

  it("refreshes the displayed stock after a rejection without changing the input or resending", async () => {
    const submit = vi.fn().mockRejectedValue(new Error("كمية الفوترة تتجاوز المتبقي 0.250."));
    const view = render(<SalesOrderConversion order={order} onClose={() => {}} onConvert={submit} onReload={refresh} />);
    async function refresh() {
      const fresh = { ...order, lines: order.lines.map((line) => line.id === 11 ? { ...line, invoiced_quantity: "1.750" } : line) };
      view.rerender(<SalesOrderConversion order={fresh} onClose={() => {}} onConvert={submit} onReload={refresh} />);
    }
    fireEvent.change(screen.getByRole("spinbutton", { name: /صنف أ/ }), { target: { value: "0.375" } });
    save();
    const field = await screen.findByRole<HTMLInputElement>("spinbutton", { name: /صنف أ.*0.25/ });
    expect(field.value).toBe("0.375");
    expect(screen.getByText(/كمية الفوترة تتجاوز المتبقي/)).toBeTruthy();
    expect(submit).toHaveBeenCalledTimes(1);
  });

});
