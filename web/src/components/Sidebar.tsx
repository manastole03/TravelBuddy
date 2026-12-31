import { Moon, Plus, Settings, Sun, Trash2, X } from "lucide-react";
import { shortDate } from "../format";
import type { TripSummary } from "../types";

interface Props {
  trips: TripSummary[];
  current: string | null;
  open: boolean;
  dark: boolean;
  onClose: () => void;
  onNew: () => void;
  onOpen: (id: string) => void;
  onDelete: (trip: TripSummary) => void;
  onSettings: () => void;
  onTheme: () => void;
}

export function Sidebar(props: Props) {
  return (
    <nav className="sidebar" data-open={props.open} aria-label="Your trips">
      <div className="brand">
        <img src="/favicon.svg" width={28} height={28} alt="" />
        TravelBrain
        <button className="icon only-small" onClick={props.onClose} aria-label="Close menu">
          <X size={20} />
        </button>
      </div>
      <button className="button primary" onClick={props.onNew}>
        <Plus size={18} aria-hidden /> New trip
      </button>
      <ul className="trips">
        {props.trips.map((trip) => (
          <li key={trip.id} data-current={trip.id === props.current}>
            <button
              className="trip-link"
              aria-current={trip.id === props.current ? "page" : undefined}
              onClick={() => props.onOpen(trip.id)}
            >
              <span>{trip.title}</span>
              <small>
                {trip.start_date && trip.days
                  ? `${shortDate(trip.start_date)}, ${trip.days} days`
                  : "No plan yet"}
                {trip.shared && ", shared"}
              </small>
            </button>
            <button
              className="icon"
              aria-label={`Delete ${trip.title}`}
              onClick={() => props.onDelete(trip)}
            >
              <Trash2 size={16} />
            </button>
          </li>
        ))}
        {props.trips.length === 0 && <li className="hint">Trips you plan are kept here.</li>}
      </ul>
      <div className="sidebar-foot">
        <button className="button quiet" onClick={props.onSettings}>
          <Settings size={18} aria-hidden /> Settings
        </button>
        <button
          className="icon"
          onClick={props.onTheme}
          aria-label={props.dark ? "Use light theme" : "Use dark theme"}
        >
          {props.dark ? <Sun size={18} /> : <Moon size={18} />}
        </button>
      </div>
    </nav>
  );
}
