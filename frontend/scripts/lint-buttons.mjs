// فحص تحذيري (مش كاسر): أزرار خام من غير className، ونصوص فراغ مكتوبة بالإيد.
import fs from "node:fs";
import path from "node:path";

const root = path.join(process.cwd(), "src");
const files = [];
(function walk(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(full);
    else if (/\.tsx$/.test(entry.name)) files.push(full);
  }
})(root);

const findings = [];
for (const file of files) {
  const src = fs.readFileSync(file, "utf8");
  const rel = path.relative(process.cwd(), file);
  const tags = src.match(/<button\b[^>]*>/gs) ?? [];
  tags.forEach((tag) => {
    if (!/className=/.test(tag)) {
      const line = src.slice(0, src.indexOf(tag)).split("\n").length;
      findings.push(`${rel}:${line}  <button> بدون className — استخدم <Button>/<IconButton>`);
    }
  });
  const lines = src.split("\n");
  lines.forEach((line, i) => {
    if (/<p className="muted">\s*لا توجد/.test(line)) {
      findings.push(`${rel}:${i + 1}  نص فراغ مكتوب بالإيد — استخدم <EmptyState>`);
    }
  });
}

for (const finding of findings) console.warn("تحذير:", finding);
console.log(`lint:buttons — ${findings.length} تحذير في ${files.length} ملف (تحذيري فقط).`);
