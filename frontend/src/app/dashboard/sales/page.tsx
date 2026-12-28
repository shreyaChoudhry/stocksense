"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  Boxes,
  Calendar,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Eye,
  Loader2,
  Plus,
  ReceiptText,
  RefreshCw,
  Search,
  ShoppingBag,
  Trash2,
  TrendingUp,
} from "lucide-react";
import {
  ApiError,
  cancelSale,
  createSale,
  fetchActiveProducts,
  fetchBusinessAccess,
  fetchSaleDetail,
  fetchSales,
} from "@/lib/sales/api";
import {
  type CartLine,
  type Product,
  type Sale,
  type SaleDetail,
  type SaleStatus,
  formatCurrency,
  formatDateTime,
  formatDecimalValue,
  formatMinorUnits,
  generateIdempotencyKey,
  getProductStockValue,
  isValidDecimalInput,
  multiplyMinorUnits,
  parseToMinorUnits,
  toLocalDateParam,
} from "@/lib/sales/types";
import {
  CancelSaleDialog,
  ConfirmSaleDialog,
  SaleDetailDialog,
  SaleStatusBadge,
} from "@/components/sales/SalesDialogs";

const HISTORY_PAGE_SIZE = 15;

type ActiveTab = "new-sale" | "history";

type BannerState = {
  tone: "success" | "error" | "info";
  text: string;
} | null;

function isSameLocalDay(iso: string, reference: Date): boolean {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return false;
  return (
    dt.getFullYear() === reference.getFullYear() &&
    dt.getMonth() === reference.getMonth() &&
    dt.getDate() === reference.getDate()
  );
}

export default function SalesManagementPage() {
  const [activeTab, setActiveTab] = useState<ActiveTab>("new-sale");
  const [banner, setBanner] = useState<BannerState>(null);

  // Business role (used for owner-authorized cancellation UI).
  const [userRole, setUserRole] = useState<string | null>(null);
  const [roleLoaded, setRoleLoaded] = useState(false);

  // Overview KPIs (derived from real sales fetched for today's window).
  const [todaySales, setTodaySales] = useState<Sale[]>([]);
  const [overviewLoading, setOverviewLoading] = useState(true);
  const [overviewError, setOverviewError] = useState("");

  // Product catalogue search for the New Sale screen.
  const [productQuery, setProductQuery] = useState("");
  const [products, setProducts] = useState<Product[]>([]);
  const [productsLoading, setProductsLoading] = useState(true);
  const [productsError, setProductsError] = useState("");

  // Draft sale cart state.
  const [cart, setCart] = useState<CartLine[]>([]);
  const [discountInput, setDiscountInput] = useState("0");
  const [taxInput, setTaxInput] = useState("0");
  const [invoiceNumber, setInvoiceNumber] = useState("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [savingSale, setSavingSale] = useState(false);
  const [saleSubmitError, setSaleSubmitError] = useState("");
  const [stockErrorProductId, setStockErrorProductId] = useState<string | null>(null);
  const idempotencyKeyRef = useRef<string | null>(null);

  // Sales history state.
  const [historyItems, setHistoryItems] = useState<Sale[]>([]);
  const [historyTotal, setHistoryTotal] = useState(0);
  const [historyPage, setHistoryPage] = useState(0);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState("");
  const [historySearch, setHistorySearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<SaleStatus | "">("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  // Detail & cancellation dialogs.
  const [detailOpen, setDetailOpen] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState("");
  const [selectedSale, setSelectedSale] = useState<SaleDetail | null>(null);
  const [cancelTarget, setCancelTarget] = useState<SaleDetail | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [cancelError, setCancelError] = useState("");

  const isOwner = userRole === "owner";

  const rotateIdempotencyKey = useCallback(() => {
    idempotencyKeyRef.current = null;
  }, []);

  // Load business membership role on mount.
  useEffect(() => {
    let mounted = true;
    fetchBusinessAccess()
      .then((info) => {
        if (mounted) setUserRole(info.role);
      })
      .catch(() => {
        if (mounted) setUserRole(null);
      })
      .finally(() => {
        if (mounted) setRoleLoaded(true);
      });
    return () => {
      mounted = false;
    };
  }, []);

  // Load today's completed/recent sales for overview KPIs.
  // Queries a +/-1 UTC day window and filters by the browser's local date so
  // non-UTC timezones (e.g. IST +05:30) never drop early-morning transactions.
  const loadOverview = useCallback(async () => {
    try {
      setOverviewLoading(true);
      setOverviewError("");
      const now = new Date();
      const yesterday = new Date(now);
      yesterday.setDate(now.getDate() - 1);
      const tomorrow = new Date(now);
      tomorrow.setDate(now.getDate() + 1);
      const result = await fetchSales({
        dateFrom: toLocalDateParam(yesterday),
        dateTo: toLocalDateParam(tomorrow),
        skip: 0,
        limit: 100,
      });
      setTodaySales(result.items);
    } catch (err) {
      setOverviewError(
        err instanceof Error ? err.message : "Could not load today's sales summary."
      );
    } finally {
      setOverviewLoading(false);
    }
  }, []);

  // Load active products matching search query.
  const loadProducts = useCallback(async (searchTerm: string) => {
    try {
      setProductsLoading(true);
      setProductsError("");
      const result = await fetchActiveProducts(searchTerm, 50);
      setProducts(result);
    } catch (err) {
      setProductsError(
        err instanceof Error ? err.message : "Could not load active products."
      );
    } finally {
      setProductsLoading(false);
    }
  }, []);

  // Load paginated sales history.
  const loadHistory = useCallback(async () => {
    if (dateFrom && dateTo && dateFrom > dateTo) {
      setHistoryError("Start date cannot be after end date.");
      setHistoryItems([]);
      setHistoryTotal(0);
      setHistoryLoading(false);
      return;
    }

    try {
      setHistoryLoading(true);
      setHistoryError("");
      const result = await fetchSales({
        status: statusFilter,
        dateFrom: dateFrom || undefined,
        dateTo: dateTo || undefined,
        skip: historyPage * HISTORY_PAGE_SIZE,
        limit: HISTORY_PAGE_SIZE,
      });
      setHistoryItems(result.items);
      setHistoryTotal(result.total);
    } catch (err) {
      setHistoryError(
        err instanceof Error ? err.message : "Could not load sales history."
      );
    } finally {
      setHistoryLoading(false);
    }
  }, [statusFilter, dateFrom, dateTo, historyPage]);

  useEffect(() => {
    const timer = window.setTimeout(() => void loadOverview(), 0);
    return () => window.clearTimeout(timer);
  }, [loadOverview]);

  useEffect(() => {
    const timer = window.setTimeout(() => void loadProducts(productQuery), 220);
    return () => window.clearTimeout(timer);
  }, [productQuery, loadProducts]);

  useEffect(() => {
    const timer = window.setTimeout(() => void loadHistory(), 0);
    return () => window.clearTimeout(timer);
  }, [loadHistory]);

  // Derived Overview KPIs from completed sales occurring on the local calendar day.
  const overviewStats = useMemo(() => {
    if (todaySales.length === 0) {
      return {
        revenueMinor: BigInt(0),
        txCount: 0,
        unitsMinor: BigInt(0),
        avgMinor: BigInt(0),
        recent: [] as Sale[],
      };
    }
    const now = new Date();
    const completedToday = todaySales.filter(
      (sale) => sale.status === "completed" && isSameLocalDay(sale.sold_at, now)
    );
    const revenueMinor = completedToday.reduce(
      (sum, sale) => sum + (parseToMinorUnits(sale.total_amount) ?? BigInt(0)),
      BigInt(0)
    );
    const unitsMinor = completedToday.reduce(
      (sum, sale) =>
        sum +
        sale.items.reduce(
          (itemSum, item) => itemSum + (parseToMinorUnits(item.quantity) ?? BigInt(0)),
          BigInt(0)
        ),
      BigInt(0)
    );
    const txCount = completedToday.length;
    const avgMinor =
      txCount > 0
        ? (revenueMinor + BigInt(Math.floor(txCount / 2))) / BigInt(txCount)
        : BigInt(0);

    return {
      revenueMinor,
      txCount,
      unitsMinor,
      avgMinor,
      recent: todaySales.slice(0, 5),
    };
  }, [todaySales]);

  // Cart totals (preview only — backend always computes authoritative totals).
  const cartCalculations = useMemo(() => {
    let subtotalMinor = BigInt(0);
    const requestedByProduct = new Map<string, bigint>();
    const lineErrors = new Map<string, string>();

    for (const line of cart) {
      if (!isValidDecimalInput(line.quantity)) {
        lineErrors.set(line.lineId, "Enter a valid quantity (max 2 decimals).");
        continue;
      }
      const qtyMinor = parseToMinorUnits(line.quantity);
      if (qtyMinor === null || qtyMinor <= BigInt(0)) {
        lineErrors.set(line.lineId, "Quantity must be greater than zero.");
        continue;
      }
      if (!isValidDecimalInput(line.unitPrice)) {
        lineErrors.set(line.lineId, "Enter a valid unit price.");
        continue;
      }
      const priceMinor = parseToMinorUnits(line.unitPrice);
      if (priceMinor === null || priceMinor < BigInt(0)) {
        lineErrors.set(line.lineId, "Unit price cannot be negative.");
        continue;
      }
      subtotalMinor += multiplyMinorUnits(qtyMinor, priceMinor);
      requestedByProduct.set(
        line.product.id,
        (requestedByProduct.get(line.product.id) ?? BigInt(0)) + qtyMinor
      );
    }

    // Validate against available stock whenever the backend provides stock numbers.
    for (const line of cart) {
      const stockMinor = getProductStockValue(line.product);
      if (stockMinor !== null) {
        const totalRequested = requestedByProduct.get(line.product.id) ?? BigInt(0);
        if (totalRequested > stockMinor) {
          lineErrors.set(
            line.lineId,
            `Insufficient stock: ${formatDecimalValue(formatMinorUnits(stockMinor))} available, ${formatDecimalValue(formatMinorUnits(totalRequested))} requested.`
          );
        }
      }
    }

    const discountValid = isValidDecimalInput(discountInput, true);
    const taxValid = isValidDecimalInput(taxInput, true);
    const discountMinor = discountValid ? (parseToMinorUnits(discountInput) ?? BigInt(0)) : BigInt(0);
    const taxMinor = taxValid ? (parseToMinorUnits(taxInput) ?? BigInt(0)) : BigInt(0);

    let formError = "";
    if (!discountValid) {
      formError = "Discount must be a non-negative number with up to 2 decimals.";
    } else if (!taxValid) {
      formError = "Tax must be a non-negative number with up to 2 decimals.";
    } else if (discountMinor > subtotalMinor && cart.length > 0 && lineErrors.size === 0) {
      formError = `Discount (${formatCurrency(discountMinor)}) cannot exceed subtotal (${formatCurrency(subtotalMinor)}).`;
    }

    const totalMinor = subtotalMinor - discountMinor + taxMinor;

    return {
      subtotalMinor,
      discountMinor,
      taxMinor,
      totalMinor: totalMinor < BigInt(0) ? BigInt(0) : totalMinor,
      lineErrors,
      formError,
      canReview:
        cart.length > 0 &&
        lineErrors.size === 0 &&
        !formError &&
        subtotalMinor >= discountMinor,
    };
  }, [cart, discountInput, taxInput]);

  // Client-side search across currently loaded history page.
  const filteredHistory = useMemo(() => {
    const term = historySearch.trim().toLowerCase();
    if (!term) return historyItems;
    return historyItems.filter((sale) => {
      const invoice = (sale.invoice_number || sale.receipt_number || "").toLowerCase();
      const itemMatch = sale.items.some(
        (item) =>
          (item.product_name || "").toLowerCase().includes(term) ||
          (item.product_sku || "").toLowerCase().includes(term)
      );
      return invoice.includes(term) || sale.id.toLowerCase().includes(term) || itemMatch;
    });
  }, [historyItems, historySearch]);

  function addProductToCart(product: Product) {
    if (!product.is_active) return;
    rotateIdempotencyKey();
    setStockErrorProductId(null);
    setSaleSubmitError("");

    setCart((prev) => {
      const existing = prev.find((line) => line.product.id === product.id);
      if (existing) {
        const currentQty = parseToMinorUnits(existing.quantity) ?? BigInt(0);
        const nextQty = formatDecimalValue(formatMinorUnits(currentQty + BigInt(100)));
        return prev.map((line) =>
          line.lineId === existing.lineId ? { ...line, quantity: nextQty } : line
        );
      }
      return [
        ...prev,
        {
          lineId: generateIdempotencyKey(),
          product,
          quantity: "1",
          unitPrice: product.selling_price ?? "0.00",
        },
      ];
    });
  }

  function updateCartLine(lineId: string, patch: Partial<Pick<CartLine, "quantity" | "unitPrice">>) {
    rotateIdempotencyKey();
    setStockErrorProductId(null);
    setSaleSubmitError("");
    setCart((prev) =>
      prev.map((line) => (line.lineId === lineId ? { ...line, ...patch } : line))
    );
  }

  function removeCartLine(lineId: string) {
    rotateIdempotencyKey();
    setStockErrorProductId(null);
    setSaleSubmitError("");
    setCart((prev) => prev.filter((line) => line.lineId !== lineId));
  }

  function clearDraft() {
    rotateIdempotencyKey();
    setCart([]);
    setDiscountInput("0");
    setTaxInput("0");
    setInvoiceNumber("");
    setSaleSubmitError("");
    setStockErrorProductId(null);
  }

  function openConfirmDialog() {
    if (!cartCalculations.canReview) return;
    setSaleSubmitError("");
    setConfirmOpen(true);
  }

  async function submitConfirmedSale() {
    try {
      setSavingSale(true);
      setSaleSubmitError("");
      setStockErrorProductId(null);

      // Never send subtotal, line_total, or total_amount from the frontend.
      const payload = {
        ...(invoiceNumber.trim() ? { invoice_number: invoiceNumber.trim() } : {}),
        discount: formatMinorUnits(cartCalculations.discountMinor),
        tax: formatMinorUnits(cartCalculations.taxMinor),
        items: cart.map((line) => ({
          product_id: line.product.id,
          quantity: formatMinorUnits(parseToMinorUnits(line.quantity) ?? BigInt(0)),
          unit_price: formatMinorUnits(parseToMinorUnits(line.unitPrice) ?? BigInt(0)),
        })),
      };

      if (!idempotencyKeyRef.current) {
        idempotencyKeyRef.current = generateIdempotencyKey();
      }
      const { sale, replayed } = await createSale(payload, idempotencyKeyRef.current);

      setConfirmOpen(false);
      clearDraft();
      setBanner({
        tone: "success",
        text: `${replayed ? "Sale already recorded" : "Sale recorded"}: ${
          sale.invoice_number || sale.receipt_number || sale.id
        } · Backend total ${formatCurrency(sale.total_amount)}.`,
      });

      await Promise.all([loadOverview(), loadHistory(), loadProducts(productQuery)]);
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Unable to save sale. Please try again.";
      setSaleSubmitError(msg);

      // Highlight the matching cart line when the backend reports insufficient stock.
      if (err instanceof ApiError && err.status === 409 && /insufficient stock/i.test(msg)) {
        const matched = cart.find((line) =>
          msg.toLowerCase().includes(line.product.sku.toLowerCase())
        );
        if (matched) setStockErrorProductId(matched.product.id);
      }
    } finally {
      setSavingSale(false);
    }
  }

  async function openSaleDetail(saleId: string) {
    setDetailOpen(true);
    setDetailLoading(true);
    setDetailError("");
    setSelectedSale(null);
    try {
      const detail = await fetchSaleDetail(saleId);
      setSelectedSale(detail);
    } catch (err) {
      setDetailError(
        err instanceof Error ? err.message : "Could not load sale details."
      );
    } finally {
      setDetailLoading(false);
    }
  }

  async function confirmCancellation(reason: string) {
    if (!cancelTarget) return;
    try {
      setCancelling(true);
      setCancelError("");
      const updated = await cancelSale(cancelTarget.id, reason);
      setCancelTarget(null);
      setSelectedSale(updated);
      setBanner({
        tone: "success",
        text: `Sale ${updated.invoice_number || updated.receipt_number || updated.id} cancelled and stock restored via reversing ledger movements.`,
      });
      await Promise.all([loadOverview(), loadHistory(), loadProducts(productQuery)]);
    } catch (err) {
      setCancelError(
        err instanceof Error ? err.message : "Could not cancel sale."
      );
    } finally {
      setCancelling(false);
    }
  }

  const totalPages = Math.max(1, Math.ceil(historyTotal / HISTORY_PAGE_SIZE));
  const inputClass =
    "w-full rounded-xl border border-[#343a33] bg-[#1b1f1c] px-3 py-2 text-sm text-[#edf0e9] outline-none placeholder:text-[#777e75] focus:border-[#78866e]";

  return (
    <div className="min-h-screen bg-[#101210] px-4 py-5 text-[#e8eae4] sm:px-6 sm:py-7">
      <div className="mx-auto max-w-7xl space-y-6">
        {/* Top bar */}
        <header className="flex flex-wrap items-start justify-between gap-4 border-b border-[#252b25] pb-5">
          <div>
            <div className="flex flex-wrap items-center gap-3 text-xs text-[#a9b89a]">
              <Link href="/dashboard" className="hover:text-white">
                ← Back to dashboard
              </Link>
              <span className="text-[#3e463c]">|</span>
              <Link href="/dashboard/products" className="hover:text-white">
                Product Management
              </Link>
            </div>
            <p className="mt-4 text-[10px] font-semibold tracking-[.16em] text-[#a9b89a]">
              STOCKSENSE / SALES &amp; LEDGER
            </p>
            <h1 className="mt-1.5 text-2xl font-semibold !tracking-normal text-[#f0f1ed] sm:text-3xl">
              Sales Management
            </h1>
            <p className="mt-1.5 text-sm text-[#858d80]">
              Record sales, track transactions, and keep your inventory ledger reconciled.
            </p>
          </div>
          <div className="flex items-center gap-2">
            {userRole && (
              <span className="rounded-xl border border-[#343a33] bg-[#171a18] px-3 py-2 text-[11px] font-medium text-[#aeb8a4] uppercase">
                {userRole}
              </span>
            )}
            <button
              type="button"
              onClick={() => {
                void loadOverview();
                void loadHistory();
                void loadProducts(productQuery);
              }}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#3b4238] bg-[#171a18] px-3.5 py-2 text-xs font-medium text-[#c3cdb8] transition hover:bg-[#232822]"
            >
              <RefreshCw size={13} />
              Refresh
            </button>
          </div>
        </header>

        {/* Status banner */}
        {banner && (
          <div
            className={`flex items-start justify-between gap-3 rounded-xl border px-4 py-3 text-sm ${
              banner.tone === "success"
                ? "border-[#46563f] bg-[#1e261b] text-[#c7d6b8]"
                : banner.tone === "error"
                ? "border-[#6b483b] bg-[#2a1f1a] text-[#e0b296]"
                : "border-[#3b4238] bg-[#171a18] text-[#c8cec3]"
            }`}
          >
            <div className="flex items-start gap-2.5">
              {banner.tone === "success" ? (
                <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-[#a9b89a]" />
              ) : (
                <AlertTriangle size={16} className="mt-0.5 shrink-0" />
              )}
              <span>{banner.text}</span>
            </div>
            <button
              type="button"
              onClick={() => setBanner(null)}
              className="text-xs opacity-70 hover:opacity-100"
            >
              Dismiss
            </button>
          </div>
        )}

        {/* 1. Sales Overview KPIs */}
        <section aria-label="Sales overview" className="space-y-4">
          {overviewError && (
            <div className="rounded-xl border border-[#6b483b] bg-[#2a1f1a] px-4 py-3 text-xs text-[#e0b296]">
              {overviewError}
            </div>
          )}

          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4 lg:gap-4">
            <div className="rounded-2xl border border-[#2b302b] bg-[#171a18] p-4">
              <div className="flex items-center justify-between text-[#858d80]">
                <span className="text-[11px] font-medium">Today&apos;s Revenue</span>
                <TrendingUp size={15} className="text-[#a9b89a]" />
              </div>
              <p className="mt-3 font-mono text-xl font-semibold text-[#f0f1ed] sm:text-2xl">
                {overviewLoading ? "—" : formatCurrency(overviewStats.revenueMinor)}
              </p>
              <p className="mt-1 text-[10px] text-[#777e75]">Completed sales today</p>
            </div>

            <div className="rounded-2xl border border-[#2b302b] bg-[#171a18] p-4">
              <div className="flex items-center justify-between text-[#858d80]">
                <span className="text-[11px] font-medium">Transactions</span>
                <ReceiptText size={15} className="text-[#a9b89a]" />
              </div>
              <p className="mt-3 font-mono text-xl font-semibold text-[#f0f1ed] sm:text-2xl">
                {overviewLoading ? "—" : overviewStats.txCount}
              </p>
              <p className="mt-1 text-[10px] text-[#777e75]">Invoices completed today</p>
            </div>

            <div className="rounded-2xl border border-[#2b302b] bg-[#171a18] p-4">
              <div className="flex items-center justify-between text-[#858d80]">
                <span className="text-[11px] font-medium">Units Sold</span>
                <Boxes size={15} className="text-[#a9b89a]" />
              </div>
              <p className="mt-3 font-mono text-xl font-semibold text-[#f0f1ed] sm:text-2xl">
                {overviewLoading
                  ? "—"
                  : formatDecimalValue(formatMinorUnits(overviewStats.unitsMinor))}
              </p>
              <p className="mt-1 text-[10px] text-[#777e75]">Deducted from ledger today</p>
            </div>

            <div className="rounded-2xl border border-[#2b302b] bg-[#171a18] p-4">
              <div className="flex items-center justify-between text-[#858d80]">
                <span className="text-[11px] font-medium">Avg. Transaction</span>
                <ShoppingBag size={15} className="text-[#a9b89a]" />
              </div>
              <p className="mt-3 font-mono text-xl font-semibold text-[#f0f1ed] sm:text-2xl">
                {overviewLoading ? "—" : formatCurrency(overviewStats.avgMinor)}
              </p>
              <p className="mt-1 text-[10px] text-[#777e75]">Revenue per completed sale</p>
            </div>
          </div>

          {/* Recent transactions strip */}
          {overviewStats.recent.length > 0 && (
            <div className="rounded-2xl border border-[#2b302b] bg-[#171a18] p-4">
              <div className="mb-3 flex items-center justify-between gap-2">
                <h2 className="text-sm font-semibold !tracking-normal text-[#edf0e9]">
                  Recent transactions
                </h2>
                <button
                  type="button"
                  onClick={() => setActiveTab("history")}
                  className="text-xs font-medium text-[#a9b89a] hover:text-white"
                >
                  View all history →
                </button>
              </div>
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
                {overviewStats.recent.map((sale) => (
                  <button
                    key={sale.id}
                    type="button"
                    onClick={() => void openSaleDetail(sale.id)}
                    className="flex flex-col items-start rounded-xl border border-[#2a3029] bg-[#131613] p-3 text-left transition hover:border-[#4b5845] hover:bg-[#1b201a]"
                  >
                    <div className="flex w-full items-center justify-between gap-2">
                      <span className="truncate font-mono text-[11px] text-[#c8cec3]">
                        {sale.invoice_number || sale.receipt_number || sale.id.slice(0, 8)}
                      </span>
                      <SaleStatusBadge status={sale.status} />
                    </div>
                    <span className="mt-2 font-mono text-sm font-semibold text-[#f0f1ed]">
                      {formatCurrency(sale.total_amount)}
                    </span>
                    <span className="mt-1 text-[10px] text-[#777e75]">
                      {sale.items.length} item{sale.items.length === 1 ? "" : "s"} ·{" "}
                      {formatDateTime(sale.sold_at)}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </section>

        {/* Primary workflow switcher */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-xl border border-[#2f352e] bg-[#151815] p-1">
            <button
              type="button"
              onClick={() => setActiveTab("new-sale")}
              className={`rounded-lg px-4 py-2 text-xs font-semibold transition ${
                activeTab === "new-sale"
                  ? "bg-[#2c3429] text-[#edf0e9]"
                  : "text-[#929a8d] hover:text-white"
              }`}
            >
              New Sale {cart.length > 0 ? `(${cart.length})` : ""}
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("history")}
              className={`rounded-lg px-4 py-2 text-xs font-semibold transition ${
                activeTab === "history"
                  ? "bg-[#2c3429] text-[#edf0e9]"
                  : "text-[#929a8d] hover:text-white"
              }`}
            >
              Sales History ({historyTotal})
            </button>
          </div>
          <span className="text-[11px] text-[#777e75]">
            Backend validates stock &amp; calculates final totals
          </span>
        </div>

        {/* 2. New Sale Screen */}
        {activeTab === "new-sale" && (
          <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_360px]">
            <div className="space-y-5">
              {/* Product Search & Selector */}
              <section className="rounded-2xl border border-[#2b302b] bg-[#171a18] p-4 sm:p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="text-base font-semibold !tracking-normal text-[#edf0e9]">
                      Select products
                    </h2>
                    <p className="mt-0.5 text-xs text-[#858d80]">
                      Only active products from your catalogue can be sold.
                    </p>
                  </div>
                  <div className="relative w-full sm:w-72">
                    <Search
                      size={14}
                      className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[#777e75]"
                    />
                    <input
                      value={productQuery}
                      onChange={(e) => setProductQuery(e.target.value)}
                      placeholder="Search name or SKU..."
                      aria-label="Search products"
                      className={`${inputClass} pl-9`}
                    />
                  </div>
                </div>

                {productsError ? (
                  <div className="mt-4 rounded-xl border border-[#6b483b] bg-[#2a1f1a] px-3.5 py-3 text-xs text-[#e0b296]">
                    {productsError}
                  </div>
                ) : productsLoading ? (
                  <div className="flex items-center justify-center gap-2 py-8 text-xs text-[#858d80]">
                    <Loader2 size={14} className="animate-spin" />
                    Loading catalogue...
                  </div>
                ) : products.length === 0 ? (
                  <div className="mt-4 rounded-xl border border-dashed border-[#343a33] py-8 text-center text-xs text-[#858d80]">
                    No active products matched your search.{" "}
                    <Link href="/dashboard/products" className="text-[#a9b89a] underline">
                      Manage products
                    </Link>
                  </div>
                ) : (
                  <div className="mt-4 grid max-h-72 gap-2 overflow-y-auto pr-1 sm:grid-cols-2">
                    {products.map((product) => {
                      const stockMinor = getProductStockValue(product);
                      const inCart = cart.some((line) => line.product.id === product.id);
                      const outOfStock = stockMinor !== null && stockMinor <= BigInt(0);
                      return (
                        <button
                          key={product.id}
                          type="button"
                          disabled={outOfStock}
                          onClick={() => addProductToCart(product)}
                          className={`flex items-center justify-between gap-3 rounded-xl border p-3 text-left transition ${
                            outOfStock
                              ? "cursor-not-allowed border-[#342a26] bg-[#191514] opacity-60"
                              : inCart
                              ? "border-[#54644d] bg-[#1e251c] hover:bg-[#242c21]"
                              : "border-[#2b302b] bg-[#131613] hover:border-[#4b5845] hover:bg-[#1c211b]"
                          }`}
                        >
                          <div className="min-w-0">
                            <p className="truncate text-xs font-semibold text-[#edf0e9]">
                              {product.name}
                            </p>
                            <p className="mt-0.5 truncate font-mono text-[10px] text-[#858d80]">
                              {product.sku} · {product.unit}
                            </p>
                            <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[10px]">
                              <span className="font-mono text-[#b5c2a8]">
                                {product.selling_price !== null
                                  ? formatCurrency(product.selling_price)
                                  : "Price required"}
                              </span>
                              <span className="text-[#4b5349]">•</span>
                              <span
                                className={
                                  outOfStock
                                    ? "text-[#d3a588]"
                                    : stockMinor !== null
                                    ? "text-[#9fb092]"
                                    : "text-[#777e75]"
                                }
                              >
                                {stockMinor !== null
                                  ? `${formatDecimalValue(formatMinorUnits(stockMinor))} in stock`
                                  : "Stock checked on save"}
                              </span>
                            </div>
                          </div>
                          <span className="grid h-7 w-7 shrink-0 place-items-center rounded-lg border border-[#3d443b] bg-[#1f241d] text-[#b5c2a8]">
                            <Plus size={14} />
                          </span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </section>

              {/* Sale Line Items */}
              <section className="rounded-2xl border border-[#2b302b] bg-[#171a18] p-4 sm:p-5">
                <div className="mb-4 flex items-center justify-between gap-2">
                  <h2 className="text-base font-semibold !tracking-normal text-[#edf0e9]">
                    Sale line items ({cart.length})
                  </h2>
                  {cart.length > 0 && (
                    <button
                      type="button"
                      onClick={clearDraft}
                      className="text-xs text-[#9ba296] hover:text-[#d3a588]"
                    >
                      Clear all
                    </button>
                  )}
                </div>

                {cart.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-[#343a33] py-10 text-center text-xs text-[#858d80]">
                    Select one or more products above to start a sale.
                  </div>
                ) : (
                  <div className="space-y-3">
                    {cart.map((line) => {
                      const lineError = cartCalculations.lineErrors.get(line.lineId);
                      const stockMinor = getProductStockValue(line.product);
                      const qtyMinor = isValidDecimalInput(line.quantity)
                        ? parseToMinorUnits(line.quantity)
                        : null;
                      const priceMinor = isValidDecimalInput(line.unitPrice)
                        ? parseToMinorUnits(line.unitPrice)
                        : null;
                      const estLineTotal =
                        qtyMinor !== null && priceMinor !== null
                          ? multiplyMinorUnits(qtyMinor, priceMinor)
                          : null;
                      const isServerStockError = stockErrorProductId === line.product.id;

                      return (
                        <div
                          key={line.lineId}
                          className={`rounded-xl border p-3.5 ${
                            lineError || isServerStockError
                              ? "border-[#7c5141] bg-[#211815]"
                              : "border-[#2d332c] bg-[#131613]"
                          }`}
                        >
                          <div className="flex flex-wrap items-start justify-between gap-3">
                            <div className="min-w-0 flex-1">
                              <p className="text-sm font-semibold text-[#f0f1ed]">
                                {line.product.name}
                              </p>
                              <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-[#858d80]">
                                <span className="font-mono">{line.product.sku}</span>
                                <span>·</span>
                                <span>
                                  {stockMinor !== null
                                    ? `Available: ${formatDecimalValue(formatMinorUnits(stockMinor))} ${line.product.unit}`
                                    : "Available stock verified on save"}
                                </span>
                              </div>
                            </div>
                            <button
                              type="button"
                              onClick={() => removeCartLine(line.lineId)}
                              aria-label={`Remove ${line.product.name}`}
                              className="rounded-lg border border-[#3a3f38] p-1.5 text-[#9ba296] transition hover:border-[#6b483b] hover:bg-[#2a1f1a] hover:text-[#e0b296]"
                            >
                              <Trash2 size={14} />
                            </button>
                          </div>

                          <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3">
                            <label className="block">
                              <span className="mb-1 block text-[10px] font-medium tracking-wider text-[#858d80] uppercase">
                                Quantity
                              </span>
                              <input
                                type="number"
                                min="0.01"
                                step="0.01"
                                value={line.quantity}
                                onChange={(e) =>
                                  updateCartLine(line.lineId, { quantity: e.target.value })
                                }
                                className={`${inputClass} font-mono`}
                              />
                            </label>

                            <label className="block">
                              <span className="mb-1 block text-[10px] font-medium tracking-wider text-[#858d80] uppercase">
                                Unit Price (₹)
                              </span>
                              <input
                                type="number"
                                min="0"
                                step="0.01"
                                value={line.unitPrice}
                                onChange={(e) =>
                                  updateCartLine(line.lineId, { unitPrice: e.target.value })
                                }
                                className={`${inputClass} font-mono`}
                              />
                            </label>

                            <div className="col-span-2 flex flex-col justify-end rounded-xl border border-[#282e27] bg-[#171a18] px-3 py-2 sm:col-span-1">
                              <span className="text-[10px] tracking-wider text-[#858d80] uppercase">
                                Line Preview
                              </span>
                              <span className="font-mono text-sm font-semibold text-[#edf0e9]">
                                {estLineTotal !== null ? formatCurrency(estLineTotal) : "—"}
                              </span>
                            </div>
                          </div>

                          {(lineError || isServerStockError) && (
                            <p className="mt-2.5 flex items-center gap-1.5 text-xs text-[#e0b296]">
                              <AlertTriangle size={13} className="shrink-0" />
                              <span>{lineError || saleSubmitError}</span>
                            </p>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            </div>

            {/* Order Summary Panel */}
            <aside className="rounded-2xl border border-[#2b302b] bg-[#171a18] p-4 sm:p-5 lg:sticky lg:top-6">
              <h2 className="text-base font-semibold !tracking-normal text-[#edf0e9]">
                Sale summary
              </h2>
              <p className="mt-1 text-xs text-[#858d80]">
                Preview values update live. Final totals are calculated by the backend.
              </p>

              <div className="mt-4 space-y-3">
                <label className="block">
                  <span className="mb-1 block text-[11px] font-medium text-[#aeb4a9]">
                    Invoice number (optional)
                  </span>
                  <input
                    maxLength={100}
                    value={invoiceNumber}
                    onChange={(e) => {
                      rotateIdempotencyKey();
                      setInvoiceNumber(e.target.value);
                    }}
                    placeholder="Auto-generated if blank"
                    className={`${inputClass} font-mono text-xs`}
                  />
                </label>

                <div className="grid grid-cols-2 gap-3">
                  <label className="block">
                    <span className="mb-1 block text-[11px] font-medium text-[#aeb4a9]">
                      Discount (₹)
                    </span>
                    <input
                      type="number"
                      min="0"
                      step="0.01"
                      value={discountInput}
                      onChange={(e) => {
                        rotateIdempotencyKey();
                        setDiscountInput(e.target.value);
                      }}
                      className={`${inputClass} font-mono`}
                    />
                  </label>
                  <label className="block">
                    <span className="mb-1 block text-[11px] font-medium text-[#aeb4a9]">
                      Tax (₹)
                    </span>
                    <input
                      type="number"
                      min="0"
                      step="0.01"
                      value={taxInput}
                      onChange={(e) => {
                        rotateIdempotencyKey();
                        setTaxInput(e.target.value);
                      }}
                      className={`${inputClass} font-mono`}
                    />
                  </label>
                </div>
              </div>

              <div className="mt-5 space-y-2 border-t border-[#2b302b] pt-4 text-xs">
                <div className="flex justify-between text-[#a4aaa0]">
                  <span>Preview subtotal</span>
                  <span className="font-mono text-[#e8eae4]">
                    {formatCurrency(cartCalculations.subtotalMinor)}
                  </span>
                </div>
                <div className="flex justify-between text-[#a4aaa0]">
                  <span>Discount</span>
                  <span className="font-mono text-[#c4ae7c]">
                    -{formatCurrency(cartCalculations.discountMinor)}
                  </span>
                </div>
                <div className="flex justify-between text-[#a4aaa0]">
                  <span>Tax</span>
                  <span className="font-mono text-[#e8eae4]">
                    {formatCurrency(cartCalculations.taxMinor)}
                  </span>
                </div>
                <div className="flex justify-between border-t border-[#2b302b] pt-3 text-base font-semibold text-[#f0f1ed]">
                  <span>Estimated total</span>
                  <span className="font-mono text-[#a9b89a]">
                    {formatCurrency(cartCalculations.totalMinor)}
                  </span>
                </div>
              </div>

              {(cartCalculations.formError || saleSubmitError) && (
                <div className="mt-4 flex items-start gap-2 rounded-xl border border-[#6b483b] bg-[#2a1f1a] px-3 py-2.5 text-xs text-[#e0b296]">
                  <AlertTriangle size={14} className="mt-0.5 shrink-0" />
                  <span>{cartCalculations.formError || saleSubmitError}</span>
                </div>
              )}

              <button
                type="button"
                disabled={!cartCalculations.canReview || savingSale}
                onClick={openConfirmDialog}
                className="mt-5 inline-flex w-full items-center justify-center gap-2 rounded-xl bg-[#b5c2a8] px-4 py-3 text-sm font-semibold text-[#182017] transition hover:bg-[#c5d1b9] disabled:cursor-not-allowed disabled:opacity-45"
              >
                <CheckCircle2 size={16} />
                Review &amp; confirm sale
              </button>
              <p className="mt-2.5 text-center text-[10px] text-[#777e75]">
                Protected by idempotency key &amp; atomic stock deduction
              </p>
            </aside>
          </div>
        )}

        {/* 3. Sales History */}
        {activeTab === "history" && (
          <section className="rounded-2xl border border-[#2b302b] bg-[#171a18] p-4 sm:p-5">
            <div className="mb-4 flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
              <div>
                <h2 className="text-base font-semibold !tracking-normal text-[#edf0e9]">
                  Sales history
                </h2>
                <p className="mt-0.5 text-xs text-[#858d80]">
                  {historyTotal} transaction{historyTotal === 1 ? "" : "s"} found
                </p>
              </div>

              <div className="grid gap-2 sm:grid-cols-2 lg:flex lg:flex-wrap lg:items-center">
                <div className="relative lg:w-56">
                  <Search
                    size={13}
                    className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[#777e75]"
                  />
                  <input
                    value={historySearch}
                    onChange={(e) => setHistorySearch(e.target.value)}
                    placeholder="Filter invoice or SKU..."
                    aria-label="Filter loaded sales"
                    className={`${inputClass} pl-8 text-xs`}
                  />
                </div>

                <select
                  value={statusFilter}
                  onChange={(e) => {
                    setHistoryPage(0);
                    setStatusFilter(e.target.value as SaleStatus | "");
                  }}
                  aria-label="Filter by status"
                  className={`${inputClass} text-xs lg:w-36`}
                >
                  <option value="">All statuses</option>
                  <option value="completed">Completed</option>
                  <option value="cancelled">Cancelled</option>
                  <option value="voided">Voided</option>
                  <option value="refunded">Refunded</option>
                </select>

                <label className="relative flex items-center">
                  <Calendar size={13} className="pointer-events-none absolute left-2.5 text-[#777e75]" />
                  <input
                    type="date"
                    value={dateFrom}
                    onChange={(e) => {
                      setHistoryPage(0);
                      setDateFrom(e.target.value);
                    }}
                    aria-label="Date from"
                    className={`${inputClass} pl-8 text-xs lg:w-40`}
                  />
                </label>

                <label className="relative flex items-center">
                  <Calendar size={13} className="pointer-events-none absolute left-2.5 text-[#777e75]" />
                  <input
                    type="date"
                    value={dateTo}
                    onChange={(e) => {
                      setHistoryPage(0);
                      setDateTo(e.target.value);
                    }}
                    aria-label="Date to"
                    className={`${inputClass} pl-8 text-xs lg:w-40`}
                  />
                </label>

                {(dateFrom || dateTo || statusFilter || historySearch) && (
                  <button
                    type="button"
                    onClick={() => {
                      setHistoryPage(0);
                      setDateFrom("");
                      setDateTo("");
                      setStatusFilter("");
                      setHistorySearch("");
                    }}
                    className="rounded-xl border border-[#3d443b] px-3 py-2 text-xs text-[#c3cdb8] hover:bg-[#232822]"
                  >
                    Clear
                  </button>
                )}
              </div>
            </div>

            {historyError && (
              <div className="mb-4 rounded-xl border border-[#6b483b] bg-[#2a1f1a] px-4 py-3 text-xs text-[#e0b296]">
                {historyError}
              </div>
            )}

            {historyLoading ? (
              <div className="flex items-center justify-center gap-2 py-12 text-sm text-[#858d80]">
                <Loader2 size={16} className="animate-spin" />
                Loading sales history...
              </div>
            ) : filteredHistory.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[#343a33] py-12 text-center text-sm text-[#858d80]">
                No sales match your current filters.
              </div>
            ) : (
              <>
                {/* Desktop table */}
                <div className="hidden overflow-x-auto md:block">
                  <table className="w-full min-w-[700px] text-left text-xs">
                    <thead>
                      <tr className="border-b border-[#343a33] text-[10px] tracking-wider text-[#858d80]">
                        <th className="pb-3 pr-4 font-medium">INVOICE</th>
                        <th className="pb-3 pr-4 font-medium">DATE &amp; TIME</th>
                        <th className="pb-3 pr-4 font-medium">ITEMS</th>
                        <th className="pb-3 pr-4 text-right font-medium">TOTAL</th>
                        <th className="pb-3 pr-4 font-medium">STATUS</th>
                        <th className="pb-3 text-right font-medium">ACTION</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredHistory.map((sale) => (
                        <tr
                          key={sale.id}
                          className="border-b border-[#252b25] transition last:border-0 hover:bg-[#1e231e]"
                        >
                          <td className="py-3.5 pr-4 font-mono font-medium text-[#edf0e9]">
                            {sale.invoice_number || sale.receipt_number || sale.id.slice(0, 8)}
                          </td>
                          <td className="py-3.5 pr-4 text-[#a4aaa0]">
                            {formatDateTime(sale.sold_at)}
                          </td>
                          <td className="py-3.5 pr-4 text-[#c3cdb8]">
                            {sale.items.length} item{sale.items.length === 1 ? "" : "s"}
                          </td>
                          <td className="py-3.5 pr-4 text-right font-mono font-semibold text-[#f0f1ed]">
                            {formatCurrency(sale.total_amount)}
                          </td>
                          <td className="py-3.5 pr-4">
                            <SaleStatusBadge status={sale.status} />
                          </td>
                          <td className="py-3.5 text-right">
                            <button
                              type="button"
                              onClick={() => void openSaleDetail(sale.id)}
                              className="inline-flex items-center gap-1.5 rounded-lg border border-[#3f463d] px-3 py-1.5 text-xs text-[#c3cdb8] transition hover:bg-[#2a3128]"
                            >
                              <Eye size={13} />
                              View
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {/* Mobile card list */}
                <div className="space-y-2.5 md:hidden">
                  {filteredHistory.map((sale) => (
                    <button
                      key={sale.id}
                      type="button"
                      onClick={() => void openSaleDetail(sale.id)}
                      className="w-full rounded-xl border border-[#2b302b] bg-[#131613] p-3.5 text-left transition hover:border-[#4b5845]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-mono text-xs font-semibold text-[#edf0e9]">
                          {sale.invoice_number || sale.receipt_number || sale.id.slice(0, 8)}
                        </span>
                        <SaleStatusBadge status={sale.status} />
                      </div>
                      <div className="mt-2 flex items-end justify-between gap-2">
                        <div className="text-[11px] text-[#858d80]">
                          <p>{formatDateTime(sale.sold_at)}</p>
                          <p className="mt-0.5">
                            {sale.items.length} item{sale.items.length === 1 ? "" : "s"}
                          </p>
                        </div>
                        <span className="font-mono text-sm font-semibold text-[#f0f1ed]">
                          {formatCurrency(sale.total_amount)}
                        </span>
                      </div>
                    </button>
                  ))}
                </div>

                {/* Pagination */}
                <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-[#2b302b] pt-4 text-xs text-[#858d80]">
                  <span>
                    Page {historyPage + 1} of {totalPages}
                  </span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={historyPage === 0}
                      onClick={() => setHistoryPage((p) => Math.max(0, p - 1))}
                      className="inline-flex items-center gap-1 rounded-lg border border-[#3d443b] px-3 py-1.5 text-[#c3cdb8] disabled:opacity-40"
                    >
                      <ChevronLeft size={14} />
                      Prev
                    </button>
                    <button
                      type="button"
                      disabled={historyPage + 1 >= totalPages}
                      onClick={() => setHistoryPage((p) => p + 1)}
                      className="inline-flex items-center gap-1 rounded-lg border border-[#3d443b] px-3 py-1.5 text-[#c3cdb8] disabled:opacity-40"
                    >
                      Next
                      <ChevronRight size={14} />
                    </button>
                  </div>
                </div>
              </>
            )}
          </section>
        )}
      </div>

      {/* Modals */}
      {confirmOpen && (
        <ConfirmSaleDialog
          lines={cart}
          invoiceNumber={invoiceNumber}
          previewSubtotal={cartCalculations.subtotalMinor}
          discountMinor={cartCalculations.discountMinor}
          taxMinor={cartCalculations.taxMinor}
          previewTotal={cartCalculations.totalMinor}
          submitting={savingSale}
          errorMessage={saleSubmitError}
          onCancel={() => setConfirmOpen(false)}
          onConfirm={() => void submitConfirmedSale()}
        />
      )}

      {detailOpen && (
        <SaleDetailDialog
          sale={selectedSale}
          loading={detailLoading}
          errorMessage={detailError}
          isOwner={isOwner}
          roleLoaded={roleLoaded}
          onClose={() => {
            setDetailOpen(false);
            setSelectedSale(null);
            setDetailError("");
          }}
          onRequestCancel={(sale) => {
            setCancelError("");
            setCancelTarget(sale);
          }}
        />
      )}

      {cancelTarget && (
        <CancelSaleDialog
          sale={cancelTarget}
          submitting={cancelling}
          errorMessage={cancelError}
          onClose={() => {
            setCancelTarget(null);
            setCancelError("");
          }}
          onConfirm={(reason) => void confirmCancellation(reason)}
        />
      )}
    </div>
  );
}
