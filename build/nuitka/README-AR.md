بناء نسخة ويندوز تجريبية من Admrail ERP v3

١. على جهازك إنت، ثبّت Python 3.12 لويندوز (Windows installer 64-bit لأجهزة Intel أو AMD) من https://www.python.org/downloads/windows/، وسيب خيار Python Launcher مفعّل. لو عندك النسخة دي، مش محتاج تثبّتها تاني. مش محتاج Visual Studio أو PostgreSQL عشان تبني. سيب الإنترنت شغّال: أول مرة السكربت هينزّل Nuitka وأداة الترجمة تلقائيًا.

٢. افتح مجلد ERP-v3 على جهازك. اكتب powershell في شريط عنوان المجلد واضغط Enter. نفّذ كل سطر لوحده، ومتكمّلش لو الأمر الأول فشل:

git pull --ff-only
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build\nuitka\build-windows.ps1

لو المشروع عندك من ملف ZIP بدل Git، نزّل نسخة جديدة بعد دمج التعديل، وفكها وشغّل الأمر التاني بس من المجلد الجديد. سماح تشغيل السكربت خاص بالأمر ده، مش تغيير دائم في الجهاز.

٣. لو نجح، هتشوف Build complete وهتلاقي erp-backend.exe جوه build\nuitka\out\erp_entry.dist. خليك محتفظ بالمجلد كله، مش الـEXE لوحده. لو ظهر خطأ، ابعت آخر رسالة بالضبط. لو py مش معروف، راجع Python Launcher. لو التنزيل فشل، راجع اتصال الإنترنت. متثبّتش Visual Studio تلقائيًا، هنشوف الأول هل المشكلة من أداة الترجمة ولا من حاجة تانية.

ما تسلّمش المخرج للعميل لسه. بناء ويندوز محتاج أول تجربة فعلية، وبعدها فحص الترحيل مع قاعدة PostgreSQL تجريبية فاضية، والواجهة والترخيص.

للدعم الفني: لو التشخيص أكد إن العطل من MinGW64 وVisual Studio Build Tools مع C++ وWindows SDK مثبتين بالفعل، ينفع تعيد المحاولة بالأمر التالي. السكربت لا يثبّت MSVC ولا يعيد البناء تلقائيًا بعد أي خطأ، حتى لا يخفي السبب.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build\nuitka\build-windows.ps1 -Compiler msvc
```

للفحص الفني: شغّل `verify_dist.ps1` ومرّر `-DatabaseUrl` لقاعدة اختبار فارغة، مش قاعدة عميل. `runserver` و`serve` للفحص المحلي، مش للإنتاج. بناء الخلفية يترجم كود ERP، بينما ملفات `.pyc` لمكتبات الطرف الثالث قابلة للتفكيك. راجع `REPORT-AR.md` لحالة الاختبار.
