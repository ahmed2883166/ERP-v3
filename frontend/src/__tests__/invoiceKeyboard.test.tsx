/** اختصارات شاشة الفاتورة: التركيز، Enter، الحذف، الكمية، ومسح الباركود. */
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render } from "@testing-library/react";
import { useInvoiceKeyboard } from "../invoiceKeyboard";

function Harness(props: {
  lineCount: number;
  onAddLine?: () => void;
  onSave?: () => void;
  onClearLine?: (i: number) => void;
  onDeleteLine?: (i: number) => void;
  onQuantityStep?: (i: number, delta: number) => void;
  onBarcode?: (code: string) => void;
  onHelp?: () => void;
}) {
  useInvoiceKeyboard({
    lineCount: props.lineCount,
    onAddLine: props.onAddLine ?? (() => {}),
    onSave: props.onSave ?? (() => {}),
    onClearLine: props.onClearLine ?? (() => {}),
    onDeleteLine: props.onDeleteLine ?? (() => {}),
    onQuantityStep: props.onQuantityStep ?? (() => {}),
    onBarcode: props.onBarcode ?? (() => {}),
    onHelp: props.onHelp ?? (() => {}),
  });
  return (
    <form>
      {Array.from({ length: props.lineCount }, (_, i) => (
        <div key={i} data-line={i}>
          <input data-kbd="barcode" data-line={i} aria-label={`باركود ${i}`} />
          <select data-kbd="product" data-line={i} aria-label={`صنف ${i}`}>
            <option value="">—</option>
          </select>
          <input data-kbd="qty" data-line={i} type="number" aria-label={`كمية ${i}`} />
          <input data-kbd="price" data-line={i} type="number" aria-label={`سعر ${i}`} />
        </div>
      ))}
    </form>
  );
}

describe("useInvoiceKeyboard", () => {
  it("F2 ينقل التركيز لخانة الباركود في آخر سطر", () => {
    const { getByLabelText } = render(<Harness lineCount={2} />);
    fireEvent.keyDown(window, { key: "F2" });
    expect(document.activeElement).toBe(getByLabelText("باركود 1"));
  });

  it("Enter ينتقل للحقل التالي، وفي آخر حقل يضيف سطرًا", () => {
    const onAddLine = vi.fn();
    const { getByLabelText } = render(<Harness lineCount={1} onAddLine={onAddLine} />);
    const qty = getByLabelText("كمية 0");
    qty.focus();
    fireEvent.keyDown(qty, { key: "Enter" });
    expect(document.activeElement).toBe(getByLabelText("سعر 0"));

    const price = getByLabelText("سعر 0");
    fireEvent.keyDown(price, { key: "Enter" });
    expect(onAddLine).toHaveBeenCalledTimes(1);
  });

  it("Delete يحذف السطر حين لا يكون التركيز داخل حقل كتابة", () => {
    const onDeleteLine = vi.fn();
    const { getByLabelText } = render(<Harness lineCount={2} onDeleteLine={onDeleteLine} />);
    getByLabelText("صنف 0").focus();
    fireEvent.keyDown(getByLabelText("صنف 0"), { key: "Delete" });
    expect(onDeleteLine).toHaveBeenCalledWith(0);

    // داخل خانة الكتابة Delete يبقى حذف حرف، لا حذف سطر.
    const qty = getByLabelText("كمية 1");
    qty.focus();
    fireEvent.keyDown(qty, { key: "Delete" });
    expect(onDeleteLine).toHaveBeenCalledTimes(1);
  });

  it("+/- يعدّلان الكمية، وEsc يفرّغ السطر، وF9 يحفظ", () => {
    const onQuantityStep = vi.fn();
    const onClearLine = vi.fn();
    const onSave = vi.fn();
    const { getByLabelText } = render(
      <Harness
        lineCount={1}
        onQuantityStep={onQuantityStep}
        onClearLine={onClearLine}
        onSave={onSave}
      />,
    );
    const qty = getByLabelText("كمية 0");
    qty.focus();
    fireEvent.keyDown(qty, { key: "+" });
    fireEvent.keyDown(qty, { key: "-" });
    expect(onQuantityStep.mock.calls).toEqual([
      [0, 1],
      [0, -1],
    ]);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClearLine).toHaveBeenCalledWith(0);
    fireEvent.keyDown(window, { key: "F9" });
    expect(onSave).toHaveBeenCalledTimes(1);
  });

  it("قارئ الباركود: حروف سريعة ثم Enter تُسلَّم ككود واحد", () => {
    const onBarcode = vi.fn();
    render(<Harness lineCount={1} onBarcode={onBarcode} />);
    for (const key of ["6", "2", "2", "1", "0"]) {
      fireEvent.keyDown(document.body, { key });
    }
    fireEvent.keyDown(document.body, { key: "Enter" });
    expect(onBarcode).toHaveBeenCalledWith("62210");
  });

  it("F1 يفتح قائمة الاختصارات", () => {
    const onHelp = vi.fn();
    render(<Harness lineCount={1} onHelp={onHelp} />);
    fireEvent.keyDown(window, { key: "F1" });
    expect(onHelp).toHaveBeenCalledTimes(1);
  });
});
