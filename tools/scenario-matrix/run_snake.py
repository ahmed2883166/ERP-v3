"""مشغّل السلسلة السنوية وحدها — ملف واحد، معاملة واحدة، rollback في الآخر."""

from __future__ import annotations

import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(HERE))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp_v3.settings")

import django  # noqa: E402

django.setup()

from harness import Ctx, Checker  # noqa: E402
from scenarios_snake import year01_snake  # noqa: E402


def main():
    from django.db import transaction

    ck = Checker()
    stopped = None
    try:
        with transaction.atomic():
            ctx = Ctx("SNK")
            year01_snake(ctx, ck)
            transaction.set_rollback(True)
    except Exception as exc:  # noqa: BLE001
        import traceback

        stopped = f"{type(exc).__name__}: {exc}"
        ck._add("السلسلة اكتملت بلا استثناء", False, traceback.format_exc()[-800:], "تنفيذ كامل")

    failed = [c for c in ck.checks if not c["ok"]]
    print(f"== خطوات/فحوص: {len(ck.checks)} — فشل {len(failed)}")
    for c in ck.checks:
        print(("  [OK] " if c["ok"] else "  [FAIL] ") + c["label"] + ("" if c["ok"] else f" | {c['actual']}"))
    out = HERE / "snake-result.json"
    out.write_text(
        json.dumps({"stopped": stopped, "checks": ck.checks}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("== توقف عند:", stopped or "لا")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
