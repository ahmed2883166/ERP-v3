"""إعدادات Gunicorn — خادم الإنتاج (LAN والسحابة).

التشغيل:
    gunicorn -c gunicorn.conf.py erp_v3.wsgi:application
عدد العمال من البيئة (WEB_CONCURRENCY، افتراضيًا 3)؛ القاعدة
2×النوى+1 لمن يعرف نوى جهازه، و3 كافية لخادم صغير. خادم التطوير
runserver لا يُستخدم في أي وضع Docker — هو للتطوير المحلي فقط.
"""

import multiprocessing
import os

bind = os.environ.get("GUNICORN_BIND", "0.0.0.0:8000")
workers = int(os.environ.get("WEB_CONCURRENCY", "3") or "3")
if workers < 1:
    workers = 1
# حد أعلى احترازي حتى لا يغرق جهاز صغير بالعمال.
workers = min(workers, 2 * multiprocessing.cpu_count() + 1)
worker_class = "sync"
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "120") or "120")
graceful_timeout = 30
# إعادة تدوير العمال دوريًا لتفادي تسرب الذاكرة البطيء.
max_requests = 1000
max_requests_jitter = 50
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("GUNICORN_LOGLEVEL", "info")
