"""اختبارات طبقة التوقيع والتشفير — بلا شبكة وبلا قاعدة بيانات."""

from __future__ import annotations

import base64
from datetime import datetime
from decimal import Decimal

from django.test import SimpleTestCase

from integrations import crypto

INVOICE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
<cbc:ProfileID>reporting:1.0</cbc:ProfileID>
<cbc:ID>INV-2026-102</cbc:ID>
<cac:AccountingSupplierParty><cac:Party><cbc:CompanyID>300000000000003</cbc:CompanyID></cac:Party></cac:AccountingSupplierParty>
<cac:LegalMonetaryTotal><cbc:PayableAmount currencyID="SAR">1150.00</cbc:PayableAmount></cac:LegalMonetaryTotal>
</Invoice>"""


class ZatcaHashTests(SimpleTestCase):
    def test_hash_is_stable_for_same_document(self):
        self.assertEqual(crypto.zatca_invoice_hash(INVOICE_XML), crypto.zatca_invoice_hash(INVOICE_XML))

    def test_hash_changes_when_amount_changes(self):
        changed = INVOICE_XML.replace("1150.00", "1151.00")
        self.assertNotEqual(crypto.zatca_invoice_hash(INVOICE_XML), crypto.zatca_invoice_hash(changed))

    def test_hash_ignores_signature_block(self):
        cert_pem, key_pem = crypto.generate_test_certificate()
        stamped = crypto.stamp_zatca_invoice(INVOICE_XML, key_pem, cert_pem)
        self.assertEqual(crypto.zatca_invoice_hash(stamped), crypto.zatca_invoice_hash(INVOICE_XML))


class ZatcaStampTests(SimpleTestCase):
    def setUp(self):
        self.cert_pem, self.key_pem = crypto.generate_test_certificate()

    def test_stamp_injects_ubl_extensions_before_supplier_party(self):
        stamped = crypto.stamp_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem)
        self.assertIn("<ext:UBLExtensions ", stamped)
        self.assertLess(stamped.index("<ext:UBLExtensions "), stamped.index("<cac:AccountingSupplierParty>"))
        self.assertIn("<ds:SignatureValue>", stamped)

    def test_embedded_digest_equals_recomputed_hash(self):
        stamped = crypto.stamp_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem)
        digest = crypto.zatca_invoice_hash(INVOICE_XML)
        self.assertIn(f"<ds:DigestValue>{digest}</ds:DigestValue>", stamped)

    def test_stamp_verifies_with_certificate(self):
        stamped = crypto.stamp_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem)
        self.assertTrue(crypto.verify_zatca_stamp(stamped, self.cert_pem))

    def test_tampered_digest_breaks_verification(self):
        stamped = crypto.stamp_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem)
        digest = crypto.zatca_invoice_hash(INVOICE_XML)
        tampered = stamped.replace(digest, crypto.zatca_invoice_hash(INVOICE_XML.replace("1150.00", "1.00")))
        self.assertFalse(crypto.verify_zatca_stamp(tampered, self.cert_pem))


class XadesPropertiesTests(SimpleTestCase):
    def setUp(self):
        self.cert_pem, self.key_pem = crypto.generate_test_certificate()

    def test_stamp_carries_signed_properties_with_signing_time(self):
        stamped = crypto.stamp_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem)
        self.assertIn('<xades:SignedProperties Id="xadesSignedProperties">', stamped)
        self.assertIn("<xades:SigningTime>", stamped)
        signing_time = stamped.split("<xades:SigningTime>", 1)[1].split("</xades:SigningTime>", 1)[0]
        self.assertRegex(signing_time, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_signed_info_has_two_references(self):
        stamped = crypto.stamp_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem)
        self.assertEqual(len(crypto.zatca_stamp_digests(stamped)), 2)
        self.assertIn('URI="#xadesSignedProperties"', stamped)

    def test_properties_digest_matches_the_properties_block(self):
        signed = crypto.sign_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem)
        self.assertEqual(
            signed["properties_digest"], crypto.sha256_b64(crypto._canonical_fragment(signed["properties"]))
        )
        stamped = crypto.stamp_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem, signed=signed)
        self.assertEqual(crypto.zatca_stamp_digests(stamped)[1], signed["properties_digest"])

    def test_signature_covers_signed_info_not_only_the_digest(self):
        signed = crypto.sign_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem)
        self.assertTrue(
            crypto.verify_digest(
                self.key_pem,
                crypto._canonical_fragment(signed["signed_info"]),
                base64.b64decode(signed["signature_b64"]),
            )
        )

    def test_certificate_digest_is_sha256_of_der(self):
        signed = crypto.sign_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem)
        cert_der = crypto.load_certificate(self.cert_pem).public_bytes(crypto.serialization.Encoding.DER)
        expected = base64.b64encode(crypto.hashlib.sha256(cert_der).digest()).decode()
        self.assertIn(f"<ds:DigestValue>{expected}</ds:DigestValue>", signed["properties"])

    def test_stamp_declares_all_prefixes_inline(self):
        stamped = crypto.stamp_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem)
        block = stamped.split("<ext:UBLExtensions", 1)[1].split(">", 1)[0]
        for prefix in ("xmlns:ext=", "xmlns:sig=", "xmlns:sac=", "xmlns:ds=", "xmlns:xades="):
            self.assertIn(prefix, block)


class ZatcaQrTests(SimpleTestCase):
    def setUp(self):
        self.cert_pem, self.key_pem = crypto.generate_test_certificate()
        self.digest = crypto.zatca_invoice_hash(INVOICE_XML)
        self.signature = base64.b64encode(crypto.sign_digest(self.key_pem, base64.b64decode(self.digest))).decode(
            "ascii"
        )
        self.qr = crypto.build_zatca_qr_phase2(
            seller_name="شركة النيل للتجارة",
            vat_number="300000000000003",
            issued_at=datetime(2026, 12, 9, 10, 30),
            total_with_vat=Decimal("46398.00"),
            vat_total=Decimal("5698.00"),
            invoice_hash_b64=self.digest,
            signature_b64=self.signature,
            public_key_b64=crypto.public_key_b64(self.key_pem),
        )

    def test_phase2_qr_carries_all_nine_tags(self):
        tags = crypto.parse_tlv(self.qr)
        self.assertEqual(sorted(tags), list(range(1, 10)))

    def test_phase2_qr_carries_hash_signature_and_public_key(self):
        tags = crypto.parse_tlv(self.qr)
        self.assertEqual(tags[6], self.digest)
        self.assertEqual(tags[7], self.signature)
        self.assertTrue(tags[8])
        self.assertEqual(tags[1], "شركة النيل للتجارة")
        self.assertEqual(tags[4], "46398.00")
        self.assertEqual(tags[5], "5698.00")

    def test_phase2_stamp_tag_is_sha256_of_first_five_tags(self):
        tags = crypto.parse_tlv(self.qr)
        source = b"".join(crypto._tlv(tag, tags[tag]) for tag in (1, 2, 3, 4, 5))
        self.assertEqual(tags[9], base64.b64encode(crypto.hashlib.sha256(source).digest()).decode())

    def test_phase2_qr_signature_is_the_document_signature(self):
        signed = crypto.sign_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem)
        stamped = crypto.stamp_zatca_invoice(INVOICE_XML, self.key_pem, self.cert_pem, signed=signed)
        self.assertTrue(crypto.verify_zatca_stamp(stamped, self.cert_pem))
        self.assertEqual(crypto.parse_tlv(self.qr)[7], self.signature)

    def test_tlv_parser_rejects_broken_payload(self):
        with self.assertRaises(crypto.CryptoError):
            crypto.parse_tlv("not-base64!!")


class EtaSealTests(SimpleTestCase):
    DOCUMENT = {
        "issuer": {"id": "300000000000003", "name": "شركة النيل للتجارة"},
        "totalAmount": "46398.00",
        "invoiceLines": [{"description": "جهاز", "quantity": "4"}],
    }

    def test_seal_verifies_with_certificate(self):
        cert_pem, key_pem = crypto.generate_test_certificate(key_kind="rsa")
        seal = crypto.eta_seal(self.DOCUMENT, key_pem, algorithm="rsa")
        self.assertTrue(crypto.eta_verify_seal(self.DOCUMENT, seal, cert_pem))

    def test_seal_fails_when_document_tampered(self):
        cert_pem, key_pem = crypto.generate_test_certificate(key_kind="rsa")
        seal = crypto.eta_seal(self.DOCUMENT, key_pem, algorithm="rsa")
        tampered = dict(self.DOCUMENT, totalAmount="1.00")
        self.assertFalse(crypto.eta_verify_seal(tampered, seal, cert_pem))

    def test_document_hash_matches_payload(self):
        _cert_pem, key_pem = crypto.generate_test_certificate(key_kind="rsa")
        seal = crypto.eta_seal(self.DOCUMENT, key_pem, algorithm="rsa")
        self.assertEqual(seal["documentHash"], crypto.sha256_b64(crypto.eta_document_bytes(self.DOCUMENT)))


class TestCertificateTests(SimpleTestCase):
    def test_generated_key_matches_certificate(self):
        cert_pem, key_pem = crypto.generate_test_certificate(common_name="ADMRAIL SANDBOX")
        cert = crypto.load_certificate(cert_pem)
        key = crypto.load_private_key(key_pem)
        self.assertEqual(cert.public_key().public_numbers(), key.public_key().public_numbers())
        self.assertIn("ADMRAIL SANDBOX", cert.subject.rfc4514_string())

    def test_empty_pem_raises_arabic_error(self):
        with self.assertRaises(crypto.CryptoError) as ctx:
            crypto.load_private_key("")
        self.assertIn("مفتاح خاص", str(ctx.exception))


class ZatcaCsrTests(SimpleTestCase):
    def _csr(self, **kwargs):
        from cryptography import x509 as cx509

        _cert, key = crypto.generate_test_certificate()
        pem = crypto.generate_zatca_csr(
            key,
            common_name=kwargs.get("common_name", "1-Admrail|2-ERP|3-1234567890"),
            organization=kwargs.get("organization", "شركة النيل للتجارة"),
            invoice_type=kwargs.get("invoice_type", "1100"),
            address=kwargs.get("address", "Riyadh"),
            business_category=kwargs.get("business_category", "Retail"),
        )
        return cx509.load_pem_x509_csr(pem.encode()), pem

    def test_csr_signature_is_valid(self):
        csr, _pem = self._csr()
        self.assertTrue(csr.is_signature_valid)

    def test_csr_carries_the_three_zatca_subject_fields(self):
        csr, _pem = self._csr()
        values = {attr.oid.dotted_string: attr.value for attr in csr.subject}
        self.assertEqual(values[crypto.ZATCA_INVOICE_TYPE_OID], "1100")
        self.assertEqual(values[crypto.ZATCA_ADDRESS_OID], "Riyadh")
        self.assertEqual(values[crypto.ZATCA_BUSINESS_CATEGORY_OID], "Retail")

    def test_csr_carries_the_zatca_template_in_san(self):
        csr, _pem = self._csr()
        san = csr.extensions.get_extension_for_class(__import__("cryptography").x509.SubjectAlternativeName).value
        other_names = san.get_values_for_type(__import__("cryptography").x509.OtherName)
        self.assertEqual(len(other_names), 1)
        self.assertEqual(other_names[0].type_id.dotted_string, crypto.ZATCA_TEMPLATE_OID)
        # القيمة UTF8String تحمل اسم القالب ZATCA.
        self.assertIn(b"ZATCA", other_names[0].value)

    def test_csr_has_no_pem_headers_in_body(self):
        from integrations.clients import generate_csr

        _cert, key = crypto.generate_test_certificate()
        pem = generate_csr(key, common_name="EGS", organization="Admrail")
        body = "".join(line for line in pem.splitlines() if "-----" not in line)
        self.assertTrue(body)
        self.assertNotIn("-", body)
