type Props = {
  className?: string;
};

const stroke = {
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.75,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
};

export function SunIcon({ className }: Props) {
  return (
    <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" className={className}>
      <circle cx="8" cy="8" r="3" {...stroke} />
      <path d="M8 1.5v1.5M8 13v1.5M1.5 8H3M13 8h1.5M3.2 3.2l1.1 1.1M11.7 11.7l1.1 1.1M3.2 12.8l1.1-1.1M11.7 4.3l1.1-1.1" {...stroke} />
    </svg>
  );
}

export function MoonIcon({ className }: Props) {
  return (
    <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" className={className}>
      <path d="M13 9.2A5.2 5.2 0 1 1 6.8 3 4.1 4.1 0 0 0 13 9.2Z" {...stroke} />
    </svg>
  );
}

export function EyeIcon({ className }: Props) {
  return (
    <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" className={className}>
      <path d="M1.5 8s2.5-4.5 6.5-4.5S14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8Z" {...stroke} />
      <circle cx="8" cy="8" r="2" {...stroke} />
    </svg>
  );
}

export function EyeOffIcon({ className }: Props) {
  return (
    <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" className={className}>
      <path d="M6.1 6.1A2 2 0 0 0 8 10a2 2 0 0 0 1.9-3.9M3.4 3.4 12.6 12.6" {...stroke} />
      <path d="M4.3 4.6C2.6 5.7 1.5 8 1.5 8s2.5 4.5 6.5 4.5c1 0 1.9-.2 2.7-.6M11.7 11.2c1.4-1 2.8-2.6 2.8-3.2 0 0-2.5-4.5-6.5-4.5-.5 0-1 .1-1.4.2" {...stroke} />
    </svg>
  );
}
