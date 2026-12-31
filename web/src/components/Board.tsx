import { ArrowUpRight, Check, LoaderCircle, TriangleAlert } from "lucide-react";
import type { Step } from "../types";

const IDEAS = [
  {
    to: "Rome + Florence",
    days: "5 days",
    note: "Food and Renaissance art",
    prompt:
      "Relaxed 5 day trip to Rome and Florence in September for two, we love food and Renaissance art",
  },
  {
    to: "Kyoto",
    days: "6 days",
    note: "Temples, gardens, autumn leaves",
    prompt: "6 days in Kyoto in November for two, temples, gardens and good ramen, balanced pace",
  },
  {
    to: "Lisbon",
    days: "4 days",
    note: "Viewpoints and seafood",
    prompt: "4 days in Lisbon in May for two, mid-range, we love viewpoints and seafood",
  },
  {
    to: "Mexico City",
    days: "5 days",
    note: "Museums and street food on a budget",
    prompt: "5 days in Mexico City in February, solo, on a budget, museums and street food",
  },
];

export function IdeasBoard({ onPick }: { onPick: (prompt: string) => void }) {
  return (
    <section className="board" aria-label="Trip ideas">
      <header className="board-head">
        <ArrowUpRight aria-hidden /> Departures
      </header>
      <ul>
        {IDEAS.map((idea) => (
          <li key={idea.to}>
            <button className="board-row" onClick={() => onPick(idea.prompt)}>
              <span className="board-main">{idea.to}</span>
              <span className="board-note">{idea.note}</span>
              <span className="board-side">{idea.days}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

const ICONS = { running: LoaderCircle, done: Check, failed: TriangleAlert };
const WORDS = { running: "Working", done: "Done", failed: "Stopped" };

export function StatusBoard({ steps }: { steps: Step[] }) {
  return (
    <section className="board" aria-label="Planning progress">
      <header className="board-head">
        <ArrowUpRight aria-hidden /> Planning your trip
      </header>
      <ul aria-live="polite">
        {steps.map((step) => {
          const Icon = ICONS[step.status];
          return (
            <li key={step.id} className="board-row" data-status={step.status}>
              <span className="board-main">{step.label}</span>
              <span className="board-note">{step.detail}</span>
              <span className="board-side">
                <Icon size={15} aria-hidden /> {WORDS[step.status]}
              </span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
