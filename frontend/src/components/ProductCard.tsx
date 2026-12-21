import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiImageObjectUrl } from "../api";

/** صورة الصنف المصغرة — أو أول حرف من اسمه إن لم تُرفع صورة.
 *  الصورة تُجلب بترويسات المصادقة (رابط كائن) لأن <img> المباشر
 *  لا يحمل التوكن. التخزين المؤقت على مستوى الجلسة حتى لا يُطلب
 *  نفس الصنف في كل سطر. */
const cache = new Map<number, Promise<string | null>>();

function loadImage(productId: number): Promise<string | null> {
  let pending = cache.get(productId);
  if (!pending) {
    pending = apiImageObjectUrl(`/retail/products/${productId}/image/`).catch(() => null);
    cache.set(productId, pending);
  }
  return pending;
}

export function ProductThumb({
  productId,
  name,
  hasImage,
  large,
}: {
  productId?: number | null;
  name?: string | null;
  hasImage?: boolean;
  large?: boolean;
}) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    if (productId && hasImage) {
      void loadImage(productId).then((loaded) => {
        if (!cancelled) setUrl(loaded);
      });
    } else {
      setUrl(null);
    }
    return () => {
      cancelled = true;
    };
  }, [productId, hasImage]);
  return (
    <span className={`product-thumb${large ? " product-thumb--lg" : ""}`} aria-hidden="true">
      {url ? <img src={url} alt="" /> : (name ?? "؟").trim().charAt(0) || "؟"}
    </span>
  );
}

/** اسم الصنف رابطًا يفتح كارت الصنف الواحد — يُستخدم أينما ظهر منتج. */
export function ProductCardLink({
  productId,
  name,
}: {
  productId?: number | null;
  name?: string | null;
}) {
  if (!productId) return <>{name ?? "—"}</>;
  return (
    <Link className="product-card-link" to={`/retail/products/${productId}/card`} title="فتح كارت الصنف">
      {name ?? `#${productId}`}
    </Link>
  );
}
