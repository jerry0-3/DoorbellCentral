const LOCAL_DT_FORMATTER = new Intl.DateTimeFormat("pl-PL", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

/**
 * Converts an ISO-8601 UTC timestamp from the backend into the user's local timezone string.
 */
export function formatLocalDateTime(isoUtc: string | null | undefined): string {
  if (!isoUtc) return "—";
  const normalized =
    isoUtc.endsWith("Z") || /[+-]\d{2}:\d{2}$/.test(isoUtc) ? isoUtc : `${isoUtc}Z`;
  const dt = new Date(normalized);
  if (Number.isNaN(dt.getTime())) {
    return isoUtc;
  }
  return LOCAL_DT_FORMATTER.format(dt);
}
