import type { HostKind } from "../lib/protocol";

/** 16 px line icons, drawn for this HUD so they share its hairline weight. */
const PATHS: Record<HostKind, string> = {
  router: "M2 10h12v4H2z M5 12h.01 M8 12h3 M8 7V10 M5.2 5.4a4 4 0 0 1 5.6 0 M3.2 3.2a6.8 6.8 0 0 1 9.6 0",
  self: "M3 3h10v7H3z M1.5 13h13 M6 6.5l1.6 1.2L11 5",
  computer: "M3 3h10v7H3z M1.5 13h13",
  tv: "M1.5 3h13v8.5h-13z M5 14h6",
  phone: "M5 1.5h6v13H5z M7.5 12.5h1",
  speaker: "M4 1.5h8v13H4z M8 5h.01 M8 12a2 2 0 1 0 0-4 2 2 0 0 0 0 4z",
  light: "M8 1.5a4.3 4.3 0 0 0-2.3 8V11h4.6V9.5a4.3 4.3 0 0 0-2.3-8z M6.2 13.5h3.6",
  smart: "M8 10a2 2 0 1 0 0-4 2 2 0 0 0 0 4z M8 1.5V4 M8 12v2.5 M1.5 8H4 M12 8h2.5",
  printer: "M4.5 6V2h7v4 M2 6h12v5.5H2z M4.5 9.5h7V14h-7z",
  unknown: "M8 3.5l4.5 4.5L8 12.5 3.5 8z",
};

export const Glyph = ({ kind }: { kind: HostKind }) => (
  <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
    <path d={PATHS[kind]} />
  </svg>
);
