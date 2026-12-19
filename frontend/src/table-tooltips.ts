/** خلايا الجداول تُقصّ بالنقاط ليبقى ارتفاع الصف ثابتًا — هذا يضع `title`
 *  على أي خلية مقصوصة فعلًا فتظهر قيمتها الكاملة عند المرور بالماوس.
 *  يعمل على مستوى الصفحة كلها فلا تحتاج كل شاشة لإضافة title يدويًا. */
export function installTableTooltips(): void {
  /** سطران بحد أقصى: نص أطول من سطرين يتلف في span بكلاس cell-clamp
   *  (القص بثلاث نقط + title كامل). الحاوية تُضاف مرة واحدة فقط. */
  const clamp = (cell: HTMLElement) => {
    if (cell.querySelector(":scope > .cell-clamp")) return;
    if (cell.children.length > 0) return;              // خلايا مركّبة: مش نص خالص
    if (cell.closest("tfoot, thead")) return;
    const style = window.getComputedStyle(cell);
    const line = parseFloat(style.lineHeight || "0");
    if (!line || cell.scrollHeight <= line * 2 + 4) return;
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
      if (text && cell.title !== text) cell.title = text;
      return;
    }
    if (cell.title) cell.removeAttribute("title");
  };

  const scan = () => {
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
