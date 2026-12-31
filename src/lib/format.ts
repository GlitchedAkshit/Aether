const GB = 1024 ** 3;

export const percent = (v: number) => `${Math.round(v)}%`;
export const gigabytes = (used: number, total: number) => `${(used / GB).toFixed(1)} / ${(total / GB).toFixed(1)} GB`;

export function rate(bytes: number): string {
  if (bytes >= 1e6) return `${(bytes / 1e6).toFixed(1)} MB/s`;
  if (bytes >= 1e3) return `${(bytes / 1e3).toFixed(0)} kB/s`;
  return `${Math.round(bytes)} B/s`;
}
