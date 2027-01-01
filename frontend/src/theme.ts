export type ThemeName = "light" | "dark" | "emerald" | "emerald-dark" | "ocean" | "oracle";

export const THEMES: { value: ThemeName; label: string; swatch: string }[] = [
  { value: "light", label: "فاتح", swatch: "#4f46e5" },
  { value: "dark", label: "داكن", swatch: "#1e293b" },
  { value: "emerald", label: "زمردي", swatch: "#0f9d63" },
  { value: "emerald-dark", label: "زمردي داكن", swatch: "#0d1512" },
  { value: "ocean", label: "محيطي", swatch: "#0284c7" },
  { value: "oracle", label: "أوراكل (تركواز)", swatch: "#40c0c0" },
];

const STORAGE_KEY = "erp_theme";

export function isThemeName(value: unknown): value is ThemeName {
  return (
    value === "light" ||
    value === "dark" ||
    value === "emerald" ||
    value === "emerald-dark" ||
    value === "ocean" ||
    value === "oracle"
  );
}

/** تطبيق الثيم فورًا عبر متغيرات CSS وحفظه محليًا لمنع الوميض عند التحميل. */
export function applyTheme(theme: ThemeName): void {
  document.documentElement.dataset.theme = theme;
  document.documentElement.dataset.bsTheme =
    theme === "dark" || theme === "emerald-dark" ? "dark" : "light";
  try {
    localStorage.setItem(STORAGE_KEY, theme);
  } catch {
    // التخزين المحلي قد يكون معطّلًا؛ الثيم المحفوظ على الخادم هو المرجع.
  }
}

export function cachedTheme(): ThemeName {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return isThemeName(raw) ? raw : "light";
  } catch {
    return "light";
  }
}
