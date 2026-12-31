import { X } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { Config, TripSummary } from "../types";

function Dialog(props: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current!;
    if (!el.open) el.showModal();
    return () => el.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={props.title}
      onCancel={(e) => {
        e.preventDefault();
        props.onClose();
      }}
      onClick={(e) => e.target === e.currentTarget && props.onClose()}
    >
      <div className="dialog-body">
        <header>
          <h2>{props.title}</h2>
          <button className="icon" onClick={props.onClose} aria-label="Close">
            <X size={20} />
          </button>
        </header>
        {props.children}
      </div>
    </dialog>
  );
}

export function SettingsDialog(props: {
  config: Config;
  onConfig: (config: Config) => void;
  onClose: () => void;
}) {
  const { config } = props;
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function apply(change: Promise<Config>) {
    setBusy(true);
    setError("");
    try {
      props.onConfig(await change);
      setKey("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const status =
    config.key_source === "session"
      ? "Using the key you entered. It is kept in the server's memory for up to 12 hours."
      : config.key_source === "server"
        ? "Using the key set on the server. Enter your own to use it instead."
        : "No key yet. Create a free one at console.groq.com/keys.";

  return (
    <Dialog title="Settings" onClose={props.onClose}>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          void apply(api.saveKey(key));
        }}
      >
        <label>
          Groq API key
          <input
            type="password"
            autoComplete="off"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder="gsk_…"
            minLength={8}
            required
          />
        </label>
        <p className="hint">{status}</p>
        {error && (
          <p className="problem" role="alert">
            {error}
          </p>
        )}
        <div className="row">
          <button className="button primary" disabled={busy}>
            {busy ? "Checking…" : "Save key"}
          </button>
          {config.key_source === "session" && (
            <button
              type="button"
              className="button"
              disabled={busy}
              onClick={() => void apply(api.forgetKey())}
            >
              Forget my key
            </button>
          )}
        </div>
      </form>
      <dl className="facts">
        <dt>Planning model</dt>
        <dd>{config.models.planner}</dd>
        <dt>Chat model</dt>
        <dd>{config.models.chat}</dd>
        <dt>Web search</dt>
        <dd>{config.web_search ? "On" : "Off, needs TAVILY_API_KEY"}</dd>
        <dt>Airline lookup</dt>
        <dd>{config.airline_lookup ? "On" : "Off, needs AVIATIONSTACK_API_KEY"}</dd>
        <dt>Saved trips</dt>
        <dd>{config.saves_trips ? "Kept in the database" : "Lost on restart, needs DATABASE_URL"}</dd>
      </dl>
    </Dialog>
  );
}

export function DeleteDialog(props: {
  trip: TripSummary;
  onDelete: () => void;
  onClose: () => void;
}) {
  return (
    <Dialog title="Delete this trip?" onClose={props.onClose}>
      <p>
        “{props.trip.title}” and its conversation will be removed for good.
        {props.trip.shared && " Its shared link will stop working."}
      </p>
      <div className="row">
        <button className="button danger" onClick={props.onDelete}>
          Delete trip
        </button>
        <button className="button" onClick={props.onClose}>
          Keep it
        </button>
      </div>
    </Dialog>
  );
}
