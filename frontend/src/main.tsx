import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
// Bootstrap 5 RTL من الحزمة المثبّتة محليًا (npm) — بدون أي CDN،
// فيُبنى مع التطبيق ويعمل دون إنترنت. يُستورد قبل index.css
// حتى تتقدّم قواعدنا المخصصة عليه عند التعارض.
import 'bootstrap/dist/css/bootstrap.rtl.min.css'
import './index.css'
import './look.css'
import './invoice-layout.css'
// معيار الجداول الموحّد (docs/ui-table-standard-ar.md) — يُحمَّل أخيرًا فيغلب
import './tables.css'
// شكل الدفعة الرابعة (فاتورة/موديولات/كارت صنف) — متغيرات ثيم فقط
import './shape.css'
// ورقة القوائم المالية: تُحمَّل بعد معيار الجداول فتغلب قواعده.
import './statements.css'
// ثيم الأوراكل: بيتحمّل آخر ملف عشان كثافة الجداول تغلب أي قاعدة سابقة.
import './oracle-theme.css'
import App from './App.tsx'
import { AuthProvider } from './auth.tsx'
import { PermissionsProvider } from './permissions.tsx'
import { installTableTooltips } from './table-tooltips.ts'
import { installTableCards } from './table-cards.ts'
import { installTopbarOffset } from './topbar-offset.ts'

installTableTooltips()
installTableCards()
installTopbarOffset()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <PermissionsProvider>
          <App />
        </PermissionsProvider>
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
)
