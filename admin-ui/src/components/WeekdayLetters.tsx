import { WEEKDAY_NAMES, WEEKDAYS } from "../lib/practices";

const LETTERS = ["L", "M", "M", "J", "V", "S", "D"];

/** The week as seven letters, the practice's days in ink and the rest faint. */
export function WeekdayLetters({ days }: { days: number[] }) {
  if (days.length === 0) return <span className="text-muted-foreground">—</span>;
  return (
    <span className="flex gap-0.5 font-mono text-xs">
      <span className="sr-only">{days.map((day) => WEEKDAY_NAMES[day]).join(", ")}</span>
      {WEEKDAYS.map((code, day) => (
        <span
          key={code}
          aria-hidden="true"
          className={days.includes(day) ? "w-4 text-center font-medium" : "w-4 text-center text-muted-foreground/40"}
        >
          {LETTERS[day]}
        </span>
      ))}
    </span>
  );
}
