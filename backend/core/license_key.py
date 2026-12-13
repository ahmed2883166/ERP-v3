"""المفتاح العام للتحقق من تراخيص العملاء — لا يُحرَّر يدويًا.

يُكتب هذا الملف بـ`python build/package/make_license.py init-keys`، والمفتاح
الخاص المقابل يبقى خارج المستودع وعند البائع وحده. تغيير المفتاح هنا يعني أن
كل ترخيص قديم صادر بالمفتاح السابق يصبح غير صالح، فلا تغيّره إلا بقرار.

بصمة المفتاح (SHA-256 لأول 12 بايت من DER): 3f0a79ebb421195674577517
تاريخ التوليد: 2026-12-13
"""

PUBLIC_KEY_PEM = """-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEf/Nnb70nuXDFcAFml+Q9dNc7O7ye
wWy+gVJTjM3ZYCknbHOCkYqvjt8Nv6/2jorMzGKySxrEajvHDZqvdNevHA==
-----END PUBLIC KEY-----"""
