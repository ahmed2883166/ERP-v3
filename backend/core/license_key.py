"""المفتاح العام للتحقق من تراخيص العملاء — لا يُحرَّر يدويًا.

يُكتب هذا الملف بـ`python build/package/make_license.py init-keys`، والمفتاح
الخاص المقابل يبقى خارج المستودع وعند البائع وحده. تغيير المفتاح هنا يعني أن
كل ترخيص قديم صادر بالمفتاح السابق يصبح غير صالح، فلا تغيّره إلا بقرار.

بصمة المفتاح (SHA-256 لأول 12 بايت من DER): c5270d53a106f673fd5e2236
تاريخ التوليد: 2026-12-15
"""

PUBLIC_KEY_PEM = """-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAETTB6/fZn3zUOxLSbOEhVV8EGwHSz
JF5O7ShdQcij2NnLl5o5JSa8Od5QJxg3cIiAu3QYTHqxc/DyZPDbBFwHaQ==
-----END PUBLIC KEY-----"""
