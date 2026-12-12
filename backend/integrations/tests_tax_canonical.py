"""اختبارات تطبيع C14N 1.1 — الأساس اللي عليه بصمة ZATCA."""

from __future__ import annotations

from django.test import SimpleTestCase

from integrations import crypto
from integrations.canonical import CanonicalizationError, c14n11

BASE = """<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>INV-1</cbc:ID>
  <cbc:PayableAmount currencyID="SAR" note="a">1150.00</cbc:PayableAmount>
</Invoice>"""


class C14nTests(SimpleTestCase):
    def test_attribute_order_and_whitespace_do_not_change_the_result(self):
        reordered = """<Invoice xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
 xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"><cbc:ID>INV-1</cbc:ID>
<cbc:PayableAmount note="a" currencyID="SAR">1150.00</cbc:PayableAmount></Invoice>"""
        self.assertEqual(c14n11(BASE), c14n11(reordered))

    def test_attributes_are_sorted(self):
        out = c14n11(BASE)
        self.assertLess(out.index('currencyID="SAR"'), out.index('note="a"'))

    def test_output_has_no_xml_declaration_and_no_indentation(self):
        out = c14n11(BASE)
        self.assertFalse(out.startswith("<?xml"))
        self.assertNotIn("\n", out)

    def test_empty_element_is_written_as_open_close_pair(self):
        out = c14n11('<a xmlns="u"><b/></a>')
        self.assertEqual(out, '<a xmlns="u"><b></b></a>')

    def test_text_and_attribute_escaping(self):
        out = c14n11('<a xmlns="u" t="1 &amp; 2 &quot;x&quot;">5 &lt; 6 &amp; 7</a>')
        self.assertIn('t="1 &amp; 2 &quot;x&quot;"', out)
        self.assertIn("5 &lt; 6 &amp; 7", out)

    def test_carriage_return_in_attribute_is_escaped(self):
        out = c14n11('<a xmlns="u" t="x&#13;y"/>')
        self.assertIn("&#xD;", out)

    def test_comments_are_dropped(self):
        out = c14n11('<a xmlns="u"><!-- note --><b>1</b></a>')
        self.assertNotIn("note", out)

    def test_canonicalization_is_idempotent(self):
        once = c14n11(BASE)
        self.assertEqual(c14n11(once), once)

    def test_invalid_document_raises(self):
        with self.assertRaises(CanonicalizationError):
            c14n11("<a><b></a>")


class HashOnCanonicalTests(SimpleTestCase):
    def test_hash_equal_for_equivalent_documents(self):
        reordered = BASE.replace('currencyID="SAR" note="a"', 'note="a" currencyID="SAR"')
        self.assertEqual(crypto.zatca_invoice_hash(BASE), crypto.zatca_invoice_hash(reordered))

    def test_hash_changes_with_amount(self):
        self.assertNotEqual(
            crypto.zatca_invoice_hash(BASE), crypto.zatca_invoice_hash(BASE.replace("1150.00", "1151.00"))
        )

    def test_hash_matches_sha256_of_canonical_document(self):
        import base64
        import hashlib

        expected = base64.b64encode(hashlib.sha256(c14n11(BASE).encode("utf-8")).digest()).decode()
        self.assertEqual(crypto.zatca_invoice_hash(BASE), expected)
