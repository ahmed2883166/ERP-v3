/** خلايا الجداول تُقصّ بالنقاط ليبقى ارتفاع الصف ثابتًا — هذا يضع `title`
 *  على أي خلية مقصوصة فعلًا فتظهر قيمتها الكاملة عند المرور بالماوس.
 *  يعمل على مستوى الصفحة كلها فلا تحتاج كل شاشة لإضافة title يدويًا. */
export function installTableTooltips(): void {
  /** سطران بحد أقصى: نص أطول من سطرين يتلف في span بكلاس cell-clamp
   *  (القص بثلاث نقط + title كامل). الحاوية تُضاف مرة واحدة فقط. */
  const clamp = (cell: HTMLElement) => {
    if (cell.querySelector(":scope > .cell-clamp")) return;
    if (cell.children.length > 0) return;              // خلايا مركّبة: مش نص خالص
    if (cell.classList.contains("text-cell")) return;  // عمود نصّي معلَّم صراحةً: يلتف كاملًا بلا قص
    if (cell.closest("tfoot, thead")) return;
    const style = window.getComputedStyle(cell);
    const line = parseFloat(style.lineHeight || "0");
    if (!line) return;
    /* قياس النص نفسه لا صندوق الخلية: الخلية بتمتد لطول أطول خلية في الصف،
       فكانت الخلايا القصيرة (رقم/تاريخ) بتتقصّ من غير ما يكون فيها قص. */
    const range = document.createRange();
    range.selectNodeContents(cell);
    const textHeight = range.getBoundingClientRect().height;
    if (textHeight <= line * 2 + 4) return;
    const span = document.createElement("span");
    span.className = "cell-clamp";
    while (cell.firstChild) span.appendChild(cell.firstChild);
    cell.appendChild(span);
  };

  const mark = (cell: HTMLElement) => {
    clamp(cell);
    const truncated = cell.scrollWidth > cell.clientWidth + 1;
    if (truncated) {
      const text = (cell.textContent ?? "").trim();
      if (text && cell.title !== text) {
        cell.title = text;
        cell.dataset.autoTitle = "1";
      }
      return;
    }
    // نشيل الـ title اللي إحنا حاطينه، ومش title كتبته الشاشة بنفسها
    // (زي الرقم الكامل لميزان المراجعة تحت الرقم المختصر).
    if (cell.title && cell.dataset.autoTitle) {
      cell.removeAttribute("title");
      delete cell.dataset.autoTitle;
    }
  };

  const labelMobileCells = () => {
    document.querySelectorAll<HTMLTableElement>(".table--mobile-cards").forEach((table) => {
      const header = table.tHead?.rows.item((table.tHead.rows.length || 1) - 1);
      if (!header) return;
      const labels = Array.from(header.cells, (cell) =>
        (cell.textContent ?? "").replace(/\s+/g, " ").trim(),
      );
      Array.from(table.tBodies).flatMap((body) => Array.from(body.rows)).forEach((row) => {
        const cells = Array.from(row.cells);
        if (cells.length !== labels.length || cells.some((cell) => cell.colSpan > 1)) return;
        cells.forEach((cell, index) => {
          const label = labels[index] ?? "";
          if (cell.dataset.mobileLabel !== label) cell.dataset.mobileLabel = label;
        });
      });
    });
  };

  const scan = () => {
    labelMobileCells();
    document.querySelectorAll<HTMLElement>(".table td, .table th").forEach(mark);
  };

  scan();
  let pending = 0;
  const observer = new MutationObserver(() => {
    if (pending) return;
    pending = window.setTimeout(() => {
      pending = 0;
      scan();
    }, 250);
  });
  observer.observe(document.body, { childList: true, subtree: true, characterData: true });
  window.addEventListener("resize", scan);
}
