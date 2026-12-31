import { ChevronDown, ListChecks, Map as MapIcon, Menu, SlidersHorizontal } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, run } from "./api";
import { IdeasBoard, StatusBoard } from "./components/Board";
import { Builder } from "./components/Builder";
import { Composer } from "./components/Composer";
import { DeleteDialog, SettingsDialog } from "./components/Dialogs";
import { Markdown } from "./components/Markdown";
import { PlanView } from "./components/PlanView";
import { Sidebar } from "./components/Sidebar";
import type { Config, Message, Plan, RunEvent, Step, Trip, TripSummary } from "./types";

const MapView = lazy(() => import("./components/MapView"));

type Route =
  | { page: "home" }
  | { page: "trip"; id: string }
  | { page: "shared"; token: string }
  | { page: "sample" };

function readRoute(): Route {
  const [, page, id] = location.pathname.split("/");
  if (page === "t" && id) return { page: "trip", id };
  if (page === "s" && id) return { page: "shared", token: id };
  if (page === "sample") return { page: "sample" };
  return { page: "home" };
}

interface Run {
  tripId: string | null;
  message: string;
  steps: Step[];
  text: string;
  active: boolean;
  error: string | null;
}

export default function App() {
  const [route, setRoute] = useState<Route>(readRoute);
  const [config, setConfig] = useState<Config | null>(null);
  const [trips, setTrips] = useState<TripSummary[]>([]);
  const [trip, setTrip] = useState<Trip | null>(null);
  const [readOnly, setReadOnly] = useState<{ key: string; plan: Plan } | null>(null);
  const [problem, setProblem] = useState("");
  const [work, setWork] = useState<Run | null>(null);
  const [draft, setDraft] = useState("");
  const [day, setDay] = useState<number | null>(null);
  const [active, setActive] = useState<string | null>(null);
  const [mapOpen, setMapOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [building, setBuilding] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [deleting, setDeleting] = useState<TripSummary | null>(null);
  const [toast, setToast] = useState("");
  const [dark, setDark] = useState(
    () => (localStorage.getItem("theme") ?? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark",
  );
  const abort = useRef<AbortController | null>(null);

  const go = useCallback((path: string, replace = false) => {
    history[replace ? "replaceState" : "pushState"](null, "", path);
    setRoute(readRoute());
    setMenuOpen(false);
  }, []);
  const refreshTrips = useCallback(() => {
    api.trips().then(setTrips, () => {});
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  }, [dark]);

  useEffect(() => {
    const onPop = () => setRoute(readRoute());
    addEventListener("popstate", onPop);
    // The first call sets the session cookie, so the others must wait for it.
    api
      .config()
      .then((c) => {
        setConfig(c);
        refreshTrips();
      })
      .catch((e: Error) => setProblem(e.message));
    return () => removeEventListener("popstate", onPop);
  }, [refreshTrips]);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(""), 3500);
    return () => clearTimeout(timer);
  }, [toast]);

  // Load whatever the address points at.
  const routeKey = route.page === "trip" ? route.id : route.page === "shared" ? route.token : route.page;
  useEffect(() => {
    let current = true;
    setProblem("");
    setDay(null);
    setActive(null);
    setMapOpen(false);
    setReadOnly(null);
    setTrip((now) => (route.page === "trip" && now?.id === route.id ? now : null));
    const fail = (e: Error) => current && setProblem(e.message);
    if (route.page === "trip" && abort.current === null)
      api.trip(route.id).then((t) => current && setTrip(t), fail);
    if (route.page === "shared")
      api.shared(route.token).then((s) => current && setReadOnly({ key: route.token, plan: s.plan }), fail);
    if (route.page === "sample")
      api.sample().then((plan) => current && setReadOnly({ key: "sample", plan }), fail);
    return () => {
      current = false;
    };
  }, [routeKey]);

  const plan = readOnly?.plan ?? trip?.plan ?? null;
  const title = plan?.title;
  useEffect(() => {
    document.title = title ? `${title} | TravelBuddy` : "TravelBuddy";
  }, [title]);

  const begin = useCallback(
    async (message: string, resume = false) => {
      if (abort.current) return setToast("Another trip is still being planned.");
      if (config && !config.ready) return setSettingsOpen(true);
      const existing = route.page === "trip" ? route.id : undefined;
      const controller = new AbortController();
      abort.current = controller;
      let id: string | null = existing ?? null;
      setProblem("");
      setBuilding(false);
      setWork({ tripId: id, message, steps: [], text: "", active: true, error: null });
      if (!resume) setDraft("");
      const update = (change: (now: Run) => Partial<Run>) =>
        setWork((now) => now && { ...now, ...change(now) });

      const onEvent = (event: RunEvent) => {
        if (event.type === "started") {
          id = event.trip_id;
          update(() => ({ tripId: event.trip_id }));
          if (!existing) go(`/t/${event.trip_id}`);
        } else if (event.type === "step") {
          update((now) => {
            const at = now.steps.findIndex((s) => s.id === event.id);
            return { steps: at < 0 ? [...now.steps, event] : now.steps.with(at, event) };
          });
        } else if (event.type === "token") {
          update((now) => ({ text: now.text + event.text }));
        } else if (event.type === "trip") {
          const { snapshot } = event;
          setTrip((now) => {
            if (now && now.id !== id) return now;
            return {
              id: id!,
              title: snapshot.plan?.title ?? message,
              share_token: now?.share_token ?? null,
              ...snapshot,
            };
          });
        } else if (event.type === "error") {
          update(() => ({ error: event.message }));
        }
      };

      try {
        await run({ message, trip_id: existing, resume }, onEvent, controller.signal);
      } catch (e) {
        if (!controller.signal.aborted) {
          update(() => ({ error: (e as Error).message }));
          if (e instanceof ApiError && e.status === 428) setSettingsOpen(true);
          if (!id || !resume) setDraft((now) => now || message);
        } else if (id) {
          await api.stop(id).catch(() => null);
          // The server saves what was finished before it lets go of the trip.
          let saved: Trip | null = null;
          for (let tries = 0; tries < 12 && (!saved || saved.running); tries++) {
            await new Promise((done) => setTimeout(done, 700));
            saved = await api.trip(id).catch(() => null);
          }
          if (saved) setTrip((now) => (now && now.id !== id ? now : saved));
        }
      } finally {
        abort.current = null;
        update((now) => ({ active: false, steps: now.steps.filter((s) => s.status !== "running") }));
        refreshTrips();
      }
    },
    [config, go, refreshTrips, route],
  );

  const send = (text: string) => void begin(text.trim());

  async function share() {
    if (!trip) return;
    try {
      const { share_token } = await api.share(trip.id, true);
      setTrip({ ...trip, share_token });
      refreshTrips();
      await navigator.clipboard.writeText(`${location.origin}/s/${share_token}`);
      setToast("Link copied. Anyone with it can view this trip.");
    } catch (e) {
      setToast(e instanceof ApiError ? e.message : "Shared. Copy the link below the title.");
    }
  }

  async function unshare() {
    if (!trip) return;
    try {
      await api.share(trip.id, false);
      setTrip({ ...trip, share_token: null });
      refreshTrips();
      setToast("The shared link no longer works");
    } catch (e) {
      setToast((e as Error).message);
    }
  }

  async function remove(target: TripSummary) {
    setDeleting(null);
    try {
      await api.deleteTrip(target.id);
      if (route.page === "trip" && route.id === target.id) go("/");
      setToast("Trip deleted");
    } catch (e) {
      setToast((e as Error).message);
    }
    refreshTrips();
  }

  const mine = work && (route.page === "home" ? work.tripId === null : route.page === "trip" && work.tripId === route.id);
  const live = mine ? work : null;
  const canChat = route.page === "home" || route.page === "trip";
  const select = (itemId: string, itemDay: number) => {
    if (day !== null) setDay(itemDay);
    setActive(itemId);
    setMapOpen(false);
    requestAnimationFrame(() =>
      document.getElementById(itemId)?.scrollIntoView({ block: "center", behavior: "smooth" }),
    );
  };

  const composer = (
    <Composer
      value={draft}
      onChange={setDraft}
      onSend={() => send(draft)}
      onStop={() => abort.current?.abort()}
      running={Boolean(live?.active)}
      maxLength={config?.max_message_chars ?? 2000}
      label={plan ? "Ask about or change this trip" : "Describe your trip"}
      placeholder={live?.active ? "Working on it…" : plan ? "Ask a question, or ask for a change" : "A week in Portugal in June, good food, not too rushed"}
      autoFocus={route.page === "home"}
    />
  );

  return (
    <div className="app" data-map={Boolean(plan)}>
      <Sidebar
        trips={trips}
        current={route.page === "trip" ? route.id : null}
        open={menuOpen}
        dark={dark}
        onClose={() => setMenuOpen(false)}
        onNew={() => {
          go("/");
          setDraft("");
        }}
        onOpen={(id) => go(`/t/${id}`)}
        onDelete={setDeleting}
        onSettings={() => setSettingsOpen(true)}
        onTheme={() => {
          localStorage.setItem("theme", dark ? "light" : "dark");
          setDark(!dark);
        }}
      />
      {menuOpen && <div className="scrim" onClick={() => setMenuOpen(false)} />}

      <main>
        <div className="topbar only-small">
          <button className="icon" onClick={() => setMenuOpen(true)} aria-label="Open menu">
            <Menu size={22} />
          </button>
          <span>TravelBuddy</span>
          {plan && (
            <button className="button" onClick={() => setMapOpen(!mapOpen)}>
              {mapOpen ? <ListChecks size={16} aria-hidden /> : <MapIcon size={16} aria-hidden />}
              {mapOpen ? "Plan" : "Map"}
            </button>
          )}
        </div>

        <div className="scroll">
          {problem && (
            <p className="notice problem" role="alert">
              {problem}
            </p>
          )}

          {route.page === "home" && !live?.active && (
            <div className="home">
              <h1>Where to?</h1>
              <p className="lead">
                Say it the way you'd tell a friend. You'll get a day-by-day plan built from real
                places, weather and routes.
              </p>
              {live?.error && (
                <p className="notice problem" role="alert">
                  {live.error}
                </p>
              )}
              {composer}
              <div className="row">
                <button className="button" aria-expanded={building} onClick={() => setBuilding(!building)}>
                  <SlidersHorizontal size={16} aria-hidden /> Fill in a form instead
                </button>
                <button className="button quiet" onClick={() => go("/sample")}>
                  See a sample trip
                </button>
              </div>
              {building && <Builder onBuild={send} disabled={abort.current !== null} />}
              <IdeasBoard onPick={setDraft} />
            </div>
          )}

          {route.page === "sample" && readOnly && (
            <p className="notice">
              This is a saved example. <button className="link" onClick={() => go("/")}>Plan your own trip</button>
            </p>
          )}
          {trip?.share_token && route.page === "trip" && (
            <p className="notice">
              Shared at <a href={`/s/${trip.share_token}`} target="_blank" rel="noreferrer">{`${location.host}/s/${trip.share_token.slice(0, 8)}…`}</a>{" "}
              <button className="link" onClick={() => void share()}>Copy link</button>{" "}
              <button className="link" onClick={() => void unshare()}>Stop sharing</button>
            </p>
          )}

          {plan && (
            <PlanView
              key={readOnly?.key ?? trip!.id}
              plan={plan}
              storageKey={readOnly?.key ?? trip!.id}
              calendarUrl={
                route.page === "trip" ? `/api/trips/${route.id}/calendar.ics`
                  : route.page === "shared" ? `/api/shared/${route.token}/calendar.ics` : null
              }
              day={day}
              onDay={(d) => {
                setDay(d);
                setActive(null);
              }}
              active={active}
              onActive={setActive}
              onAsk={route.page === "trip" ? send : undefined}
              onShare={route.page === "trip" ? () => void share() : undefined}
              shared={Boolean(trip?.share_token)}
              notify={setToast}
            />
          )}

          {!plan && live && live.steps.length > 0 && (
            <div className="planning">
              <h1>{live.message || "Picking up where you left off"}</h1>
              <StatusBoard steps={live.steps} />
            </div>
          )}
          {route.page === "trip" && !trip && !problem && !live && <p className="hint pad">Opening your trip…</p>}
        </div>

        {canChat && (route.page === "trip" || live?.active) && (
          <div className="dock">
            <Conversation
              messages={trip?.messages ?? []}
              live={live}
              hasPlan={Boolean(plan)}
              resumable={Boolean(trip?.resumable) && !live?.active}
              onResume={() => void begin("", true)}
            />
            {composer}
          </div>
        )}
      </main>

      {plan && (
        <aside className="map-pane" data-open={mapOpen}>
          <Suspense fallback={null}>
            <MapView
              key={readOnly?.key ?? trip!.id}
              plan={plan}
              day={day}
              active={active}
              dark={dark}
              onSelect={select}
            />
          </Suspense>
        </aside>
      )}

      {settingsOpen && config && (
        <SettingsDialog config={config} onConfig={setConfig} onClose={() => setSettingsOpen(false)} />
      )}
      {deleting && (
        <DeleteDialog trip={deleting} onClose={() => setDeleting(null)} onDelete={() => void remove(deleting)} />
      )}
      <div className="toast" role="status" data-show={Boolean(toast)}>
        {toast}
      </div>
    </div>
  );
}

function Conversation(props: {
  messages: Message[];
  live: Run | null;
  hasPlan: boolean;
  resumable: boolean;
  onResume: () => void;
}) {
  const { live } = props;
  const [open, setOpen] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const messages = [...props.messages];
  // While a run is going, the saved conversation doesn't include the new message yet.
  if (live?.active) {
    if (live.message) messages.push({ role: "user", text: live.message });
    if (live.text) messages.push({ role: "assistant", text: live.text });
  }
  // Collapsed, show just the latest question and its answer.
  const lastAsked = messages.findLastIndex((m) => m.role === "user");
  const shown = open ? messages : messages.slice(Math.max(lastAsked, 0));
  const running = live?.active ? live.steps.findLast((s) => s.status === "running") : undefined;

  useEffect(() => {
    end.current?.scrollIntoView({ block: "nearest" });
  }, [messages.length, live?.text, open]);

  // The progress board already shows the request while a first plan is being written.
  if (live?.active && !props.hasPlan && !live.text) return null;
  if (!messages.length && !props.resumable && !live?.error) return null;
  return (
    <section className="conversation" aria-label="Conversation">
      {messages.length > shown.length || open ? (
        <button className="link" aria-expanded={open} onClick={() => setOpen(!open)}>
          <ChevronDown size={15} aria-hidden data-flip={!open} />
          {open ? "Show only the latest" : `Show all ${messages.length} messages`}
        </button>
      ) : null}
      <div className="messages" aria-live="polite">
        {shown.map((m, i) => (
          <div key={i} className="message" data-role={m.role}>
            {m.role === "user" ? m.text : <Markdown text={m.text} />}
          </div>
        ))}
        {props.hasPlan && live?.active && !live.text && (
          <p className="hint working">{running ? `${running.label}…` : "Working…"}</p>
        )}
        <div ref={end} />
      </div>
      {live?.error && !live.active && (
        <p className="problem" role="alert">
          {live.error}
        </p>
      )}
      {props.resumable && (
        <p className="row">
          {!live?.error && <span className="hint">This plan isn't finished.</span>}
          <button className="button primary" onClick={props.onResume}>
            Continue planning
          </button>
        </p>
      )}
    </section>
  );
}
