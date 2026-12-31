"""مشغّل السيناريوهات التكميلية — معاملة واحدة لكل سيناريو وrollback."""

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
from scenarios_extra import SCENARIOS_EXTRA  # noqa: E402


def main():
    from django.db import transaction

    only = sys.argv[1] if len(sys.argv) > 1 else None
    total_ok = total_fail = 0
    for sid, title, fn in SCENARIOS_EXTRA:
        if only and not sid.startswith(only):
            continue
        ck = Checker()
        stopped = None
        try:
            with transaction.atomic():
                ctx = Ctx(sid.replace("-", ""))
                fn(ctx, ck)
                transaction.set_rollback(True)
        except Exception as exc:  # noqa: BLE001
            import traceback

            stopped = f"{type(exc).__name__}: {exc}"
            ck._add("السيناريو اكتمل بلا استثناء", False, traceback.format_exc()[-600:], "تنفيذ كامل")
        failed = [c for c in ck.checks if not c["ok"]]
        total_ok += len(ck.checks) - len(failed)
        total_fail += len(failed)
        print(f"== {sid} {title} — فحوص {len(ck.checks)} · ناجح {len(ck.checks) - len(failed)} · فاشل {len(failed)}")
        for c in ck.checks:
            if not c["ok"]:
                print(f"   [FAIL] {c['label']} | {c['actual']}")
        if stopped:
            print(f"   [STOP] {stopped}")
    print(f"== TOTAL ناجح {total_ok} · فاشل {total_fail}")
    return 0 if total_fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
