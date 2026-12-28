import { createClient } from "@/lib/supabase/client";
import type {
  BusinessAccessInfo,
  Product,
  SaleCreatePayload,
  SaleDetail,
  SaleListResponse,
  SaleStatus,
} from "./types";

const API_URL = process.env.NEXT_PUBLIC_API_URL;
const BUSINESS_ID = process.env.NEXT_PUBLIC_STOCKSENSE_BUSINESS_ID;

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

type RequestOptions = RequestInit & {
  idempotencyKey?: string;
};

async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<{
  data: T;
  headers: Headers;
  status: number;
}> {
  if (!API_URL || !BUSINESS_ID) {
    throw new ApiError(
      0,
      "API URL or business ID is missing from frontend environment configuration."
    );
  }

  const supabase = createClient();
  const { data: sessionData, error: sessionError } = await supabase.auth.getSession();

  if (sessionError || !sessionData.session?.access_token) {
    throw new ApiError(401, "Your session has expired. Please log in again.");
  }

  const { idempotencyKey, headers, ...rest } = options;

  let response: Response;
  try {
    response = await fetch(`${API_URL.replace(/\/$/, "")}${path}`, {
      ...rest,
      headers: {
        Authorization: `Bearer ${sessionData.session.access_token}`,
        "X-Business-ID": BUSINESS_ID,
        ...(rest.body ? { "Content-Type": "application/json" } : {}),
        ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}),
        ...headers,
      },
    });
  } catch {
    throw new ApiError(
      0,
      "Unable to reach the StockSense API. Check your connection and try again."
    );
  }

  const payload = await response.json().catch(() => null);

  if (!response.ok) {
    const detail = formatErrorDetail(payload, response.status);
    throw new ApiError(response.status, detail);
  }

  return { data: payload as T, headers: response.headers, status: response.status };
}

function formatErrorDetail(payload: unknown, status: number): string {
  if (payload && typeof payload === "object") {
    const record = payload as Record<string, unknown>;
    if (typeof record.detail === "string" && record.detail.trim()) {
      return record.detail;
    }
    if (Array.isArray(record.detail) && record.detail.length > 0) {
      const first = record.detail[0] as Record<string, unknown>;
      const loc = Array.isArray(first.loc)
        ? first.loc.filter((part) => part !== "body").join(".")
        : "";
      const msg = typeof first.msg === "string" ? first.msg : "Validation error";
      return loc ? `${loc}: ${msg}` : msg;
    }
    if (typeof record.message === "string" && record.message.trim()) {
      return record.message;
    }
  }
  if (status === 401) return "Authentication failed. Please sign in again.";
  if (status === 403) return "You do not have permission to perform this action for this business.";
  if (status === 404) return "Requested record was not found.";
  return `Request failed with status ${status}.`;
}

export async function fetchBusinessAccess(): Promise<BusinessAccessInfo> {
  const result = await apiRequest<{ business: BusinessAccessInfo }>("/auth/me/business");
  return result.data.business;
}

export async function fetchActiveProducts(search: string, limit = 50): Promise<Product[]> {
  const params = new URLSearchParams({
    skip: "0",
    limit: String(limit),
    include_inactive: "false",
  });
  if (search.trim()) params.set("search", search.trim());
  const result = await apiRequest<Product[]>(`/products/?${params.toString()}`);
  return result.data;
}

export type ListSalesParams = {
  status?: SaleStatus | "";
  dateFrom?: string;
  dateTo?: string;
  skip?: number;
  limit?: number;
};

export async function fetchSales(params: ListSalesParams = {}): Promise<SaleListResponse> {
  const search = new URLSearchParams({
    skip: String(params.skip ?? 0),
    limit: String(params.limit ?? 20),
  });
  if (params.status) search.set("status", params.status);
  if (params.dateFrom) search.set("date_from", params.dateFrom);
  if (params.dateTo) search.set("date_to", params.dateTo);
  const result = await apiRequest<SaleListResponse>(`/sales/?${search.toString()}`);
  return result.data;
}

export async function fetchSaleDetail(saleId: string): Promise<SaleDetail> {
  const result = await apiRequest<SaleDetail>(`/sales/${saleId}`);
  return result.data;
}

export async function createSale(
  payload: SaleCreatePayload,
  idempotencyKey: string
): Promise<{ sale: SaleDetail; replayed: boolean }> {
  const result = await apiRequest<SaleDetail>("/sales/", {
    method: "POST",
    body: JSON.stringify(payload),
    idempotencyKey,
  });
  return {
    sale: result.data,
    replayed: result.headers.get("X-Idempotent-Replay") === "true",
  };
}

export async function cancelSale(saleId: string, reason?: string): Promise<SaleDetail> {
  const trimmed = reason?.trim();
  const result = await apiRequest<SaleDetail>(`/sales/${saleId}/cancel`, {
    method: "POST",
    body: JSON.stringify(trimmed ? { reason: trimmed } : {}),
  });
  return result.data;
}
