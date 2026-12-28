"use client";

import { useState } from "react";
import { AlertTriangle, CheckCircle2, Loader2, ReceiptText, RotateCcw, X } from "lucide-react";
import {
  type CartLine,
  type SaleDetail,
  type SaleStatus,
  formatCurrency,
  formatDateTime,
  formatDecimalValue,
  formatMinorUnits,
  multiplyMinorUnits,
  parseToMinorUnits,
} from "@/lib/sales/types";

export function SaleStatusBadge({ status }: { status: SaleStatus }) {
  const styles: Record<SaleStatus, string> = {
    completed: "border-[#46563f] bg-[#222b1f] text-[#b7c7a7]",
    cancelled: "border-[#63473a] bg-[#281e1a] text-[#d3a588]",
    voided: "border-[#5d4f38] bg-[#262119] text-[#d2ba87]",
    refunded: "border-[#4a5258] bg-[#1e2326] text-[#b1bec6]",
  };
  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[10px] font-semibold tracking-wider uppercase ${styles[status]}`}
    >
      {status}
    </span>
  );
}

function ModalShell({
  title,
  subtitle,
  onClose,
  maxWidth = "max-w-2xl",
  children,
}: {
  title: string;
  subtitle?: string;
  onClose: () => void;
  maxWidth?: string;
  children: React.ReactNode;
}) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/75 p-0 sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onClick={onClose}
    >
      <div
        className={`flex max-h-[92vh] w-full ${maxWidth} flex-col rounded-t-2xl border border-[#343a33] bg-[#161916] text-[#e8eae4] shadow-2xl sm:rounded-2xl`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-[#2b302b] px-5 py-4">
          <div className="min-w-0">
            <h2 className="text-base font-semibold !tracking-normal text-[#f0f1ed]">{title}</h2>
            {subtitle && <p className="mt-1 text-xs text-[#858d80]">{subtitle}</p>}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close dialog"
            className="rounded-lg border border-[#343a33] p-1.5 text-[#a2a89e] transition hover:bg-[#232822] hover:text-white"
          >
            <X size={16} />
          </button>
        </div>
        <div className="overflow-y-auto px-5 py-4">{children}</div>
      </div>
    </div>
  );
}

export function ConfirmSaleDialog({
  lines,
  invoiceNumber,
  previewSubtotal,
  discountMinor,
  taxMinor,
  previewTotal,
  submitting,
  errorMessage,
  onCancel,
  onConfirm,
}: {
  lines: CartLine[];
  invoiceNumber: string;
  previewSubtotal: bigint;
  discountMinor: bigint;
  taxMinor: bigint;
  previewTotal: bigint;
  submitting: boolean;
  errorMessage: string;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  return (
    <ModalShell
      title="Confirm & Save Sale"
      subtitle="Review the line items before recording this transaction."
      onClose={submitting ? () => {} : onCancel}
      maxWidth="max-w-xl"
    >
      <div className="space-y-4">
        {errorMessage && (
          <div className="flex items-start gap-2.5 rounded-xl border border-[#6b483b] bg-[#2a1f1a] px-3.5 py-3 text-xs text-[#e0b296]">
            <AlertTriangle size={15} className="mt-0.5 shrink-0" />
            <span>{errorMessage}</span>
          </div>
        )}

        <div className="rounded-xl border border-[#2b302b] bg-[#121512] p-3 text-xs text-[#a4aaa0]">
          <div className="flex items-center justify-between gap-2">
            <span>Invoice number</span>
            <span className="font-mono text-[#e8eae4]">
              {invoiceNumber.trim() || "Auto-generated on save"}
            </span>
          </div>
        </div>

        <div className="overflow-x-auto rounded-xl border border-[#2b302b]">
          <table className="w-full min-w-[420px] text-left text-xs">
            <thead className="border-b border-[#2b302b] bg-[#121512] text-[10px] tracking-wider text-[#858d80]">
              <tr>
                <th className="px-3 py-2.5 font-medium">ITEM</th>
                <th className="px-3 py-2.5 text-right font-medium">QTY</th>
                <th className="px-3 py-2.5 text-right font-medium">UNIT PRICE</th>
                <th className="px-3 py-2.5 text-right font-medium">EST. TOTAL</th>
              </tr>
            </thead>
            <tbody>
              {lines.map((line) => {
                const qtyMinor = parseToMinorUnits(line.quantity) ?? BigInt(0);
                const priceMinor = parseToMinorUnits(line.unitPrice) ?? BigInt(0);
                const lineMinor = multiplyMinorUnits(qtyMinor, priceMinor);
                return (
                  <tr key={line.lineId} className="border-b border-[#232823] last:border-0">
                    <td className="px-3 py-2.5">
                      <p className="font-medium text-[#e8eae4]">{line.product.name}</p>
                      <p className="font-mono text-[10px] text-[#858d80]">{line.product.sku}</p>
                    </td>
                    <td className="px-3 py-2.5 text-right font-mono text-[#c8cec3]">
                      {formatDecimalValue(line.quantity)}
                    </td>
                    <td className="px-3 py-2.5 text-right font-mono text-[#c8cec3]">
                      {formatCurrency(priceMinor)}
                    </td>
                    <td className="px-3 py-2.5 text-right font-mono font-medium text-[#e8eae4]">
                      {formatCurrency(lineMinor)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div className="space-y-2 rounded-xl border border-[#2b302b] bg-[#121512] p-3.5 text-xs">
          <div className="flex justify-between text-[#a4aaa0]">
            <span>Preview subtotal</span>
            <span className="font-mono text-[#e8eae4]">{formatCurrency(previewSubtotal)}</span>
          </div>
          <div className="flex justify-between text-[#a4aaa0]">
            <span>Discount</span>
            <span className="font-mono text-[#c4ae7c]">-{formatCurrency(discountMinor)}</span>
          </div>
          <div className="flex justify-between text-[#a4aaa0]">
            <span>Tax</span>
            <span className="font-mono text-[#e8eae4]">{formatCurrency(taxMinor)}</span>
          </div>
          <div className="flex justify-between border-t border-[#2b302b] pt-2.5 text-sm font-semibold text-[#f0f1ed]">
            <span>Estimated total</span>
            <span className="font-mono text-[#a9b89a]">{formatCurrency(previewTotal)}</span>
          </div>
        </div>

        <p className="text-[11px] leading-relaxed text-[#858d80]">
          Saving this sale validates stock on the server, calculates the authoritative
          total on the backend, and deducts inventory atomically in the stock ledger.
        </p>

        <div className="flex flex-col-reverse gap-2 pt-1 sm:flex-row sm:justify-end">
          <button
            type="button"
            disabled={submitting}
            onClick={onCancel}
            className="rounded-xl border border-[#3d443b] px-4 py-2.5 text-xs font-medium text-[#c3cdb8] transition hover:bg-[#232822] disabled:opacity-50"
          >
            Back to edit
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={onConfirm}
            className="inline-flex items-center justify-center gap-2 rounded-xl bg-[#b5c2a8] px-5 py-2.5 text-xs font-semibold text-[#182017] transition hover:bg-[#c5d1b9] disabled:opacity-50"
          >
            {submitting ? (
              <>
                <Loader2 size={14} className="animate-spin" />
                Saving sale...
              </>
            ) : (
              <>
                <CheckCircle2 size={14} />
                Confirm &amp; record sale
              </>
            )}
          </button>
        </div>
      </div>
    </ModalShell>
  );
}

export function SaleDetailDialog({
  sale,
  loading,
  errorMessage,
  isOwner,
  roleLoaded,
  onClose,
  onRequestCancel,
}: {
  sale: SaleDetail | null;
  loading: boolean;
  errorMessage: string;
  isOwner: boolean;
  roleLoaded: boolean;
  onClose: () => void;
  onRequestCancel: (sale: SaleDetail) => void;
}) {
  return (
    <ModalShell
      title={sale ? `Invoice ${sale.invoice_number || sale.receipt_number || sale.id.slice(0, 8)}` : "Transaction Details"}
      subtitle={sale ? `Recorded ${formatDateTime(sale.sold_at)}` : undefined}
      onClose={onClose}
      maxWidth="max-w-3xl"
    >
      {loading ? (
        <div className="flex items-center justify-center gap-2 py-12 text-sm text-[#858d80]">
          <Loader2 size={16} className="animate-spin" />
          Loading transaction details...
        </div>
      ) : errorMessage ? (
        <div className="rounded-xl border border-[#6b483b] bg-[#2a1f1a] px-4 py-3 text-xs text-[#e0b296]">
          {errorMessage}
        </div>
      ) : sale ? (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#2b302b] bg-[#121512] p-4">
            <div className="flex flex-wrap items-center gap-3">
              <span className="grid h-9 w-9 place-items-center rounded-xl bg-[#20251f] text-[#a9b89a]">
                <ReceiptText size={16} />
              </span>
              <div>
                <p className="font-mono text-sm font-semibold text-[#f0f1ed]">
                  {sale.invoice_number || sale.receipt_number || sale.id}
                </p>
                <p className="text-[11px] text-[#858d80]">ID: {sale.id}</p>
              </div>
            </div>
            <SaleStatusBadge status={sale.status} />
          </div>

          {sale.status === "cancelled" && (
            <div className="rounded-xl border border-[#63473a] bg-[#231b17] px-4 py-3 text-xs text-[#d9b399]">
              <p className="font-semibold">
                Cancelled {sale.cancelled_at ? `on ${formatDateTime(sale.cancelled_at)}` : ""}
              </p>
              {sale.cancel_reason && <p className="mt-1 text-[#c7a189]">Reason: {sale.cancel_reason}</p>}
              <p className="mt-1 text-[11px] text-[#a88976]">
                Original transaction records were preserved and reversing stock movements were recorded.
              </p>
            </div>
          )}

          <div>
            <h3 className="mb-2 text-xs font-semibold tracking-wider text-[#a9b89a] uppercase">
              Line Items ({sale.items.length})
            </h3>
            <div className="overflow-x-auto rounded-xl border border-[#2b302b]">
              <table className="w-full min-w-[500px] text-left text-xs">
                <thead className="border-b border-[#2b302b] bg-[#121512] text-[10px] tracking-wider text-[#858d80]">
                  <tr>
                    <th className="px-3 py-2.5 font-medium">PRODUCT</th>
                    <th className="px-3 py-2.5 font-medium">SKU</th>
                    <th className="px-3 py-2.5 text-right font-medium">QTY</th>
                    <th className="px-3 py-2.5 text-right font-medium">UNIT PRICE</th>
                    <th className="px-3 py-2.5 text-right font-medium">LINE TOTAL</th>
                  </tr>
                </thead>
                <tbody>
                  {sale.items.map((item) => (
                    <tr key={item.id} className="border-b border-[#232823] last:border-0">
                      <td className="px-3 py-2.5 font-medium text-[#e8eae4]">
                        {item.product_name || "Product"}
                      </td>
                      <td className="px-3 py-2.5 font-mono text-[#9ba296]">
                        {item.product_sku || "—"}
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono text-[#c8cec3]">
                        {formatDecimalValue(item.quantity)}
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono text-[#c8cec3]">
                        {formatCurrency(item.unit_price)}
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono font-medium text-[#e8eae4]">
                        {formatCurrency(item.line_total)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="ml-auto w-full max-w-xs space-y-1.5 rounded-xl border border-[#2b302b] bg-[#121512] p-3.5 text-xs">
            <div className="flex justify-between text-[#a4aaa0]">
              <span>Subtotal</span>
              <span className="font-mono text-[#e8eae4]">{formatCurrency(sale.subtotal)}</span>
            </div>
            <div className="flex justify-between text-[#a4aaa0]">
              <span>Discount</span>
              <span className="font-mono text-[#c4ae7c]">-{formatCurrency(sale.discount)}</span>
            </div>
            <div className="flex justify-between text-[#a4aaa0]">
              <span>Tax</span>
              <span className="font-mono text-[#e8eae4]">{formatCurrency(sale.tax)}</span>
            </div>
            <div className="flex justify-between border-t border-[#2b302b] pt-2 text-sm font-semibold text-[#f0f1ed]">
              <span>Total paid</span>
              <span className="font-mono text-[#a9b89a]">{formatCurrency(sale.total_amount)}</span>
            </div>
          </div>

          <div>
            <h3 className="mb-2 text-xs font-semibold tracking-wider text-[#a9b89a] uppercase">
              Inventory Ledger Movements ({sale.movements.length})
            </h3>
            {sale.movements.length === 0 ? (
              <p className="rounded-xl border border-[#2b302b] bg-[#121512] px-3 py-3 text-xs text-[#858d80]">
                No linked inventory movements found.
              </p>
            ) : (
              <div className="overflow-x-auto rounded-xl border border-[#2b302b]">
                <table className="w-full min-w-[520px] text-left text-xs">
                  <thead className="border-b border-[#2b302b] bg-[#121512] text-[10px] tracking-wider text-[#858d80]">
                    <tr>
                      <th className="px-3 py-2.5 font-medium">TYPE</th>
                      <th className="px-3 py-2.5 text-right font-medium">DELTA</th>
                      <th className="px-3 py-2.5 font-medium">NOTES</th>
                      <th className="px-3 py-2.5 text-right font-medium">RECORDED</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sale.movements.map((mv) => {
                      const isPositive = (parseToMinorUnits(mv.quantity) ?? BigInt(0)) > BigInt(0);
                      return (
                        <tr key={mv.id} className="border-b border-[#232823] last:border-0">
                          <td className="px-3 py-2.5 font-mono uppercase text-[#c8cec3]">
                            {mv.movement_type}
                          </td>
                          <td
                            className={`px-3 py-2.5 text-right font-mono font-semibold ${
                              isPositive ? "text-[#a9b89a]" : "text-[#d3a588]"
                            }`}
                          >
                            {isPositive ? "+" : ""}
                            {formatDecimalValue(mv.quantity)}
                          </td>
                          <td className="px-3 py-2.5 text-[#9ba296]">{mv.notes || mv.reference_type || "—"}</td>
                          <td className="px-3 py-2.5 text-right text-[#858d80]">
                            {formatDateTime(mv.created_at)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#2b302b] pt-4">
            <div className="text-[11px] text-[#858d80]">
              {sale.status === "completed" && roleLoaded && !isOwner
                ? "Only business owners can cancel completed sales."
                : "Authoritative totals & ledger entries loaded from backend."}
            </div>
            <div className="flex gap-2">
              {sale.status === "completed" && isOwner && (
                <button
                  type="button"
                  onClick={() => onRequestCancel(sale)}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-[#6b483b] bg-[#281e1a] px-4 py-2 text-xs font-semibold text-[#dfb297] transition hover:bg-[#352620]"
                >
                  <RotateCcw size={13} />
                  Cancel sale
                </button>
              )}
              <button
                type="button"
                onClick={onClose}
                className="rounded-xl border border-[#3d443b] px-4 py-2 text-xs font-medium text-[#c3cdb8] transition hover:bg-[#232822]"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </ModalShell>
  );
}

export function CancelSaleDialog({
  sale,
  submitting,
  errorMessage,
  onClose,
  onConfirm,
}: {
  sale: SaleDetail;
  submitting: boolean;
  errorMessage: string;
  onClose: () => void;
  onConfirm: (reason: string) => void;
}) {
  const [reason, setReason] = useState("");
  const totalUnits = sale.items.reduce(
    (sum, item) => sum + (parseToMinorUnits(item.quantity) ?? BigInt(0)),
    BigInt(0)
  );

  return (
    <ModalShell
      title="Cancel Completed Sale"
      subtitle={`Invoice ${sale.invoice_number || sale.receipt_number || sale.id.slice(0, 8)}`}
      onClose={submitting ? () => {} : onClose}
      maxWidth="max-w-lg"
    >
      <div className="space-y-4">
        <div className="flex items-start gap-2.5 rounded-xl border border-[#5d4f38] bg-[#221d15] p-3.5 text-xs leading-relaxed text-[#d9c396]">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" />
          <div>
            <p className="font-semibold text-[#e6d2aa]">Stock restoration &amp; audit trail</p>
            <p className="mt-1">
              Cancelling this sale will <strong>not</strong> delete the invoice or its
              original ledger entries. It marks the sale as <span className="font-mono">cancelled</span>{" "}
              and creates reversing <span className="font-mono">return</span> movements restoring{" "}
              <strong>{formatDecimalValue(formatMinorUnits(totalUnits))}</strong> units back to inventory.
            </p>
          </div>
        </div>

        {errorMessage && (
          <div className="rounded-xl border border-[#6b483b] bg-[#2a1f1a] px-3.5 py-2.5 text-xs text-[#e0b296]">
            {errorMessage}
          </div>
        )}

        <label className="block space-y-1.5">
          <span className="text-xs font-medium text-[#c3cdb8]">Cancellation reason (optional)</span>
          <textarea
            rows={3}
            maxLength={500}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="e.g. Customer returned unopened items"
            className="w-full rounded-xl border border-[#343a33] bg-[#1b1f1c] px-3 py-2.5 text-xs text-[#edf0e9] outline-none placeholder:text-[#777e75] focus:border-[#78866e]"
          />
          <span className="block text-right text-[10px] text-[#777e75]">{reason.length}/500</span>
        </label>

        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="rounded-xl border border-[#3d443b] px-4 py-2.5 text-xs font-medium text-[#c3cdb8] transition hover:bg-[#232822] disabled:opacity-50"
          >
            Keep sale
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={() => onConfirm(reason)}
            className="inline-flex items-center justify-center gap-2 rounded-xl border border-[#7c5141] bg-[#8d523d] px-4 py-2.5 text-xs font-semibold text-[#fdf2ec] transition hover:bg-[#a05e46] disabled:opacity-50"
          >
            {submitting ? (
              <>
                <Loader2 size={14} className="animate-spin" />
                Cancelling...
              </>
            ) : (
              <>
                <RotateCcw size={14} />
                Confirm cancellation
              </>
            )}
          </button>
        </div>
      </div>
    </ModalShell>
  );
}
