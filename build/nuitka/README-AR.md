بناء نسخة ويندوز تجريبية من Admrail ERP v3

١. جهّز جهازك، مش جهاز العميل
- ثبّت Python 3.12 ‏64-bit من https://www.python.org/downloads/windows/ وسيب Python Launcher مفعّل.
- من https://visualstudio.microsoft.com/downloads/ نزّل Build Tools for Visual Studio 2022. في المثبّت، اختَر Desktop development with C++ وسيب MSVC وWindows SDK محددين.

٢. افتح مجلد ERP-v3 عندك. اكتب powershell في شريط عنوان المجلد واضغط Enter. نفّذ كل أمر في سطر لوحده:

 git pull --ff-only
 powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build\nuitka\build-windows.ps1

الأمر التاني بيجهز بيئة البناء وينزّل Nuitka والحزم ويبدأ البناء. سماح تشغيل السكربت هنا للنافذة اللي بتشغّله بس، مش تغيير دائم في الجهاز. لو أنت منزل المشروع ZIP بدل Git، نزّل نسخة جديدة بعد إضافة السكربت وتخطى أمر git pull.

لو نجح: هتشوف Build complete، وهتلاقي `erp-backend.exe` جوه `build\nuitka\out\erp_entry.dist`. احتفظ بالمجلد كامل لأن الملف التنفيذي محتاج المكتبات اللي جنبه.
لو ظهر خطأ أو الملف التنفيذي مش موجود: ابعت آخر رسالة خطأ. لو الخطأ بيقول إن py مش موجود، راجع تثبيت Python Launcher. لو بيقول MSVC أو Windows SDK، راجع اختيار C++ في المثبّت.

ما تبعتش المخرج للعميل لسه. نموذج لينكس اشتغل، لكن ويندوز لسه محتاج تجربة بقاعدة PostgreSQL فاضية، وفحص الواجهة والترخيص. البناء مش تشفير، والكود الخلفي بتاع ERP نفسه بيتترجم، بينما ملفات .pyc تخص مكتبات الطرف الثالث ويمكن تفكيكها.

للفحص الفني: شغّل `verify_dist.ps1` ومرّر `-DatabaseUrl` لقاعدة اختبار فارغة ومخصصة للتجربة، وليس قاعدة عميل. نجاح الفحص يثبت تشغيل الخلفية والترحيل فقط. `runserver` وأمر `serve` للفحص المحلي، وليسوا توصية للإنتاج. راجع `REPORT-AR.md` لحالة الاختبار والملاحظات.
