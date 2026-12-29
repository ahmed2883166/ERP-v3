// معاينة محلية لكارت القيد داخل الشاشات — للقطات الشاشة فقط.
// ليست جزءًا من التطبيق: لا تُستورد من App.tsx ولا تدخل حزمة العميل.
//
// ?screen=cheques | treasury | eos
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import "bootstrap/dist/css/bootstrap.rtl.min.css";
import "../src/index.css";
import "../src/look.css";
import "../src/tables.css";
import { AuthProvider } from "../src/auth";
import { PermissionsProvider } from "../src/permissions";
import ChequesPage from "../src/pages/cheques/Cheques";
import TreasuryPage from "../src/pages/Treasury";
import EndOfServicePage from "../src/pages/hr/EndOfService";
import { CustodyPage } from "../src/pages/custody";
import { AccrualsPage } from "../src/pages/accruals";
import WarehouseTransfersPage from "../src/pages/warehouses/Transfers";
import { VatReturnPage } from "../src/pages/tax";
import { BillingsPage } from "../src/pages/contracting";
import { InvoicesPage as MedicalInvoicesPage } from "../src/pages/medical";
import PatientPackagesPage from "../src/pages/medical/PatientPackages";
import PatientAdvancesPage from "../src/pages/medical/PatientAdvances";
import { TradeShipmentsPage } from "../src/pages/foreigntrade";
import PartnersPage from "../src/pages/Partners";
import DeliveryNotesPage from "../src/pages/DeliveryNotes";
import AdjustmentsPage from "../src/pages/Adjustments";
import PurchaseReturnsPage from "../src/pages/PurchaseReturns";
import StockCountsPage from "../src/pages/StockCounts";
import CustomerAdvancesPage from "../src/pages/CustomerAdvances";
import InvoicesPage from "../src/pages/Invoices";
import { ServiceOrdersPage } from "../src/pages/services";
import { MaterialIssuesPage, MaterialLossesPage } from "../src/pages/contracting";
import { TransfersPage as AssetTransfersPage } from "../src/pages/assets";
import { DepreciationPage as AssetDepreciationPage } from "../src/pages/assets";
import { SubPaymentsPage } from "../src/pages/contracting";
import GoodsReceiptsPage from "../src/pages/procurement/GoodsReceipts";
import InventoryNrvPage from "../src/pages/InventoryNrv";

const USER = {
  id: 1,
  username: "admin",
  full_name_ar: "أحمد",
  role: "admin",
  company: { id: 1, name: "شركة النيل للنقل" },
  branch: 1,
};

const PERMS = [
  "cheques:create",
  "cheques:post",
  "cheques:reverse",
  "treasury:create",
  "treasury:view",
  "hr:create",
  "hr:post",
  "hr:reverse",
  "accounting:view",
  "accounting:post",
  // شاشة الفواتير: إجراءات الصف («التفاصيل») تظهر بصلاحية العرض.
  "retail:view",
  "retail:post",
  "retail:reverse",
];

function json(data: unknown) {
  return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
}

const JOURNAL_9001 = {
  id: 9001,
  number: "JV-9001",
  entry_date: "2026-12-27",
  status: "POSTED",
  description: "تحصيل شيك 445782 — بنك مصر",
  source_type: "cheque",
  source_id: "12",
  source_label: "شيك",
  source_document_type: "cheque",
  source_number: "445782",
  partner_name: "مؤسسة الدلتا للتجارة",
  lines: [
    { account_code: "1010", account_name: "البنك", debit: "48000.00", credit: "0", description: "تحصيل شيك" },
    { account_code: "1100", account_name: "العملاء — ذمم مدينة", debit: "0", credit: "48000.00", description: "شيك 445782" },
  ],
  total_debit: "48000.00",
  total_credit: "48000.00",
};

const JOURNAL_9002 = {
  id: 9002,
  number: "JV-9002",
  entry_date: "2026-12-20",
  status: "POSTED",
  description: "تسوية نهاية خدمة — منى عبد الرحمن (E-007)",
  source_type: "eos_settlement",
  source_id: "71",
  source_label: "تسوية نهاية خدمة",
  source_document_type: "",
  source_number: "",
  partner_name: "",
  lines: [
    { account_code: "6200", account_name: "مصروفات المرتبات والأجور", debit: "55100.00", credit: "0", description: "مكافأة + بدل إجازات" },
    { account_code: "2200", account_name: "مستحقات المرتبات", debit: "0", credit: "55100.00", description: "مستحق للموظف" },
  ],
  total_debit: "55100.00",
  total_credit: "55100.00",
};

const JOURNAL_9003 = {
  id: 9003,
  number: "JV-9003",
  entry_date: "2026-12-27",
  status: "POSTED",
  description: "قبض من العميل — فاتورة 1188",
  source_type: "treasury_transaction",
  source_id: "501",
  source_label: "حركة خزينة",
  source_document_type: "",
  source_number: "",
  partner_name: "مؤسسة الدلتا للتجارة",
  lines: [
    { account_code: "1010", account_name: "البنك", debit: "12500.00", credit: "0", description: "تحصيل" },
    { account_code: "1100", account_name: "العملاء — ذمم مدينة", debit: "0", credit: "12500.00", description: "فاتورة 1188" },
  ],
  total_debit: "12500.00",
  total_credit: "12500.00",
};

const CHEQUES = [
  {
    id: 12,
    kind: "RECEIVED",
    kind_display: "وارد",
    cheque_number: "445782",
    bank_name: "بنك مصر",
    amount: "48000.00",
    issue_date: "2026-12-10",
    due_date: "2026-12-25",
    status: "CLEARED",
    status_display: "محصَّل",
    partner_name: "مؤسسة الدلتا للتجارة",
    journal_entry: 9001,
    journal_entry_number: "JV-9001",
    allocations: [],
  },
  {
    id: 13,
    kind: "ISSUED",
    kind_display: "صادر",
    cheque_number: "778211",
    bank_name: "بنك القاهرة",
    amount: "21500.00",
    issue_date: "2026-12-18",
    due_date: "2027-01-05",
    status: "PENDING",
    status_display: "انتظار الاستحقاق",
    partner_name: "شركة النور للتوريدات",
    journal_entry: null,
    journal_entry_number: null,
    allocations: [],
  },
  {
    id: 14,
    kind: "RECEIVED",
    kind_display: "وارد",
    cheque_number: "552104",
    bank_name: "البنك التجاري",
    amount: "9300.00",
    issue_date: "2026-11-02",
    due_date: "2026-11-20",
    status: "BOUNCED",
    status_display: "مرتد",
    partner_name: "ورشة الأمل",
    journal_entry: 9001,
    journal_entry_number: "JV-9001",
    reversal_entry_number: "JV-9012",
    allocations: [],
  },
];

const TRANSACTIONS = [
  {
    id: 501,
    treasury_account: 3,
    treasury_account_name: "الخزينة الرئيسية",
    kind: "RECEIPT",
    amount: 12500,
    transaction_date: "2026-12-27",
    description: "قبض من العميل — فاتورة 1188",
    journal_entry: 9003,
  },
  {
    id: 502,
    treasury_account: 4,
    treasury_account_name: "بنك مصر — جاري",
    kind: "PAYMENT",
    amount: 3400,
    transaction_date: "2026-12-26",
    description: "سداد مصروف نقل",
    journal_entry: 9003,
  },
];

const SETTLEMENTS = [
  {
    id: 71,
    employee_name: "منى عبد الرحمن",
    employee_code: "E-007",
    termination_date: "2026-12-20",
    reason: "resignation",
    status: "posted",
    years_of_service: "7",
    months_due: "4",
    salary_snapshot: "18000.00",
    eos_amount: "42500.00",
    unused_leave_days: "26",
    unused_leave_amount: "15600.00",
    loan_deduction: "3000.00",
    net_amount: "55100.00",
    journal_entry: 9002,
  },
  {
    id: 72,
    employee_name: "سامي فؤاد",
    employee_code: "E-008",
    termination_date: "2026-12-22",
    reason: "contract_end",
    status: "draft",
    years_of_service: "3",
    months_due: "2",
    salary_snapshot: "12000.00",
    eos_amount: "9000.00",
    unused_leave_days: "8",
    unused_leave_amount: "3200.00",
    loan_deduction: "0.00",
    net_amount: "12200.00",
    journal_entry: null,
  },
];

const JOURNAL_9004 = {
  id: 9004,
  number: "JV-9004",
  entry_date: "2026-12-27",
  status: "POSTED",
  description: "تسوية عهدة منى عبد الرحمن — مصروفات تشغيل ديسمبر",
  source_type: "custody_settlement",
  source_id: "31",
  source_label: "تسوية عهدة",
  source_document_type: "",
  source_number: "",
  partner_name: "",
  lines: [
    { account_code: "6000", account_name: "مصروفات عمومية وإدارية", debit: "18500.00", credit: "0", description: "إيصالات العهدة" },
    { account_code: "1160", account_name: "عهد الموظفين", debit: "0", credit: "18500.00", description: "إقفال العهدة" },
  ],
  total_debit: "18500.00",
  total_credit: "18500.00",
};

const CUSTODIES = [
  {
    id: 31,
    employee: 7,
    employee_name: "منى عبد الرحمن",
    employee_code: "E-007",
    amount: 20000,
    purpose: "مصروفات تشغيل شهر ديسمبر",
    issue_date: "2026-12-02",
    treasury_account: 3,
    treasury_account_name: "الخزينة الرئيسية",
    ledger_account_code: "1160",
    ledger_account_name: "عهد الموظفين",
    status: "CLOSED",
    expense_journal: 9004,
    total_expensed: 18500,
    total_returned: 1500,
    payable_to_employee: 0,
    remaining_balance: 0,
    settlements: [],
  },
  {
    id: 32,
    employee: 8,
    employee_name: "سامي فؤاد",
    employee_code: "E-008",
    amount: 8000,
    purpose: "شراء مستلزمات صيانة",
    issue_date: "2026-12-21",
    treasury_account: 3,
    treasury_account_name: "الخزينة الرئيسية",
    ledger_account_code: "1160",
    ledger_account_name: "عهد الموظفين",
    status: "OPEN",
    expense_journal: null,
    total_expensed: 0,
    total_returned: 0,
    payable_to_employee: 0,
    remaining_balance: 8000,
    settlements: [],
  },
];

const JOURNAL_9005 = {
  id: 9005,
  number: "JV-9005",
  entry_date: "2026-12-27",
  status: "POSTED",
  description: "إثبات استحقاق كهرباء ديسمبر",
  source_type: "accrual",
  source_id: "41",
  source_label: "استحقاق",
  source_document_type: "",
  source_number: "",
  partner_name: "",
  lines: [
    { account_code: "6000", account_name: "مصروفات عمومية وإدارية", debit: "7400.00", credit: "0", description: "كهرباء ديسمبر" },
    { account_code: "2120", account_name: "مصروفات مستحقة", debit: "0", credit: "7400.00", description: "استحقاق" },
  ],
  total_debit: "7400.00",
  total_credit: "7400.00",
};

const ACCRUALS = [
  {
    id: 41,
    description: "كهرباء ديسمبر — شركة الكهرباء",
    expense_account: 6100,
    expense_account_code: "6100",
    expense_account_name: "مصروفات كهرباء",
    ledger_account_code: "2120",
    ledger_account_name: "مصروفات مستحقة",
    amount: 7400,
    due_date: "2027-01-10",
    record_date: "2026-12-27",
    status: "OPEN",
    record_journal: 9005,
    paid_amount: 0,
    remaining_balance: 7400,
    payments: [],
    installments: [],
  },
  {
    id: 42,
    description: "إيجار المخزن — يناير",
    expense_account: 6100,
    expense_account_code: "6100",
    expense_account_name: "مصروفات النقل والشحن",
    ledger_account_code: "2120",
    ledger_account_name: "مصروفات مستحقة",
    amount: 12000,
    due_date: "2027-01-01",
    record_date: "2026-12-27",
    status: "OPEN",
    record_journal: null,
    paid_amount: 0,
    remaining_balance: 12000,
    payments: [],
    installments: [],
  },
];

const JOURNAL_9006 = {
  id: 9006,
  number: "JV-9006",
  entry_date: "2026-12-27",
  status: "POSTED",
  description: "تحويل مخازن WT-2026-0044",
  source_type: "warehouse_transfer",
  source_id: "WT-2026-0044",
  source_label: "تحويل مخازن",
  source_document_type: "",
  source_number: "WT-2026-0044",
  partner_name: "",
  lines: [
    { account_code: "1200", account_name: "المخزون", debit: "9600.00", credit: "0", description: "استلام — فرع طنطا" },
    { account_code: "1200", account_name: "المخزون", debit: "0", credit: "9600.00", description: "صرف — المخزن الرئيسي" },
  ],
  total_debit: "9600.00",
  total_credit: "9600.00",
};

const WAREHOUSE_TRANSFERS = [
  {
    id: 61,
    branch: 1,
    from_warehouse: 1,
    from_warehouse_name: "مخزن الفرع الرئيسي",
    to_warehouse: 2,
    to_warehouse_name: "مخزن فرع طنطا",
    number: "WT-2026-0044",
    transfer_date: "2026-12-27",
    status: "POSTED",
    lines: [
      { product: 1, product_name: "صنف أ", quantity: 12 },
      { product: 2, product_name: "صنف ب", quantity: 4 },
    ],
  },
  {
    id: 62,
    branch: 1,
    from_warehouse: 2,
    from_warehouse_name: "مخزن فرع طنطا",
    to_warehouse: 1,
    to_warehouse_name: "مخزن الفرع الرئيسي",
    number: "WT-2026-0045",
    transfer_date: "2026-12-27",
    status: "DRAFT",
    lines: [{ product: 3, product_name: "صنف ج", quantity: 2 }],
  },
];

const VAT_RETURNS = [
  {
    id: 81,
    period_key: "2026-11",
    period_start: "2026-11-01",
    period_end: "2026-11-30",
    status: "SETTLED",
    output_tax: "42800.00",
    input_tax: "31150.00",
    adjustment: "0.00",
    net_payable: "11650.00",
    settlement_entry: 9003,
    settlement_number: "JV-9003",
    paid_amount: "11650.00",
    remaining_amount: "0.00",
    payment_status: "PAID",
    payments: [],
    submitted_at: "2026-12-05",
  },
  {
    id: 82,
    period_key: "2026-12",
    period_start: "2026-12-01",
    period_end: "2026-12-31",
    status: "DRAFT",
    output_tax: "51200.00",
    input_tax: "36400.00",
    adjustment: "0.00",
    net_payable: "14800.00",
    settlement_entry: null,
    settlement_number: null,
    paid_amount: "0.00",
    remaining_amount: "14800.00",
    payment_status: "DRAFT",
    payments: [],
    submitted_at: null,
  },
];

const JOURNAL_9007 = {
  id: 9007,
  number: "JV-9007",
  entry_date: "2026-12-24",
  status: "POSTED",
  description: "استحقاق مستخلص PB-2026-012 — برج النيل",
  source_type: "progress_billing",
  source_id: "91",
  source_label: "مستخلص أعمال",
  source_document_type: "",
  source_number: "PB-2026-012",
  partner_name: "شركة النيل للإنشاءات",
  lines: [
    { account_code: "1100", account_name: "العملاء — ذمم مدينة", debit: "456000.00", credit: "0", description: "مستخلص معتمد" },
    { account_code: "2300", account_name: "محجوز ضمان مقاولي الباطن", debit: "0", credit: "24000.00", description: "5% ضمان" },
    { account_code: "4300", account_name: "إيرادات عقود المقاولات", debit: "0", credit: "432000.00", description: "صافي المستخلص" },
  ],
  total_debit: "456000.00",
  total_credit: "456000.00",
};

const JOURNAL_9008 = {
  id: 9008,
  number: "JV-9008",
  entry_date: "2026-12-27",
  status: "POSTED",
  description: "فاتورة زيارة MI-2026-0071 — هالة مصطفى",
  source_type: "visit_invoice",
  source_id: "501",
  source_label: "فاتورة زيارة",
  source_document_type: "",
  source_number: "MI-2026-0071",
  partner_name: "",
  lines: [
    { account_code: "1100", account_name: "العملاء — ذمم مدينة", debit: "1000.00", credit: "0", description: "حصة شركة التأمين" },
    { account_code: "1000", account_name: "النقدية بالصندوق", debit: "250.00", credit: "0", description: "حصة المريض" },
    { account_code: "4310", account_name: "إيرادات الخدمات الطبية", debit: "0", credit: "1250.00", description: "فاتورة زيارة" },
  ],
  total_debit: "1250.00",
  total_credit: "1250.00",
};

const JOURNAL_9009 = {
  id: 9009,
  number: "JV-9009",
  entry_date: "2026-12-18",
  status: "POSTED",
  description: "استلام شحنة SHP-2026-0007 — Ningbo Tools",
  source_type: "foreigntrade_shipment",
  source_id: "61",
  source_label: "شحنة استيراد",
  source_document_type: "",
  source_number: "SHP-2026-0007",
  partner_name: "Ningbo Tools Co.",
  lines: [
    { account_code: "1200", account_name: "المخزون", debit: "542000.00", credit: "0", description: "تكلفة واصلة" },
    { account_code: "2000", account_name: "الموردون — ذمم دائنة", debit: "0", credit: "542000.00", description: "قيمة الشحنة والتكاليف" },
  ],
  total_debit: "542000.00",
  total_credit: "542000.00",
};

const BILLINGS = [
  {
    id: 91,
    project: 3,
    project_name: "برج النيل — المرحلة الثانية",
    number: "PB-2026-012",
    display_number: "PB-2026-012",
    billing_date: "2026-12-24",
    retention_rate: 5,
    amount: 480000,
    retention_amount: 24000,
    net_amount: 456000,
    status: "APPROVED",
    journal_entry: 9007,
    lines: [],
  },
  {
    id: 92,
    project: 4,
    project_name: "توسعات مخزن طنطا",
    number: "PB-2026-013",
    display_number: "PB-2026-013",
    billing_date: "2026-12-27",
    retention_rate: 5,
    amount: 120000,
    retention_amount: 6000,
    net_amount: 114000,
    status: "DRAFT",
    journal_entry: null,
    lines: [],
  },
];

const MEDICAL_INVOICES = [
  {
    id: 501,
    branch: 1,
    visit: 71,
    visit_number: "V-2026-0071",
    patient_name: "هالة مصطفى",
    number: "MI-2026-0071",
    invoice_date: "2026-12-27",
    examination_fee: 300,
    total_amount: 1250,
    patient_share: 250,
    insurance_share: 1000,
    journal_entry: 9008,
    status: "POSTED",
    lines: [],
  },
  {
    id: 502,
    branch: 1,
    visit: 72,
    visit_number: "V-2026-0072",
    patient_name: "كريم سمير",
    number: "MI-2026-0072",
    invoice_date: "2026-12-27",
    examination_fee: 300,
    total_amount: 300,
    patient_share: 300,
    insurance_share: 0,
    journal_entry: null,
    status: "DRAFT",
    lines: [],
  },
];

const JOURNAL_9101 = {
  id: 9101,
  number: "JV-9101",
  entry_date: "2026-12-28",
  status: "POSTED",
  description: "بيع باقة 10 زيارات — هالة مصطفى",
  source_type: "patient_package",
  source_id: "31",
  source_label: "بيع باقة",
  source_document_type: "",
  source_number: "PKG-2026-0031",
  partner_name: "هالة مصطفى",
  lines: [
    { account_code: "1000", account_name: "الصندوق", debit: "1000.00", credit: "0", description: "تحصيل قيمة الباقة" },
    { account_code: "2145", account_name: "إيرادات مقدمة — باقات مرضى", debit: "0", credit: "1000.00", description: "التزام خدمة لم تُقدَّم" },
  ],
  total_debit: "1000.00",
  total_credit: "1000.00",
};

const JOURNAL_9102 = {
  id: 9102,
  number: "JV-9102",
  entry_date: "2026-12-28",
  status: "POSTED",
  description: "اعتراف بمتبقي باقة منتهية PKG-2026-0032 — كريم سمير",
  source_type: "patient_package_expiry",
  source_id: "32",
  source_label: "انتهاء باقة",
  source_document_type: "",
  source_number: "PKG-2026-0032",
  partner_name: "كريم سمير",
  lines: [
    { account_code: "2145", account_name: "إيرادات مقدمة — باقات مرضى", debit: "400.00", credit: "0", description: "إطفاء الالتزام" },
    { account_code: "4310", account_name: "إيرادات خدمات طبية", debit: "0", credit: "400.00", description: "اعتراف بالإيراد" },
  ],
  total_debit: "400.00",
  total_credit: "400.00",
};

const JOURNAL_9103 = {
  id: 9103,
  number: "JV-9103",
  entry_date: "2026-12-28",
  status: "POSTED",
  description: "تخصيص سلفة ADV-2026-0011 على فاتورة زيارة MI-2026-0071",
  source_type: "patient_advance_allocation",
  source_id: "18",
  source_label: "تخصيص سلفة مريض",
  source_document_type: "",
  source_number: "ADV-2026-0011",
  partner_name: "هالة مصطفى",
  lines: [
    { account_code: "2145", account_name: "إيرادات مقدمة — باقات مرضى", debit: "300.00", credit: "0", description: "إطفاء سلفة المريض" },
    { account_code: "1100", account_name: "العملاء — ذمم مدينة", debit: "0", credit: "300.00", description: "سداد ذمة الفاتورة" },
  ],
  total_debit: "300.00",
  total_credit: "300.00",
};

const JOURNAL_9104 = {
  id: 9104,
  number: "JV-9104",
  entry_date: "2026-09-01",
  status: "POSTED",
  description: "بيع باقة 10 زيارات — كريم سمير",
  source_type: "patient_package",
  source_id: "32",
  source_label: "بيع باقة",
  source_document_type: "",
  source_number: "PKG-2026-0032",
  partner_name: "كريم سمير",
  lines: [
    { account_code: "1000", account_name: "الصندوق", debit: "1000.00", credit: "0", description: "تحصيل قيمة الباقة" },
    { account_code: "2145", account_name: "إيرادات مقدمة — باقات مرضى", debit: "0", credit: "1000.00", description: "التزام خدمة لم تُقدَّم" },
  ],
  total_debit: "1000.00",
  total_credit: "1000.00",
};

const JOURNAL_9105 = {
  id: 9105,
  number: "JV-9105",
  entry_date: "2026-12-28",
  status: "POSTED",
  description: "فرق عملة محقق — تخصيص سلفة ADV-2026-0011 على فاتورة MI-2026-0071",
  source_type: "patient_advance_allocation_fx",
  source_id: "41",
  source_label: "فرق عملة تخصيص سلفة",
  source_document_type: "",
  source_number: "ADV-2026-0011",
  partner_name: "هالة مصطفى",
  lines: [
    { account_code: "1100", account_name: "العملاء — ذمم مدينة", debit: "25.00", credit: "0", description: "زيادة الذمة بفرق الصرف" },
    { account_code: "4710", account_name: "أرباح فروق عملة", debit: "0", credit: "25.00", description: "فرق محقق" },
  ],
  total_debit: "25.00",
  total_credit: "25.00",
};

const PATIENT_PACKAGES = [
  {
    id: 31,
    company: 1,
    branch: 1,
    patient: 7,
    patient_name: "هالة مصطفى",
    package: 3,
    package_name: "باقة 10 زيارات",
    number: "PKG-2026-0031",
    purchase_date: "2026-12-20",
    price: "1000.00",
    visits_included: 10,
    visits_used: 2,
    remaining_visits: 8,
    remaining_value: "800.00",
    consumed_value: "200.00",
    expires_on: "2027-03-20",
    treasury_account: 3,
    status: "ACTIVE",
    journal_entry: 9101,
    journal_number: "JV-9101",
    expiry_journal_entry: null,
    expiry_journal_number: null,
    notes: "",
    consumptions: [],
  },
  {
    id: 32,
    company: 1,
    branch: 1,
    patient: 8,
    patient_name: "كريم سمير",
    package: 3,
    package_name: "باقة 10 زيارات",
    number: "PKG-2026-0032",
    purchase_date: "2026-09-01",
    price: "1000.00",
    visits_included: 10,
    visits_used: 6,
    remaining_visits: 4,
    remaining_value: "400.00",
    consumed_value: "600.00",
    expires_on: "2026-12-01",
    treasury_account: 3,
    status: "EXPIRED",
    journal_entry: 9104,
    journal_number: "JV-9104",
    expiry_journal_entry: 9102,
    expiry_journal_number: "JV-9102",
    notes: "",
    consumptions: [],
  },
];

const MEDICAL_PACKAGES = [
  { id: 3, company: 1, name: "باقة 10 زيارات", visits_included: 10, price: "1000.00", validity_days: 90, is_active: true },
];

const PATIENT_ADVANCES = [
  {
    id: 18,
    company: 1,
    branch: 1,
    branch_name: "الفرع الرئيسي",
    patient: 7,
    patient_name: "هالة مصطفى",
    treasury_account: 3,
    treasury_account_name: "الصندوق",
    number: "ADV-2026-0011",
    advance_date: "2026-12-26",
    amount: "500.00",
    allocated_amount: "300.00",
    refunded_amount: "0.00",
    remaining_amount: "200.00",
    status: "PARTIALLY_ALLOCATED",
    notes: "",
    allocations: [
      {
        id: 41,
        advance: 18,
        invoice: 501,
        invoice_number: "MI-2026-0071",
        amount: "300.00",
        allocation_date: "2026-12-28",
        origin: "AUTO",
        journal_entry: 9103,
        journal_number: "JV-9103",
        fx_journal_entry: 9105,
        fx_journal_number: "JV-9105",
        reversed: false,
        notes: "",
      },
    ],
  },
];

const TRADE_SHIPMENTS = [
  {
    id: 61,
    branch: 1,
    number: "SHP-2026-0007",
    display_number: "SHP-2026-0007",
    direction: "IMPORT",
    direction_display: "استيراد",
    supplier: 4,
    supplier_name: "Ningbo Tools Co.",
    reference: "PO-1188",
    origin_country: "CN",
    arrival_port: "الإسكندرية",
    bill_of_lading_no: "BL-4471",
    shipping_date: "2026-11-20",
    arrival_date: "2026-12-18",
    exchange_rate: "50.500000",
    allocation_method: "VALUE",
    allocation_method_display: "بالقيمة",
    warehouse: 1,
    warehouse_name: "المخزن الرئيسي",
    status: "RECEIVED",
    status_display: "مستلمة",
    notes: "",
    goods_value: "480000.00",
    costs_total: "62000.00",
    landed_total: "542000.00",
    journal_entry: 9009,
  },
];

const PARTNERS = [
  {
    id: 21,
    name: "مؤسسة الدلتا للتجارة",
    opening_balance: 85000,
    credit_limit: 200000,
    payment_term: null,
    phone: "0100 000 0000",
    tax_number: "512-345-678",
    is_active: true,
  },
  {
    id: 22,
    name: "شركة النور للتوريدات",
    opening_balance: 0,
    credit_limit: 50000,
    payment_term: null,
    phone: "0111 111 1111",
    tax_number: "512-999-111",
    is_active: true,
  },
];

const JOURNAL_9010 = {
  id: 9010,
  number: "JV-9010",
  entry_date: "2026-12-27",
  status: "POSTED",
  description: "تعديل رصيد افتتاحي — مؤسسة الدلتا للتجارة",
  source_type: "customer_opening_adjustment",
  source_id: "21",
  source_label: "رصيد افتتاحي عميل",
  source_document_type: "",
  source_number: "",
  partner_name: "مؤسسة الدلتا للتجارة",
  lines: [
    { account_code: "1100", account_name: "العملاء — ذمم مدينة", debit: "85000.00", credit: "0", description: "رصيد افتتاحي" },
    { account_code: "3100", account_name: "رصيد افتتاحي", debit: "0", credit: "85000.00", description: "افتتاحي" },
  ],
  total_debit: "85000.00",
  total_credit: "85000.00",
};

const JOURNAL_9011 = {
  id: 9011,
  number: "JV-9011",
  entry_date: "2026-12-26",
  status: "POSTED",
  description: "إذن تسليم DN-2026-0031 — تكلفة بضاعة مسلَّمة",
  source_type: "delivery_note",
  source_id: "71",
  source_label: "إذن تسليم",
  source_document_type: "",
  source_number: "DN-2026-0031",
  partner_name: "مؤسسة الدلتا للتجارة",
  lines: [
    { account_code: "1210", account_name: "بضاعة مسلّمة لم تُفوتر", debit: "31200.00", credit: "0", description: "تكلفة التسليم" },
    { account_code: "1200", account_name: "المخزون", debit: "0", credit: "31200.00", description: "صرف مخزني" },
  ],
  total_debit: "31200.00",
  total_credit: "31200.00",
};

const DELIVERY_NOTES = [
  {
    id: 71,
    number: "DN-2026-0031",
    display_number: "DN-2026-0031",
    customer_name: "مؤسسة الدلتا للتجارة",
    branch_name: "الفرع الرئيسي",
    delivery_date: "2026-12-26",
    status: "POSTED",
    journal_entry: 9011,
    lines: [],
  },
  {
    id: 72,
    number: "DN-2026-0032",
    customer_name: "شركة النور للتوريدات",
    branch_name: "الفرع الرئيسي",
    delivery_date: "2026-12-27",
    status: "DRAFT",
    journal_entry: null,
    lines: [],
  },
];

const JOURNAL_9012 = {
  id: 9012,
  number: "JV-9012",
  entry_date: "2026-12-25",
  status: "POSTED",
  description: "تسوية مخزون ADJ-2026-0014 — جرد فعلي",
  source_type: "stock_adjustment",
  source_id: "81",
  source_label: "تسوية مخزون",
  source_document_type: "",
  source_number: "ADJ-2026-0014",
  partner_name: "",
  lines: [
    { account_code: "1200", account_name: "المخزون", debit: "1800.00", credit: "0", description: "زيادة جرد" },
    { account_code: "4200", account_name: "إيرادات أخرى", debit: "0", credit: "1800.00", description: "زيادة جرد" },
  ],
  total_debit: "1800.00",
  total_credit: "1800.00",
};

const STOCK_ADJUSTMENTS = [
  {
    id: 81,
    number: "ADJ-2026-0014",
    adjustment_date: "2026-12-25",
    branch_name: "الفرع الرئيسي",
    status: "POSTED",
    journal_entry: 9012,
    reason: "جرد فعلي",
    lines: [
      {
        id: 1,
        product: 1,
        product_name: "صنف أ",
        product_sku: "SKU-001",
        counted_quantity: "12.00",
        system_quantity: "10.00",
        difference: "2.00",
        unit_cost: "900.00",
        value: "1800.00",
      },
    ],
  },
  {
    id: 82,
    number: "ADJ-2026-0015",
    adjustment_date: "2026-12-27",
    branch_name: "الفرع الرئيسي",
    status: "DRAFT",
    journal_entry: null,
    reason: "تالف",
    lines: [],
  },
];

const JOURNAL_9013 = {
  id: 9013,
  number: "JV-9013",
  entry_date: "2026-12-24",
  status: "POSTED",
  description: "مرتجع شراء PR-2026-0008 — Ningbo Tools",
  source_type: "purchase_return",
  source_id: "31",
  source_label: "مرتجع شراء",
  source_document_type: "",
  source_number: "PR-2026-0008",
  partner_name: "Ningbo Tools Co.",
  lines: [
    { account_code: "2000", account_name: "الموردون — ذمم دائنة", debit: "18500.00", credit: "0", description: "خصم من المورد" },
    { account_code: "1200", account_name: "المخزون", debit: "0", credit: "18500.00", description: "رد أصناف للمخزن" },
  ],
  total_debit: "18500.00",
  total_credit: "18500.00",
};

const JOURNAL_9014 = {
  id: 9014,
  number: "JV-9014",
  entry_date: "2026-12-22",
  status: "POSTED",
  description: "تقييم NRV — صنف أ",
  source_type: "nrv_assessment",
  source_id: "41",
  source_label: "تقييم NRV",
  source_document_type: "",
  source_number: "",
  partner_name: "",
  lines: [
    { account_code: "5200", account_name: "فروقات جرد المخزون", debit: "4200.00", credit: "0", description: "هبوط قيمة" },
    { account_code: "1200", account_name: "المخزون", debit: "0", credit: "4200.00", description: "تخفيض NRV" },
  ],
  total_debit: "4200.00",
  total_credit: "4200.00",
};

const PURCHASE_RETURNS = [
  {
    id: 31,
    number: "PR-2026-0008",
    return_date: "2026-12-24",
    supplier_name: "Ningbo Tools Co.",
    total: 18500,
    status: "POSTED",
    journal_number: "JV-9013",
    journal_entry: 9013,
    lines: [],
  },
  {
    id: 32,
    number: "PR-2026-0009",
    return_date: "2026-12-27",
    supplier_name: "شركة النور للتوريدات",
    total: 3200,
    status: "DRAFT",
    journal_number: null,
    journal_entry: null,
    lines: [],
  },
];

const NRV_ASSESSMENTS = [
  {
    id: 41,
    product: 1,
    product_name: "صنف أ",
    number: "NRV-2026-0004",
    assessment_date: "2026-12-22",
    nrv_per_unit: "760.00",
    quantity: "150.00",
    book_value_before: "120000.00",
    book_value_after: "114000.00",
    adjustment_amount: "6000.00",
    status: "POSTED",
    journal_number: "JV-9014",
  },
];

const JOURNAL_9015 = {
  id: 9015,
  number: "JV-9015",
  entry_date: "2026-12-24",
  status: "POSTED",
  description: "تسوية جرد SC-2026-0006",
  source_type: "stock_adjustment",
  source_id: "83",
  source_label: "تسوية مخزون",
  source_document_type: "",
  source_number: "ADJ-2026-0016",
  partner_name: "",
  lines: [
    { account_code: "1200", account_name: "المخزون", debit: "0", credit: "2400.00", description: "عجز جرد" },
    { account_code: "5200", account_name: "فروقات جرد المخزون", debit: "2400.00", credit: "0", description: "عجز جرد" },
  ],
  total_debit: "2400.00",
  total_credit: "2400.00",
};

const JOURNAL_9020 = {
  id: 9020,
  number: "JV-9020",
  entry_date: "2026-12-22",
  status: "POSTED",
  description: "تخصيص دفعة مقدمة ADV-2026-0004 على فاتورة SI-2026-0142",
  source_type: "customer_advance_allocation",
  source_id: "17",
  source_label: "تخصيص دفعة مقدمة",
  source_document_type: "",
  source_number: "ADV-2026-0004",
  partner_name: "شركة النور",
  lines: [
    { account_code: "2140", account_name: "إيرادات مقدمة من العملاء", debit: "10000.00", credit: "0", description: "إطفاء الدفعة المقدمة" },
    { account_code: "1100", account_name: "العملاء — ذمم مدينة", debit: "0", credit: "10000.00", description: "سداد ذمة الفاتورة" },
  ],
  total_debit: "10000.00",
  total_credit: "10000.00",
};

const CUSTOMER_ADVANCES = [
  {
    id: 44,
    branch: 1,
    branch_name: "الفرع الرئيسي",
    customer: 12,
    customer_name: "شركة النور",
    treasury_account: 3,
    treasury_account_name: "الخزينة الرئيسية",
    ledger_account_code: "2140",
    ledger_account_name: "إيرادات مقدمة من العملاء",
    number: "ADV-2026-0004",
    advance_date: "2026-12-10",
    amount: "25000.00",
    tax_rate: "0.00",
    tax_amount: "0.00",
    recognized_amount: "0.00",
    allocated_amount: "10000.00",
    refunded_amount: "0.00",
    remaining_amount: "15000.00",
    status: "PARTIALLY_ALLOCATED",
    notes: "",
    allocations: [
      {
        id: 17,
        invoice: 142,
        invoice_number: "SI-2026-0142",
        amount: "10000.00",
        allocation_date: "2026-12-22",
        origin: "MANUAL",
        reversed: false,
        journal_entry: 9020,
        journal_number: "JV-9020",
        created_by: 5,
        created_by_name: "أحمد حسن",
        notes: "",
      },
    ],
    recognitions: [],
    refunds: [],
  },
];

const JOURNAL_9040 = {
  id: 9040,
  number: "JV-9040",
  entry_date: "2026-12-21",
  status: "POSTED",
  description: "دفعة لمقاول الباطن مؤسسة البناء الحديث — عقد SC-2026-0009",
  source_type: "treasury_transaction",
  source_id: "311",
  source_label: "حركة خزينة",
  source_document_type: "",
  source_number: "SCP-2026-0011",
  partner_name: "مؤسسة البناء الحديث",
  lines: [
    { account_code: "2000", account_name: "الموردون", debit: "60000.00", credit: "0", description: "سداد مستحق مقاول الباطن" },
    { account_code: "1010", account_name: "بنك", debit: "0", credit: "60000.00", description: "صرف من البنك" },
  ],
  total_debit: "60000.00",
  total_credit: "60000.00",
};

const SUB_PAYMENTS = [
  {
    id: 77,
    branch: 1,
    contract: 9,
    contract_number: "SC-2026-0009",
    subcontractor_name: "مؤسسة البناء الحديث",
    treasury_account: 4,
    number: "SCP-2026-0011",
    payment_date: "2026-12-21",
    amount: "60000.00",
    retention_held: "3000.00",
    certified_amount: "63000.00",
    status: "POSTED",
    journal_entry: 9040,
    journal_number: "JV-9040",
  },
];

const JOURNAL_9050 = {
  id: 9050,
  number: "JV-9050",
  entry_date: "2026-12-24",
  status: "POSTED",
  description: "إنجاز أمر شغل — صيانة مصعد البرج الشمالى",
  source_type: "service_wip_transfer",
  source_id: "77",
  source_label: "تحويل أعمال تحت التنفيذ",
  source_document_type: "",
  source_number: "SO-2026-0031",
  partner_name: "شركة النور",
  lines: [
    { account_code: "5000", account_name: "تكلفة الخدمات", debit: "1250.00", credit: "0", description: "تحويل تكلفة الخامات" },
    { account_code: "1240", account_name: "أعمال تحت التنفيذ", debit: "0", credit: "1250.00", description: "إقفال أعمال تحت التنفيذ" },
  ],
  total_debit: "1250.00",
  total_credit: "1250.00",
};

const JOURNAL_9052 = {
  id: 9052,
  number: "JV-9052",
  entry_date: "2026-12-25",
  status: "POSTED",
  description: "ردّ خامة من أمر شغل خدمة — صيانة مصعد البرج الشمالى",
  source_type: "service_material_return",
  source_id: "501",
  source_label: "ردّ خامة",
  source_document_type: "",
  source_number: "SO-2026-0031",
  partner_name: "شركة النور",
  lines: [
    { account_code: "1200", account_name: "المخزون", debit: "250.00", credit: "0", description: "إرجاع الكمية للمخزون" },
    { account_code: "5000", account_name: "تكلفة الخدمات", debit: "0", credit: "250.00", description: "تخفيض تكلفة الخدمة" },
  ],
  total_debit: "250.00",
  total_credit: "250.00",
};

const JOURNAL_9600 = {
  id: 9600,
  number: "JV-9600",
  entry_date: "2026-12-26",
  status: "POSTED",
  description: "نقل أصل بين فرعين: لابتوب Dell — MV-2026-0004",
  source_type: "asset_branch_transfer",
  source_id: "4",
  source_label: "نقل أصل",
  source_document_type: "",
  source_number: "MV-2026-0004",
  partner_name: "",
  lines: [
    { account_code: "1500", account_name: "الأصول الثابتة", debit: "18000.00", credit: "0", description: "الفرع المستقبِل" },
    { account_code: "1500", account_name: "الأصول الثابتة", debit: "0", credit: "18000.00", description: "الفرع المُسلِّم" },
  ],
  total_debit: "18000.00",
  total_credit: "18000.00",
};

const JOURNAL_9710 = {
  id: 9710,
  number: "JV-9710",
  entry_date: "2026-12-23",
  status: "POSTED",
  description: "صرف مواد لمشروع برج النيل — MI-2026-0042",
  source_type: "material_issue",
  source_id: "42",
  source_label: "صرف مواد",
  source_document_type: "",
  source_number: "MI-2026-0042",
  partner_name: "",
  lines: [
    { account_code: "6300", account_name: "تكلفة مشروعات", debit: "7500.00", credit: "0", description: "صرف مواد للمشروع" },
    { account_code: "1200", account_name: "المخزون", debit: "0", credit: "7500.00", description: "خروج من المخزن" },
  ],
  total_debit: "7500.00",
  total_credit: "7500.00",
};

const MATERIAL_ISSUES = [
  {
    id: 42,
    company: 1,
    branch: 1,
    project: 3,
    project_name: "برج النيل",
    product: 9,
    product_name: "أسمنت",
    warehouse: 2,
    warehouse_name: "مخزن الموقع",
    quantity: "50.000",
    unit_cost: "150.00",
    total_cost: "7500.00",
    issue_date: "2026-12-23",
    status: "POSTED",
    number: "MI-2026-0042",
    journal_entry: 9710,
    journal_number: "JV-9710",
    notes: "",
  },
];

const JOURNAL_9602 = {
  id: 9602,
  number: "JV-9602",
  entry_date: "2026-12-24",
  status: "POSTED",
  description: "فاقد مواد — مشروع برج النيل — ML-2026-0011",
  source_type: "material_loss",
  source_id: "11",
  source_label: "فاقد مواد",
  source_document_type: "",
  source_number: "ML-2026-0011",
  partner_name: "",
  lines: [
    { account_code: "6300", account_name: "تكلفة مشروعات", debit: "900.00", credit: "0", description: "تحميل الفاقد على المشروع" },
    { account_code: "1200", account_name: "المخزون", debit: "0", credit: "900.00", description: "خروج الفاقد من المخزن" },
  ],
  total_debit: "900.00",
  total_credit: "900.00",
};

const MATERIAL_LOSSES = [
  {
    id: 11,
    company: 1,
    branch: 1,
    project: 3,
    project_name: "برج النيل",
    product: 9,
    product_name: "حديد تسليح",
    warehouse: 2,
    warehouse_name: "مخزن الموقع",
    quantity: "6.000",
    unit_cost: "150.00",
    total_cost: "900.00",
    loss_date: "2026-12-24",
    reason: "تلف أثناء التخزين",
    status: "POSTED",
    number: "ML-2026-0011",
    journal_entry: 9602,
    journal_number: "JV-9602",
    notes: "",
  },
];

const ASSET_DEPRECIATIONS = [
  {
    id: 301,
    asset: 12,
    asset_code: "AST-0007",
    asset_name: "لابتوب Dell",
    component: null,
    component_code: null,
    period_date: "2026-12-01",
    amount: "1250.00",
    is_partial: false,
    journal_entry: 9601,
    journal_number: "JV-9601",
  },
  {
    id: 302,
    asset: 13,
    asset_code: "AST-0009",
    asset_name: "طابعة HP",
    component: null,
    component_code: null,
    period_date: "2026-12-01",
    amount: "300.00",
    is_partial: true,
    journal_entry: 9602,
    journal_number: "JV-9602",
  },
];

const JOURNAL_9601 = {
  id: 9601,
  number: "JV-9601",
  entry_date: "2026-12-31",
  status: "POSTED",
  description: "إهلاك شهر ديسمبر ٢٠٢٦ — AST-0007",
  source_type: "asset_depreciation",
  source_id: "301",
  source_label: "إهلاك",
  source_document_type: "",
  source_number: "DEP-2026-12",
  partner_name: "",
  lines: [
    { account_code: "5500", account_name: "مصروف إهلاك", debit: "1250.00", credit: "0", description: "قسط الشهر" },
    { account_code: "1590", account_name: "مجمع إهلاك الأصول", debit: "0", credit: "1250.00", description: "مجمع الإهلاك" },
  ],
  total_debit: "1250.00",
  total_credit: "1250.00",
};

const ASSET_MOVEMENTS = [
  {
    id: 4,
    asset: 12,
    asset_code: "AST-0007",
    asset_name: "لابتوب Dell",
    document_number: "MV-2026-0004",
    movement_date: "2026-12-26",
    from_branch: 1,
    from_branch_name: "الفرع الرئيسي",
    to_branch: 2,
    to_branch_name: "فرع طنطا",
    from_custodian: "سامى فؤاد",
    to_custodian: "منى سالم",
    from_location: "الدور الثانى",
    to_location: "المكتب",
    reason: "نقل فريق",
    notes: "",
    status: "COMPLETED",
    status_label: "منفذة",
    journal_entry: 9600,
    journal_number: "JV-9600",
  },
];

const SERVICE_ORDERS = [
  {
    id: 77,
    branch: 1,
    branch_name: "الفرع الرئيسي",
    contract: 5,
    contract_title: "عقد صيانة سنوى",
    contract_billing_mode: "PERIOD",
    customer: 12,
    customer_name: "شركة النور",
    technician: 3,
    technician_name: "سامى فؤاد",
    title: "صيانة مصعد البرج الشمالى",
    description: "",
    status: "DONE",
    status_display: "منفذ",
    priority: "NORMAL",
    priority_display: "عادي",
    amount: "3000.00",
    hourly_rate: "0.00",
    tax_rate: "0.00",
    order_date: "2026-12-20",
    scheduled_date: "2026-12-24",
    actual_hours: "3.000",
    completed_date: "2026-12-24",
    checklist: [],
    completion_notes: "",
    journal_entry: 9050,
    journal_number: "JV-9050",
    materials: [
      {
        id: 501,
        order: 77,
        product: 9,
        product_name: "زيت هيدروليك",
        quantity: "5.000",
        unit_price: "0.00",
        consumed: true,
        serial_numbers: [],
        batch: null,
        location: null,
        total_cost: "1250.00",
        journal_entry: 9051,
        journal_number: "JV-9051",
        return_journal_entry: 9052,
        return_journal_number: "JV-9052",
      },
    ],
    materials_cost: "1250.00",
    materials_charge: "0.00",
    service_charge: "3000.00",
    billable_amount: "3000.00",
  },
];

const INVOICES = [
  {
    id: 142,
    number: "SI-2026-0142",
    branch: 1,
    branch_name: "الفرع الرئيسي",
    customer: 12,
    customer_name: "شركة النور",
    invoice_date: "2026-12-22",
    due_date: "2027-01-21",
    status: "POSTED",
    payment_status: "unpaid",
    payment_method: "cash",
    subtotal: "200.00",
    discount_total: "30.00",
    tax_amount: "0.00",
    total: "170.00",
    paid_amount: "0.00",
    remaining_amount: "170.00",
    journal_entry: 9031,
    journal_number: "JV-9031",
    lines: [
      {
        id: 1,
        product: 8,
        product_name: "صنف أ",
        quantity: "2.000",
        unit_price: "100.00",
        discount_amount: "30.00",
        line_total: "170.00",
      },
    ],
  },
];

const STOCK_COUNTS = [
  {
    id: 61,
    branch: 1,
    branch_name: "الفرع الرئيسي",
    number: "SC-2026-0006",
    count_date: "2026-12-24",
    status: "APPROVED",
    adjustment: 83,
    adjustment_number: "ADJ-2026-0016",
    adjustment_status: "POSTED",
    adjustment_journal_entry: 9015,
    lines: [{ id: 1 }, { id: 2 }],
  },
  {
    id: 62,
    branch: 1,
    branch_name: "الفرع الرئيسي",
    number: "SC-2026-0007",
    count_date: "2026-12-27",
    status: "COUNTING",
    adjustment: null,
    adjustment_number: null,
    adjustment_status: null,
    adjustment_journal_entry: null,
    lines: [{ id: 3 }],
  },
];

const GOODS_RECEIPTS = [
  {
    id: 91,
    branch: 1,
    branch_name: "الفرع الرئيسي",
    supplier: 4,
    supplier_name: "Ningbo Tools Co.",
    purchase_order: 7,
    purchase_order_number: "PO-1188",
    number: "GRN-2026-0021",
    receipt_date: "2026-12-23",
    received_by_name: "سامي فؤاد",
    status: "POSTED",
    journal_entry: 9009,
    journal_number: "JV-9009",
    // القيمة محسوبة على الخادم (Σ الكمية المستلمة × تكلفة الوحدة) — نفس
    // الرقم اللى القيد اتحسب عليه، والشاشة بتقراه مش بتجمعه.
    value: "542000.00",
    lines: [{ id: 1, product_name: "صنف أ", quantity: "12", received_quantity: "542", unit_cost: "1000.00" }],
  },
];

const realFetch = window.fetch.bind(window);
window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  if (!url.includes("/api/")) return realFetch(input, init);
  if (url.includes("/auth/me/")) return json(USER);
  if (url.includes("/permissions/me/")) return json({ roles: ["admin"], permissions: PERMS, company_permissions: PERMS });
  if (url.includes("/cheques/cheques/due/")) return json({ received: [], issued: [] });
  if (url.includes("/cheques/cheques/")) return json(CHEQUES);
  if (url.includes("/accounting/journals/9001/")) return json(JOURNAL_9001);
  if (url.includes("/accounting/journals/9002/")) return json(JOURNAL_9002);
  if (url.includes("/accounting/journals/9003/")) return json(JOURNAL_9003);
  if (url.includes("/accounting/journals/9004/")) return json(JOURNAL_9004);
  if (url.includes("/accounting/journals/9005/")) return json(JOURNAL_9005);
  if (url.includes("/accounting/journals/9007/")) return json(JOURNAL_9007);
  if (url.includes("/accounting/journals/9008/")) return json(JOURNAL_9008);
  if (url.includes("/accounting/journals/9009/")) return json(JOURNAL_9009);
  if (url.includes("/accounting/journals/9011/")) return json(JOURNAL_9011);
  if (url.includes("/accounting/journals/9012/")) return json(JOURNAL_9012);
  if (url.includes("source_type=warehouse_transfer")) return json([JOURNAL_9006]);
  if (url.includes("/accounting/journals/9013/")) return json(JOURNAL_9013);
  if (url.includes("/accounting/journals/9014/")) return json(JOURNAL_9014);
  if (url.includes("source_type=customer_opening")) return json([JOURNAL_9010]);
  if (url.includes("/accounting/accounts/")) return json([]);
  if (url.includes("/treasury/transactions/negative-weekly/")) return json({ count: 0, rows: [] });
  if (url.includes("/treasury/transactions/")) return json(TRANSACTIONS);
  if (url.includes("/treasury/transfers/")) return json([]);
  if (url.includes("/treasury/fx-transactions/")) return json([]);
  if (url.includes("/treasury/accounts/transfer-destinations/")) return json([]);
  if (url.includes("/treasury/accounts/unlinked/")) return json([]);
  if (url.includes("/treasury/accounts/"))
    return json([
      { id: 3, name: "الخزينة الرئيسية", kind: "CASH", current_balance: "82000.00", account: 1000, currency_code: "EGP" },
      { id: 4, name: "بنك مصر — جاري", kind: "BANK", current_balance: "154000.00", account: 1010, currency_code: "EGP" },
    ]);
  if (url.includes("/hr/eos-settlements/")) return json(SETTLEMENTS);
  if (url.includes("/custody/custodies/")) return json(CUSTODIES);
  if (url.includes("/accruals/accruals/")) return json(ACCRUALS);
  if (url.includes("/warehouses/transfers/")) return json(WAREHOUSE_TRANSFERS);
  if (url.includes("/warehouses/")) return json([]);
  if (url.includes("/tax/vat-returns/")) return json(VAT_RETURNS);
  if (url.includes("/core/branches/")) return json([]);
  if (url.includes("/purchasing/returns/")) return json(PURCHASE_RETURNS);
  if (/\/purchasing\/goods-receipts\/\d+/.test(url)) return json(GOODS_RECEIPTS[0]);
  if (url.includes("/purchasing/goods-receipts")) return json(GOODS_RECEIPTS);
  if (url.includes("/retail/stock-counts/")) return json(STOCK_COUNTS);
  if (/\/retail\/customer-advances\/\d+/.test(url)) return json(CUSTOMER_ADVANCES[0]);
  if (url.includes("/retail/customer-advances")) return json(CUSTOMER_ADVANCES);
  if (/\/retail\/invoices\/\d+/.test(url)) return json(INVOICES[0]);
  if (url.includes("/retail/invoices")) return json(INVOICES);
  if (/\/services\/orders\/\d+/.test(url)) return json(SERVICE_ORDERS[0]);
  if (url.includes("/services/orders")) return json(SERVICE_ORDERS);
  if (url.includes("/assets/movements")) return json(ASSET_MOVEMENTS);
  if (url.includes("/assets/depreciations")) return json(ASSET_DEPRECIATIONS);
  if (/\/services\/orders\/\d+/.test(url)) return json(SERVICE_ORDERS[0]);
  if (url.includes("/accounting/journals/9050/")) return json(JOURNAL_9050);
  if (url.includes("/accounting/journals/9052/")) return json(JOURNAL_9052);

  if (url.includes("/accounting/journals/9601/")) return json(JOURNAL_9601);
  if (url.includes("/accounting/journals/9602/")) return json(JOURNAL_9602);
  if (url.includes("/contracting/material-issues")) return json(MATERIAL_ISSUES);
  if (url.includes("/contracting/material-losses")) return json(MATERIAL_LOSSES);
  if (url.includes("/accounting/journals/9710/")) return json(JOURNAL_9710);
  if (url.includes("/accounting/journals/9600/")) return json(JOURNAL_9600);
  if (url.includes("/contracting/subcontractor-payments")) return json(SUB_PAYMENTS);
  if (url.includes("/accounting/journals/9040/")) return json(JOURNAL_9040);
  if (url.includes("/accounting/journals/9020/")) return json(JOURNAL_9020);
  if (url.includes("/accounting/journals/9015/")) return json(JOURNAL_9015);
  if (url.includes("/retail/nrv-assessments/")) return json(NRV_ASSESSMENTS);

  if (url.includes("/retail/delivery-notes/")) return json(DELIVERY_NOTES);
  if (url.includes("/retail/adjustments/")) return json(STOCK_ADJUSTMENTS);
  if (url.includes("/retail/orders/")) return json([]);
  if (url.includes("/retail/batches/")) return json([]);
  if (url.includes("/warehouses/warehouses/")) return json([]);
  if (url.includes("/partners/customers/")) return json(PARTNERS);
  if (url.includes("/partners/suppliers/")) return json([]);
  if (url.includes("/contracting/billings/")) return json(BILLINGS);
  if (url.includes("/contracting/invoice-adjustment-items/")) return json([]);
  if (url.includes("/medical/patient-packages/")) return json(PATIENT_PACKAGES);
  if (url.includes("/medical/patient-advances/")) return json(PATIENT_ADVANCES);
  if (url.includes("/medical/packages/")) return json(MEDICAL_PACKAGES);
  if (url.includes("/accounting/journals/9101/")) return json(JOURNAL_9101);
  if (url.includes("/accounting/journals/9102/")) return json(JOURNAL_9102);
  if (url.includes("/accounting/journals/9103/")) return json(JOURNAL_9103);
  if (url.includes("/accounting/journals/9104/")) return json(JOURNAL_9104);
  if (url.includes("/accounting/journals/9105/")) return json(JOURNAL_9105);
  if (url.includes("/medical/visit-invoices/")) return json(MEDICAL_INVOICES);
  if (url.includes("/foreigntrade/shipments/")) return json(TRADE_SHIPMENTS);
  if (url.includes("/treasury/")) return json([]);
  if (url.includes("/core/companies/1/"))
    return json({ id: 1, name: "شركة النيل للنقل", post_dated_cheques_enabled: true, currency: 1 });
  return json([]);
};

localStorage.setItem("erp_token", "preview-token");
localStorage.setItem("erp_user", JSON.stringify(USER));

const screen = new URLSearchParams(window.location.search).get("screen") ?? "cheques";
const PATHS: Record<string, string> = {
  cheques: "/cheques",
  treasury: "/treasury/movements",
  eos: "/hr/end-of-service",
  custody: "/custody",
  accruals: "/accruals",
  warehouse: "/warehouses/transfers",
  vat: "/tax/vat-return",
  billing: "/contracting/billings",
  medical: "/medical/invoices",
  patientpackages: "/medical/patient-packages",
  patientadvances: "/medical/patient-advances",
  shipment: "/foreigntrade/shipments",
  partners: "/partners",
  delivery: "/retail/delivery-notes",
  adjustment: "/retail/adjustments",
  returns: "/purchasing/returns",
  nrv: "/retail/nrv-assessments",
  stockcount: "/retail/stock-counts",
  customeradvances: "/retail/customer-advances",
  invoices: "/retail/invoices",
  subpayments: "/contracting/sub-payments",
  goodsreceipt: "/purchasing/goods-receipts",
  serviceorders: "/services/orders",
  materialissues: "/contracting/material-issues",
  materiallosses: "/contracting/material-losses",
  assettransfers: "/assets/transfers",
  depreciation: "/assets/depreciation",
};
const path = PATHS[screen] ?? "/cheques";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <PermissionsProvider>
          <div dir="rtl" style={{ padding: "1rem", maxWidth: "1360px", margin: "0 auto" }}>
            <div>
              <main className="content">
                <Routes>
                  <Route path="/cheques" element={<ChequesPage />} />
                  <Route path="/treasury" element={<TreasuryPage />} />
                  <Route path="/treasury/movements" element={<TreasuryPage />} />
                  <Route path="/hr/end-of-service" element={<EndOfServicePage />} />
                  <Route path="/custody" element={<CustodyPage />} />
                  <Route path="/accruals" element={<AccrualsPage />} />
                  <Route path="/warehouses/transfers" element={<WarehouseTransfersPage />} />
                  <Route path="/tax/vat-return" element={<VatReturnPage />} />
                  <Route path="/contracting/billings" element={<BillingsPage />} />
                  <Route path="/medical/invoices" element={<MedicalInvoicesPage />} />
                  <Route path="/medical/patient-packages" element={<PatientPackagesPage />} />
                  <Route path="/medical/patient-advances" element={<PatientAdvancesPage />} />
                  <Route path="/foreigntrade/shipments" element={<TradeShipmentsPage />} />
                  <Route path="/partners" element={<PartnersPage />} />
                  <Route path="/retail/delivery-notes" element={<DeliveryNotesPage />} />
                  <Route path="/retail/adjustments" element={<AdjustmentsPage />} />
                  <Route path="/purchasing/returns" element={<PurchaseReturnsPage />} />
                  <Route path="/retail/nrv-assessments" element={<InventoryNrvPage />} />
                  <Route path="/retail/stock-counts" element={<StockCountsPage />} />
                  <Route path="/purchasing/goods-receipts" element={<GoodsReceiptsPage />} />
                  <Route path="/retail/customer-advances" element={<CustomerAdvancesPage />} />
                  <Route path="/retail/invoices" element={<InvoicesPage />} />
                  <Route path="/services/orders" element={<ServiceOrdersPage />} />
                  <Route path="/contracting/material-issues" element={<MaterialIssuesPage />} />
                  <Route path="/contracting/material-losses" element={<MaterialLossesPage />} />
                  <Route path="/assets/transfers" element={<AssetTransfersPage />} />
                  <Route path="/assets/depreciation" element={<AssetDepreciationPage />} />
                  <Route path="/contracting/sub-payments" element={<SubPaymentsPage />} />
                </Routes>
              </main>
            </div>
          </div>
        </PermissionsProvider>
      </AuthProvider>
    </MemoryRouter>
  </StrictMode>,
);
