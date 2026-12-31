const parse = (iso: string) => new Date(`${iso}T12:00:00`);

export const date = (iso: string, options: Intl.DateTimeFormatOptions) =>
  parse(iso).toLocaleDateString(undefined, options);

export const shortDate = (iso: string) => date(iso, { day: "numeric", month: "short" });

export function dateRange(start: string, days: number): string {
  const end = parse(start);
  end.setDate(end.getDate() + days - 1);
  const format = new Intl.DateTimeFormat(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
  return format.formatRange(parse(start), end);
}

export function money(amount: number, currency: string): string {
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency,
      maximumFractionDigits: 0,
    }).format(amount);
  } catch {
    return `${Math.round(amount)} ${currency}`;
  }
}

export function duration(minutes: number): string {
  if (minutes < 60) return `${minutes} min`;
  const rest = minutes % 60;
  return `${Math.floor(minutes / 60)} h${rest ? ` ${rest} min` : ""}`;
}

export const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
