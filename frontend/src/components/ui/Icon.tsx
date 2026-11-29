/** A handful of line icons drawn for this app; no icon library (decision 50). */
const PATHS = {
  alert: "M10 6v5m0 3v.01M10 2.5 18 17H2L10 2.5Z",
  arrowDown: "M10 3.5v13m0 0 5-5m-5 5-5-5",
  arrowLeft: "M16.5 10h-13m0 0 5 5m-5-5 5-5",
  arrowRight: "M3.5 10h13m0 0-5-5m5 5-5 5",
  check: "m4 10.5 4 4 8-9",
  clock: "M10 5.5V10l3 2m4.5-2a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0Z",
  close: "m5 5 10 10M15 5 5 15",
  info: "M10 9v5m0-8v.01M17.5 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0Z",
  mic: "M10 2.5a2.5 2.5 0 0 1 2.5 2.5v4.5a2.5 2.5 0 0 1-5 0V5A2.5 2.5 0 0 1 10 2.5ZM4.5 9.5a5.5 5.5 0 0 0 11 0M10 15v2.5",
  person: "M10 10.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7Zm-6.5 6.5c.8-3.2 3.4-5 6.5-5s5.7 1.8 6.5 5",
  phoneEnd: "M3 12.5c4-4 10-4 14 0l-2 2-2.5-1.2v-1.8a8 8 0 0 0-5 0v1.8L5 14.5l-2-2Z",
  send: "m3 10 14-6.5-4.5 13-2.5-5-7-1.5Z",
  shield: "M10 2.5 16.5 5v4.5c0 4-2.7 6.8-6.5 8-3.8-1.2-6.5-4-6.5-8V5L10 2.5Zm-3 7.5 2 2 4-4",
  book: "M10 5.5C8.5 4 6 3.5 3 4v11c3-.5 5.5 0 7 1.5 1.5-1.5 4-2 7-1.5V4c-3-.5-5.5 0-7 1.5Zm0 0V16",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, className }: { name: IconName; className?: string | undefined }) {
  return (
    <svg
      className={className}
      viewBox="0 0 20 20"
      width="1.15em"
      height="1.15em"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      style={{ flex: "none" }}
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
