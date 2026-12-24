"""«أضِفه كفئة» في بانر الحسابات غير المربوطة: يربط فعلًا أو يقول الحقيقة.

قبل: `adopt` كان `get_or_create(code="cat-<code>", defaults={field: account})`.
لو الفئة بالكود ده موجودة (فئة أنشأها المستخدم بنفس الكود، أو حسابان
يتساويان بعد قص الكود على ٣٢ حرفًا)، الـ`defaults` تُهمَل: الطلب يرجع ٢٠١
ورسالة «تم ربط الحساب بتصنيف جديد» وهو لم يربط شيئًا — الحقل يفضل فاضيًا
في الشاشة بعد إعادة التحميل، والمستخدم يظن أن الحفظ ضاع.

بعد: الحقل يُربط فعليًا على الفئة الموجودة (مع سجل تدقيق)، ولو كان مربوطًا
بالحساب نفسه بالفعل يرجع ٤٠٠ برسالة تقول إن مفيش حاجة اتغيرت.
"""

from accounting.models import ChartOfAccount
from assets.models import AssetCategory

from .tests import AssetsTestBase


class AdoptHonestyTests(AssetsTestBase):
    def _sub(self, code, name_ar="سيارات ركوب"):
        parent = ChartOfAccount.objects.get(company=self.company, code="1400")
        return ChartOfAccount.objects.create(
            company=self.company, code=code, name_ar=name_ar, kind="asset", parent=parent
        )

    def test_adopt_links_the_field_when_the_category_code_already_exists(self):
        account = self._sub("1400-50")
        # فئة بنفس الكود الذي سيولّده adopt، لكن بلا ربط الحساب.
        existing = AssetCategory.objects.create(company=self.company, code="cat-1400-50", name_ar="سيارات")
        self.assertIsNone(existing.asset_account_id)

        resp = self.client.post(
            f"/api/assets/categories/adopt/?company={self.company.id}",
            {"company": self.company.id, "account": account.id, "field": "asset_account"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        existing.refresh_from_db()
        self.assertEqual(existing.asset_account_id, account.id, "الطلب قال «تم الربط» والحقل فضل فاضي")

    def test_adopt_twice_says_nothing_changed_instead_of_claiming_success(self):
        account = self._sub("1400-51")
        first = self.client.post(
            f"/api/assets/categories/adopt/?company={self.company.id}",
            {"company": self.company.id, "account": account.id, "field": "asset_account"},
            format="json",
        )
        self.assertEqual(first.status_code, 201, first.content)

        second = self.client.post(
            f"/api/assets/categories/adopt/?company={self.company.id}",
            {"company": self.company.id, "account": account.id, "field": "asset_account"},
            format="json",
        )
        self.assertEqual(second.status_code, 400, second.content)
        self.assertIn("بالفعل", str(second.data["detail"]))
        self.assertEqual(AssetCategory.objects.filter(company=self.company, asset_account=account).count(), 1)
