export type SaleStatus = "completed" | "cancelled" | "voided" | "refunded";

export type MovementType =
  | "opening_stock"
  | "sale"
  | "purchase"
  | "return"
  | "damage"
  | "adjustment";

export type Product = {
  id: string;
  business_id: string;
  supplier_id: string | null;
  sku: string;
  name: string;
  category: string | null;
  unit: string;
  cost_price: string | null;
  selling_price: string | null;
  is_active: boolean;
  /** Optional future backend fields; never mocked when absent. */
  available_stock?: string | number | null;
  current_stock?: string | number | null;
};

export type SaleItem = {
  id: string;
  sale_id: string;
  product_id: string;
  product_sku: string | null;
  product_name: string | null;
  quantity: string;
  unit_price: string;
  line_total: string;
  created_at: string;
};

export type InventoryMovement = {
  id: string;
  business_id: string;
  store_id: string;
  product_id: string;
  movement_type: MovementType;
  quantity: string;
  reference: string | null;
  reference_type: string | null;
  reference_id: string | null;
  notes: string | null;
  created_at: string;
};

export type Sale = {
  id: string;
  business_id: string;
  store_id: string;
  invoice_number: string | null;
  receipt_number: string | null;
  subtotal: string;
  discount: string;
  tax: string;
  total_amount: string;
  status: SaleStatus;
  sold_at: string;
  cancelled_at: string | null;
  cancel_reason: string | null;
  created_at: string;
  items: SaleItem[];
};

export type SaleDetail = Sale & {
  movements: InventoryMovement[];
};

export type SaleListResponse = {
  items: Sale[];
  total: number;
  skip: number;
  limit: number;
};

export type SaleCreateItemPayload = {
  product_id: string;
  quantity: string;
  unit_price?: string;
};

export type SaleCreatePayload = {
  invoice_number?: string;
  discount: string;
  tax: string;
  items: SaleCreateItemPayload[];
};

export type BusinessAccessInfo = {
  user_id: string;
  business_id: string;
  role: string;
};

export type CartLine = {
  lineId: string;
  product: Product;
  quantity: string;
  unitPrice: string;
};

/**
 * Parse a decimal string/number strictly into integer hundredths (cents/paise)
 * to avoid floating-point drift in UI previews. Backend always remains authoritative.
 */
export function parseToMinorUnits(raw: string | number | null | undefined): bigint | null {
  if (raw === null || raw === undefined) return null;
  const text = String(raw).trim();
  if (!text) return null;
  const match = text.match(/^(-)?(\d+)(?:\.(\d{1,2}))?$/);
  if (!match) return null;
  const sign = match[1] === "-" ? BigInt(-1) : BigInt(1);
  const whole = BigInt(match[2]);
  const frac = (match[3] ?? "").padEnd(2, "0");
  return sign * (whole * BigInt(100) + BigInt(frac));
}

export function formatMinorUnits(minor: bigint): string {
  const negative = minor < BigInt(0);
  const abs = negative ? -minor : minor;
  const whole = abs / BigInt(100);
  const frac = String(abs % BigInt(100)).padStart(2, "0");
  return `${negative ? "-" : ""}${whole.toString()}.${frac}`;
}

/**
 * Multiply two quantities/prices already represented in minor units (1e-2 each)
 * and round half-up back to minor units (1e-2).
 */
export function multiplyMinorUnits(a: bigint, b: bigint): bigint {
  const product = a * b;
  const sign = product < BigInt(0) ? BigInt(-1) : BigInt(1);
  const abs = product < BigInt(0) ? -product : product;
  return sign * ((abs + BigInt(50)) / BigInt(100));
}

export function formatCurrency(raw: string | number | bigint | null | undefined): string {
  let minor: bigint | null = null;
  if (typeof raw === "bigint") {
    minor = raw;
  } else {
    minor = parseToMinorUnits(raw);
  }
  if (minor === null) return "₹0.00";
  const negative = minor < BigInt(0);
  const abs = negative ? -minor : minor;
  const whole = abs / BigInt(100);
  const frac = String(abs % BigInt(100)).padStart(2, "0");
  const formattedWhole = whole.toLocaleString("en-IN");
  return `${negative ? "-" : ""}₹${formattedWhole}.${frac}`;
}

export function formatDecimalValue(raw: string | number | null | undefined): string {
  const minor = parseToMinorUnits(raw);
  if (minor === null) return "0";
  const str = formatMinorUnits(minor);
  return str.endsWith(".00") ? str.slice(0, -3) : str;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function toLocalDateParam(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function getProductStockValue(product: Product): bigint | null {
  const raw = product.available_stock ?? product.current_stock ?? null;
  return parseToMinorUnits(raw);
}

export function isValidDecimalInput(value: string, allowEmpty = false): boolean {
  const trimmed = value.trim();
  if (!trimmed) return allowEmpty;
  return /^\d+(?:\.\d{1,2})?$/.test(trimmed);
}

export function generateIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `sale-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
}
