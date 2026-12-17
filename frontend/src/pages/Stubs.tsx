import { companyIdOf } from "../api";
import { useAuth } from "../auth";
import { CrudPage, type FieldDef } from "../components/ui";

function Stub({
  title,
  endpoint,
  fields,
  createPerm,
  editPerm,
  deletePerm,
  requireAllBranches,
}: {
  title: string;
  endpoint: string;
  fields: FieldDef[];
  createPerm: string;
  editPerm: string;
  deletePerm: string;
  requireAllBranches?: boolean;
}) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  if (!companyId) return null;
  return (
    <CrudPage
      title={title}
      endpoint={endpoint}
      fields={fields}
      companyId={companyId}
      createPerm={createPerm}
      editPerm={editPerm}
      deletePerm={deletePerm}
      requireAllBranches={requireAllBranches}
    />
  );
}

const STATUS_OPTIONS = [
  { value: "DRAFT", label: "مسودة" },
  { value: "ACTIVE", label: "نشط" },
  { value: "COMPLETED", label: "مكتمل" },
  { value: "CANCELLED", label: "ملغي" },
];

// حالات الشحنة في الخادم: PENDING/IN_TRANSIT/DELIVERED/CANCELLED —
// كانت القائمة تعرض حالات أوامر (IN_PROGRESS/DONE) فيرفضها الخادم دائمًا.
const SHIPMENT_STATUS = [
  { value: "PENDING", label: "قيد الانتظار" },
  { value: "IN_TRANSIT", label: "في الطريق" },
  { value: "DELIVERED", label: "تم التسليم" },
  { value: "CANCELLED", label: "ملغاة" },
];

// حالات الرحلة في الخادم: PLANNED…COMPLETED — لا PENDING/IN_PROGRESS/DONE.
const TRIP_STATUS = [
  { value: "PLANNED", label: "مخططة" },
  { value: "IN_PROGRESS", label: "جارية" },
  { value: "COMPLETED", label: "مكتملة" },
  { value: "CANCELLED", label: "ملغاة" },
];

// ---------- Logistics ----------
export function VehiclesPage() {
  return (
    <Stub
      title="المركبات"
      endpoint="/logistics/vehicles/"
      createPerm="logistics:create"
      editPerm="logistics:edit"
      deletePerm="logistics:delete"
      fields={[
        { key: "plate_number", label: "رقم اللوحة", type: "text", required: true },
        { key: "model", label: "الموديل", type: "text" },
        { key: "driver_name", label: "اسم السائق", type: "text" },
        { key: "status", label: "الحالة", type: "select", options: STATUS_OPTIONS },
      ]}
    />
  );
}

export function ShipmentsPage() {
  return (
    <Stub
      title="الشحنات"
      endpoint="/logistics/shipments/"
      createPerm="logistics:create"
      editPerm="logistics:edit"
      deletePerm="logistics:delete"
      fields={[
        { key: "customer", label: "العميل", type: "select", optionsEndpoint: "/partners/customers/?company=0" },
        { key: "origin", label: "من", type: "text" },
        { key: "destination", label: "إلى", type: "text" },
        { key: "shipment_date", label: "تاريخ الشحنة", type: "date" },
        { key: "weight", label: "الوزن (كجم)", type: "number" },
        { key: "status", label: "الحالة", type: "select", options: SHIPMENT_STATUS },
      ]}
    />
  );
}

export function TripsPage() {
  return (
    <Stub
      title="الرحلات"
      endpoint="/logistics/trips/"
      createPerm="logistics:create"
      editPerm="logistics:edit"
      deletePerm="logistics:delete"
      fields={[
        { key: "vehicle", label: "المركبة", type: "select", optionsEndpoint: "/logistics/vehicles/?company=0", optionLabelKey: "plate_number" },
        { key: "driver_name", label: "اسم السائق", type: "text" },
        { key: "origin", label: "من", type: "text" },
        { key: "destination", label: "إلى", type: "text" },
        { key: "trip_date", label: "تاريخ الرحلة", type: "date" },
        { key: "status", label: "الحالة", type: "select", options: TRIP_STATUS },
      ]}
    />
  );
}

// ---------- Contracting ----------
export function ContractingProjectsPage() {
  return (
    <Stub
      title="مشاريع المقاولات"
      endpoint="/contracting/projects/"
      createPerm="contracting:create"
      editPerm="contracting:edit"
      deletePerm="contracting:delete"
      fields={[
        { key: "name", label: "اسم المشروع", type: "text", required: true },
        { key: "client", label: "العميل", type: "select", optionsEndpoint: "/partners/customers/?company=0" },
        { key: "location", label: "الموقع", type: "text" },
        { key: "start_date", label: "تاريخ البدء", type: "date" },
        { key: "end_date", label: "تاريخ الانتهاء", type: "date" },
        { key: "budget", label: "الميزانية", type: "number" },
        { key: "status", label: "الحالة", type: "select", options: STATUS_OPTIONS },
      ]}
    />
  );
}

export function ContractingContractsPage() {
  return (
    <Stub
      title="عقود المقاولات"
      endpoint="/contracting/contracts/"
      createPerm="contracting:create"
      editPerm="contracting:edit"
      deletePerm="contracting:delete"
      fields={[
        { key: "project", label: "المشروع", type: "select", optionsEndpoint: "/contracting/projects/?company=0", required: true },
        { key: "number", label: "رقم العقد", type: "text" },
        { key: "title", label: "عنوان العقد", type: "text", required: true },
        { key: "amount", label: "قيمة العقد", type: "number" },
        { key: "start_date", label: "تاريخ البدء", type: "date" },
        { key: "end_date", label: "تاريخ الانتهاء", type: "date" },
        { key: "status", label: "الحالة", type: "select", options: STATUS_OPTIONS },
      ]}
    />
  );
}

export function BoqItemsPage() {
  return (
    <Stub
      title="بنود المقايسة (BOQ)"
      endpoint="/contracting/boq-items/"
      createPerm="contracting:create"
      editPerm="contracting:edit"
      deletePerm="contracting:delete"
      fields={[
        { key: "project", label: "المشروع", type: "select", optionsEndpoint: "/contracting/projects/?company=0", required: true },
        { key: "code", label: "الكود", type: "text" },
        { key: "description", label: "الوصف", type: "text", required: true },
        { key: "unit", label: "الوحدة", type: "text" },
        { key: "quantity", label: "الكمية", type: "number" },
        { key: "unit_price", label: "سعر الوحدة", type: "number" },
        { key: "total", label: "الإجمالي", type: "number" },
      ]}
    />
  );
}

export function SubcontractorsPage() {
  return (
    <Stub
      title="مقاولو الباطن"
      endpoint="/contracting/subcontractors/"
      createPerm="contracting:create"
      editPerm="contracting:edit"
      deletePerm="contracting:delete"
      fields={[
        { key: "name", label: "الاسم", type: "text", required: true },
        { key: "phone", label: "الهاتف", type: "text" },
        { key: "specialty", label: "التخصص", type: "text" },
        { key: "tax_number", label: "الرقم الضريبي", type: "text" },
        {
          key: "is_active",
          label: "نشط",
          type: "select",
          options: [
            { value: "true", label: "نعم" },
            { value: "false", label: "لا" },
          ],
        },
      ]}
    />
  );
}

export function BillingsPage() {
  return (
    <Stub
      title="المستخلصات"
      endpoint="/contracting/billings/"
      createPerm="contracting:create"
      editPerm="contracting:edit"
      deletePerm="contracting:delete"
      fields={[
        { key: "project", label: "المشروع", type: "select", optionsEndpoint: "/contracting/projects/?company=0", required: true },
        { key: "contract", label: "العقد", type: "select", optionsEndpoint: "/contracting/contracts/?company=0", optionLabelKey: "title" },
        { key: "number", label: "رقم المستخلص", type: "text" },
        { key: "billing_date", label: "تاريخ المستخلص", type: "date" },
        { key: "amount", label: "المبلغ", type: "number", required: true },
        { key: "status", label: "الحالة", type: "select", options: STATUS_OPTIONS },
      ]}
    />
  );
}

// ---------- Restaurant (example module) ----------
const RESTAURANT_ORDER_STATUS = [
  { value: "PENDING", label: "قيد الانتظار" },
  { value: "PREPARING", label: "قيد التحضير" },
  { value: "SERVED", label: "تم التقديم" },
  { value: "PAID", label: "مدفوع" },
  { value: "PARTIALLY_RETURNED", label: "مرتجع جزئي" },
  { value: "RETURNED", label: "مرتجع" },
  { value: "CANCELLED", label: "ملغي" },
];

export function MenuItemsPage() {
  return (
    <Stub
      title="قائمة الطعام"
      endpoint="/restaurant/menu-items/"
      createPerm="restaurant:create"
      editPerm="restaurant:edit"
      deletePerm="restaurant:delete"
      requireAllBranches
      fields={[
        { key: "name", label: "اسم الصنف", type: "text", required: true },
        { key: "category", label: "الفئة", type: "text" },
        { key: "price", label: "السعر", type: "number", required: true },
        {
          key: "is_available",
          label: "متاح",
          type: "select",
          options: [
            { value: "true", label: "نعم" },
            { value: "false", label: "لا" },
          ],
        },
      ]}
    />
  );
}

export function RestaurantOrdersPage() {
  return (
    <Stub
      title="طلبات الطاولات"
      endpoint="/restaurant/orders/"
      createPerm="restaurant:create"
      editPerm="restaurant:edit"
      deletePerm="restaurant:delete"
      fields={[
        { key: "table_number", label: "رقم الطاولة", type: "number", required: true },
        { key: "status", label: "الحالة", type: "select", options: RESTAURANT_ORDER_STATUS },
        { key: "total_amount", label: "الإجمالي", type: "number" },
        { key: "notes", label: "ملاحظات", type: "textarea" },
      ]}
    />
  );
}
