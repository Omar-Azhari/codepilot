import type { BillingConfig } from './config.js';

export interface Invoice { id: string; totalMinor: number; currency: string }

export function renderInvoice(inv: Invoice, cfg: BillingConfig): string {
  const major = (inv.totalMinor / 100).toFixed(2);
  return `${cfg.issuer} · ${inv.id} · ${major} ${inv.currency}`;
}
