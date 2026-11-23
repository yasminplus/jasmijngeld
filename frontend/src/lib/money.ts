// per-currency money formatting for the group screens.
// amounts arrive as decimal strings from the backend ("18.50").
export function formatMoney(amount: number | string, currency: string): string {
  const value = typeof amount === 'string' ? Number(amount) : amount;
  if (!Number.isFinite(value)) return '—';
  return new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(value);
}

// signed variant for balance rows: "+€42,10" / "−€90.000" / "€0,00"
// (uses the real minus sign, not a hyphen)
export function formatSignedMoney(amount: number | string, currency: string): string {
  const value = typeof amount === 'string' ? Number(amount) : amount;
  const formatted = formatMoney(Math.abs(value), currency);
  if (!Number.isFinite(value) || value === 0) return formatted;
  return (value > 0 ? '+' : '−') + formatted;
}
