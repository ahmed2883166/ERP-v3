"""يكتب summary-<sha>.md من نتائج تشغيل المصفوفة."""

from __future__ import annotations

import pathlib


def write(payload: dict, path: pathlib.Path) -> pathlib.Path:
    lines = [
        f"# مصفوفة السيناريوهات — {payload['sha']}",
        "",
        f"- وقت التشغيل: {payload['generated_at']}",
        f"- سيناريوهات: {payload['scenarios']} · ناجح: {payload['passed']} · فاشل: {payload['failed']}",
        f"- تحققات: {payload['checks']} · فاشلة: {payload['checks_failed']}",
        f"- فشل غير متوقع: {payload.get('unexpected_failed', 0)} · فشل معروف متوقع: {len(payload.get('expected_failures', {}))}",
        "",
        "| المعرّف | السيناريو | النتيجة | تحققات | فاشل |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in payload["results"]:
        if row["ok"]:
            verdict = "ناجح"
        elif row.get("expected_failure"):
            verdict = "فاشل (معروف متوقع)"
        else:
            verdict = "فاشل (غير متوقع)"
        lines.append(f"| {row['id']} | {row['title']} | {verdict} | {row['checks']} | {row['failed']} |")

    failures = [row for row in payload["results"] if not row["ok"] and not row.get("expected_failure")]
    expected = [row for row in payload["results"] if not row["ok"] and row.get("expected_failure")]
    if expected:
        lines += ["", "## فشل معروف متوقع (لا يُفشل الرن)", ""]
        for row in expected:
            lines.append(f"- **{row['id']}** — {row['title']}: {row.get('expected_reason') or ''}")
    if failures:
        lines += ["", "## تفصيل الفشل", ""]
        for row in failures:
            lines.append(f"### {row['id']} — {row['title']}")
            for check in row["details"]:
                if not check["ok"]:
                    lines.append(f"- {check['label']}: الفعلي `{check['actual']}` · المتوقع `{check['expected']}`")
            lines.append("")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
