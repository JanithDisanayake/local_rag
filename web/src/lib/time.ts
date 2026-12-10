const format = new Intl.RelativeTimeFormat("en", { numeric: "auto", style: "short" });

/** "just now", "2 min. ago", "yesterday". */
export function timeAgo(iso: string, now = Date.now()): string {
  const minutes = Math.round((now - new Date(iso).getTime()) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return format.format(-minutes, "minute");
  if (minutes < 60 * 24) return format.format(-Math.round(minutes / 60), "hour");
  return format.format(-Math.round(minutes / (60 * 24)), "day");
}

const DAY = 24 * 60 * 60_000;

/** Split a list, newest first, under "Today", "Yesterday" and so on. */
export function groupByDay<T extends { updated: string | null }>(items: T[], now = new Date()) {
  const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const label = ({ updated }: T) => {
    const time = updated ? new Date(updated).getTime() : 0;
    // Rounded: a day is 23 or 25 hours long when the clocks change.
    const days = time >= midnight ? 0 : Math.round((midnight - new Date(time).setHours(0, 0, 0, 0)) / DAY);
    if (days === 0) return "Today";
    if (days === 1) return "Yesterday";
    return days <= 7 ? "Last 7 days" : "Earlier";
  };
  const groups: { label: string; items: T[] }[] = [];
  for (const item of items) {
    const last = groups.at(-1);
    if (last?.label === label(item)) last.items.push(item);
    else groups.push({ label: label(item), items: [item] });
  }
  return groups;
}
