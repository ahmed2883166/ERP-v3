/** خلايا الجداول تُقصّ بالنقاط ليبقى ارتفاع الصف ثابتًا — هذا يضع `title`
 *  على أي خلية مقصوصة فعلًا فتظهر قيمتها الكاملة عند المرور بالماوس.
 *  يعمل على مستوى الصفحة كلها فلا تحتاج كل شاشة لإضافة title يدويًا. */
export function installTableTooltips(): void {
  const mark = (cell: HTMLElement) => {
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
