"""أداة تحقق قبل/بعد: هل تغيّرت صلاحيات أي مستخدم بعد تحويل الحقل القديم؟

الاستخدام:
    python manage.py legacy_role_check --snapshot /tmp/before.json   # قبل الهجرة
    python manage.py legacy_role_check --compare /tmp/before.json    # بعدها

يقارن الصلاحيات الفعلية لكل مستخدم (get_user_permissions على شركته وفرعه)
ويلفّ الفروق. أي فرق = مستخدم تغيّرت صلاحياته، والأمر يخرج بكود 1.
"""

import json
import sys

from django.core.management.base import BaseCommand

from core.models import User
from permissions.services import get_user_permissions


class Command(BaseCommand):
    help = "لقطة أو مقارنة صلاحيات المستخدمين الفعلية — تحقق صفر تغيير بعد هجرة."

    def add_arguments(self, parser):
        parser.add_argument("--snapshot", help="مسار ملف اللقطة (يُكتب)")
        parser.add_argument("--compare", help="مسار لقطة سابقة (تُقارن)")

    def _snapshot(self):
        snapshot = {}
        users = User.objects.filter(company__isnull=False).select_related("company", "branch")
        for user in users.iterator():
            key = f"{user.username}#{user.pk}"
            snapshot[key] = sorted(get_user_permissions(user, user.company))
        return snapshot

    def handle(self, *args, **options):
        snapshot = self._snapshot()
        if options.get("snapshot"):
            with open(options["snapshot"], "w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, ensure_ascii=False, indent=1)
            self.stdout.write(f"لقطة {len(snapshot)} مستخدمًا → {options['snapshot']}")
        if options.get("compare"):
            with open(options["compare"], encoding="utf-8") as handle:
                before = json.load(handle)
            changed = {}
            for key, after in snapshot.items():
                old = before.get(key)
                if old is None:
                    changed[key] = {"before": "<مستخدم جديد>", "after": len(after)}
                elif old != after:
                    changed[key] = {
                        "gained": sorted(set(after) - set(old)),
                        "lost": sorted(set(old) - set(after)),
                    }
            for key in before:
                if key not in snapshot:
                    changed[key] = {"before": len(before[key]), "after": "<محذوف>"}
            self.stdout.write(f"المستخدمون المقارَنون: {len(snapshot)}")
            if changed:
                self.stdout.write(self.style.ERROR(f"تغيّرت صلاحيات {len(changed)} مستخدمًا:"))
                for key, diff in sorted(changed.items()):
                    self.stdout.write(f"  {key}: {json.dumps(diff, ensure_ascii=False)}")
                sys.exit(1)
            self.stdout.write(self.style.SUCCESS("صفر تغيير: صلاحيات كل مستخدم كما كانت بالحرف."))
