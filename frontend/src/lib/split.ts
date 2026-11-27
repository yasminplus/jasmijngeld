// cent-exact split math for the group expense form.
//
// The backend computes the stored shares itself (split/services.py);
// these helpers mirror its rules so the live preview shows exactly
// what a save will produce:
// - shares are computed in integer cents, never in floats
// - every member gets floor(share); leftover cents go one each to the
//   members with the largest fractional remainder, ties broken by the
//   order the caller passes (the backend sorts members by id, so the
//   form always passes ids ascending)
// - decimal input accepts the comma decimal the UI uses ("18,50")

// "18,50" | "18.50" -> 1850, else null; at most two decimals, which
// is what the backend's Decimal fields accept
export function toCents(value: string): number | null {
  const normalized = value.trim().replace(',', '.');
  if (!/^\d+(\.\d{1,2})?$/.test(normalized)) return null;
  const cents = Math.round(Number(normalized) * 100);
  return Number.isFinite(cents) ? cents : null;
}

// 1850 -> "18.50", the dot string the backend's Decimal expects
export function centsToDecimal(cents: number): string {
  const sign = cents < 0 ? '-' : '';
  const abs = Math.abs(cents);
  return `${sign}${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, '0')}`;
}

// proportional split of totalCents over weights (all >= 0, at least
// one > 0): floor share per entry, then leftover cents one each by
// largest fractional remainder, ties by index. Returns cents per
// entry, summing exactly to totalCents (or all 0 when every weight is 0)
export function distributeCents(totalCents: number, weights: number[]): number[] {
  const sum = weights.reduce((total, weight) => total + weight, 0);
  if (weights.length === 0 || sum <= 0) return weights.map(() => 0);

  const exact = weights.map(weight => (totalCents * weight) / sum);
  const shares = exact.map(value => Math.floor(value));
  let left = totalCents - shares.reduce((total, share) => total + share, 0);

  const order = exact
    .map((value, index) => ({ index, frac: value - Math.floor(value) }))
    .sort((a, b) => b.frac - a.frac || a.index - b.index);
  for (const { index } of order) {
    if (left <= 0) break;
    shares[index] += 1;
    left -= 1;
  }
  return shares;
}
