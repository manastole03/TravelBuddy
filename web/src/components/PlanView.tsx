import {
  BedDouble, CalendarPlus, Camera, Check, Coffee, Copy, Droplets, ExternalLink, Footprints,
  Link2, MapPin, Plane, Printer, RefreshCw, TrainFront, TriangleAlert, Utensils,
} from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { date, dateRange, duration, money, plural, shortDate } from "../format";
import type { Day, Item, Plan } from "../types";

const TABS = [
  ["days", "Itinerary"],
  ["travel", "Travel and stays"],
  ["budget", "Budget"],
  ["prep", "Before you go"],
] as const;
type Tab = (typeof TABS)[number][0];

const KIND = { see: Camera, do: Footprints, eat: Utensils, travel: TrainFront, rest: Coffee };

interface Props {
  plan: Plan;
  storageKey: string;
  calendarUrl: string | null;
  day: number | null;
  onDay: (day: number | null) => void;
  active: string | null;
  onActive: (id: string | null) => void;
  /** Absent for shared and sample trips, which are read-only. */
  onAsk?: (message: string) => void;
  onShare?: () => void;
  shared?: boolean;
  notify: (message: string) => void;
}

const Out = ({ href, children }: { href: string; children: ReactNode }) => (
  <a href={href} target="_blank" rel="noreferrer">
    {children} <ExternalLink size={13} aria-label="(opens in a new tab)" />
  </a>
);

export function toMarkdown(plan: Plan): string {
  const cost = (n: number) => money(n, plan.budget.currency);
  return [
    `# ${plan.title}`,
    plan.overview,
    ...plan.days.map((d) =>
      [
        `## Day ${d.day}, ${shortDate(d.date)}: ${d.theme}`,
        ...d.items.map((i) => `- **${i.time}** ${i.title}. ${i.detail}`),
      ].join("\n"),
    ),
    ["## Stays", ...plan.stays.map((s) => `- ${s.name}: ${s.reason}`)].join("\n"),
    [
      `## Estimated budget: ${cost(plan.budget.total)}`,
      ...plan.budget.lines.map((l) => `- ${l.label}: ${cost(l.amount)}`),
    ].join("\n"),
    ["## Packing", ...plan.packing.map((p) => `- ${p}`)].join("\n"),
    ["## Tips", ...plan.tips.map((t) => `- ${t}`)].join("\n"),
  ].join("\n\n");
}

export function PlanView(props: Props) {
  const { plan, day } = props;
  const [tab, setTab] = useState<Tab>("days");
  const { brief } = plan;

  useEffect(() => {
    if (props.active) setTab("days");
  }, [props.active]);

  return (
    <article className="plan">
      <header className="plan-head">
        <p className="route">
          {plan.stops.map((s) => s.city).join(" → ")}
        </p>
        <h1>{plan.title}</h1>
        <p className="meta">
          {dateRange(brief.start_date, brief.days)}
          <span>{plural(brief.travelers, "traveller")}</span>
          <span>about {money(plan.budget.total, plan.budget.currency)}</span>
        </p>
        <p className="overview">{plan.overview}</p>
        {brief.assumptions.length > 0 && (
          <details className="assumed">
            <summary>What was assumed</summary>
            <ul>
              {brief.assumptions.map((a) => (
                <li key={a}>{a}</li>
              ))}
            </ul>
          </details>
        )}
        <div className="row actions">
          {props.onShare && (
            <button className="button" onClick={props.onShare}>
              <Link2 size={16} aria-hidden /> {props.shared ? "Shared" : "Share"}
            </button>
          )}
          {props.calendarUrl && (
            <a className="button" href={props.calendarUrl} download="trip.ics">
              <CalendarPlus size={16} aria-hidden /> Add to calendar
            </a>
          )}
          <button
            className="button"
            onClick={() =>
              navigator.clipboard.writeText(toMarkdown(plan)).then(
                () => props.notify("Plan copied"),
                () => props.notify("Your browser blocked copying"),
              )
            }
          >
            <Copy size={16} aria-hidden /> Copy
          </button>
          <button className="button" onClick={() => window.print()}>
            <Printer size={16} aria-hidden /> Print
          </button>
        </div>
      </header>

      <div className="tabs" role="tablist" aria-label="Plan sections">
        {TABS.map(([id, label], index) => (
          <button
            key={id}
            role="tab"
            id={`tab-${id}`}
            aria-selected={tab === id}
            aria-controls={`panel-${id}`}
            tabIndex={tab === id ? 0 : -1}
            onClick={() => setTab(id)}
            onKeyDown={(e) => {
              const move = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
              if (!move) return;
              const next = TABS[(index + move + TABS.length) % TABS.length]![0];
              setTab(next);
              document.getElementById(`tab-${next}`)?.focus();
            }}
          >
            {label}
          </button>
        ))}
      </div>

      <Panel id="days" tab={tab}>
        <div className="day-strip" role="group" aria-label="Show on map">
          <button aria-pressed={day === null} onClick={() => props.onDay(null)}>
            <b>All</b>
            <small>{plan.days.length} days</small>
          </button>
          {plan.days.map((d) => (
            <button key={d.day} aria-pressed={day === d.day} onClick={() => props.onDay(d.day)}>
              <b>{d.day}</b>
              <small>{date(d.date, { weekday: "short", day: "numeric" })}</small>
            </button>
          ))}
        </div>
        {plan.days.map((d) => (
          <DaySection key={d.day} {...props} data={d} hidden={day !== null && day !== d.day} />
        ))}
      </Panel>
      <Panel id="travel" tab={tab}>
        <Travel plan={plan} />
      </Panel>
      <Panel id="budget" tab={tab}>
        <Budget plan={plan} />
      </Panel>
      <Panel id="prep" tab={tab}>
        <Prep plan={plan} storageKey={props.storageKey} />
      </Panel>

      <footer className="credits">
        Places from Wikipedia and Wikivoyage (CC BY-SA) and OpenStreetMap. Weather by Open-Meteo.
        Prices are estimates; check opening hours and entry requirements before you go.
      </footer>
    </article>
  );
}

const Panel = (props: { id: Tab; tab: Tab; children: ReactNode }) => (
  <section
    role="tabpanel"
    id={`panel-${props.id}`}
    aria-labelledby={`tab-${props.id}`}
    hidden={props.id !== props.tab}
  >
    {props.children}
  </section>
);

function DaySection({ data, hidden, plan, ...props }: Props & { data: Day; hidden: boolean }) {
  const { weather } = data;
  const typical = plan.weather.find((w) => w.stop === data.stop)?.kind === "typical";
  return (
    <section className="day" hidden={hidden}>
      <header>
        <span className="sign" aria-hidden>
          {data.day}
        </span>
        <div>
          <h2>
            <span className="sr">Day {data.day}: </span>
            {data.theme}
          </h2>
          <p className="meta">
            {date(data.date, { weekday: "long", day: "numeric", month: "long" })}
            <span>{plan.stops[data.stop - 1]?.city}</span>
            {weather && (
              <span title={typical ? "Average of recent years on this date" : "Forecast"}>
                {typical && "usually "}
                {weather.lo}–{weather.hi}°C
                {weather.rain_mm >= 1 && (
                  <>
                    {" "}
                    <Droplets size={13} aria-label="rain likely" /> {Math.round(weather.rain_mm)} mm
                  </>
                )}
              </span>
            )}
          </p>
        </div>
      </header>
      <ol className="items">
        {data.items.map((item) => (
          <ItemRow
            key={item.id}
            item={item}
            day={data.day}
            currency={plan.budget.currency}
            active={props.active === item.id}
            onActive={props.onActive}
            onAsk={props.onAsk}
          />
        ))}
      </ol>
    </section>
  );
}

function ItemRow(props: {
  item: Item;
  day: number;
  currency: string;
  active: boolean;
  onActive: (id: string | null) => void;
  onAsk?: (message: string) => void;
}) {
  const { item, active } = props;
  const { place } = item;
  const Icon = KIND[item.kind];
  return (
    <li
      id={item.id}
      className="item"
      data-active={active}
      onMouseEnter={() => place && props.onActive(item.id)}
      onMouseLeave={() => props.onActive(null)}
    >
      <time>{item.time}</time>
      <div className="item-body">
        <h3>
          <Icon size={16} aria-hidden /> {item.title}
        </h3>
        <p>{item.detail}</p>
        <p className="item-meta">
          {item.duration_min > 0 && <span>{duration(item.duration_min)}</span>}
          {item.cost > 0 && <span>about {money(item.cost, props.currency)} each</span>}
          {place && (
            <Out
              href={`https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(`${place.name} ${place.lat},${place.lon}`)}`}
            >
              Map
            </Out>
          )}
          {place?.url && <Out href={place.url}>{place.source === "Wikipedia" ? "Wikipedia" : "Website"}</Out>}
          {props.onAsk && item.kind !== "travel" && (
            <button
              className="link"
              onClick={() =>
                props.onAsk!(`Replace “${item.title}” on day ${props.day} with something different nearby.`)
              }
            >
              <RefreshCw size={13} aria-hidden /> Swap
            </button>
          )}
        </p>
      </div>
      {place?.photo && <img key={place.photo} src={place.photo} alt="" loading="lazy" referrerPolicy="no-referrer" />}
    </li>
  );
}

function Travel({ plan }: { plan: Plan }) {
  const { flights } = plan;
  const cash = (n: number) => money(n, plan.budget.currency);
  return (
    <>
      <h2>Getting there</h2>
      {!flights && (
        <p>
          {plan.gaps.includes("flights")
            ? "Route data wasn't available this time."
            : "Say where you're leaving from and flights will be added."}
        </p>
      )}
      {flights?.mode === "ground" && (
        <p>
          {flights.from} to {flights.to} is about {flights.km} km. A train, bus or car will be easier
          than flying.
        </p>
      )}
      {flights?.mode === "air" && (
        <div className="flight">
          <div className="flight-route">
            <span>
              <b>{flights.from.iata}</b>
              {flights.from.city}
            </span>
            <span className="flight-line">
              <Plane size={18} aria-hidden />
              {flights.hours} h{flights.likely_connection && ", likely one stop"}
            </span>
            <span>
              <b>{flights.to.iata}</b>
              {flights.to.city}
            </span>
          </div>
          {flights.return_from.iata !== flights.to.iata && (
            <p>
              Fly home from {flights.return_from.city} ({flights.return_from.iata}) to avoid
              backtracking.
            </p>
          )}
          {flights.fare_low !== null && flights.fare_high !== null && (
            <p>
              Expect roughly {cash(flights.fare_low)} to {cash(flights.fare_high)} per person return.
              This is estimated from distance, not a live fare.
            </p>
          )}
          {flights.airlines.length > 0 && (
            <p>Airlines listed on this route: {flights.airlines.join(", ")}.</p>
          )}
          <a className="button primary" href={flights.search_url} target="_blank" rel="noreferrer">
            See live fares <ExternalLink size={15} aria-hidden />
          </a>
        </div>
      )}
      <h2>Where to stay</h2>
      {plan.stays.length === 0 && <p>No stays were listed near the centre.</p>}
      <ul className="stays">
        {plan.stays.map((stay) => (
          <li key={stay.id}>
            <h3>
              <BedDouble size={16} aria-hidden /> {stay.name}
            </h3>
            <p className="meta">
              {plan.stops[stay.stop - 1]?.city}
              <span>{stay.stars ? `${stay.stars}-star ${stay.type}` : stay.type}</span>
              <span>{stay.km_to_centre} km from centre</span>
            </p>
            <p>{stay.reason}</p>
            <p className="item-meta">
              <Out href={stay.booking_url}>Check rates</Out>
              {stay.url && <Out href={stay.url}>Website</Out>}
            </p>
          </li>
        ))}
      </ul>
    </>
  );
}

function Budget({ plan }: { plan: Plan }) {
  const { budget, brief } = plan;
  const cash = (n: number) => money(n, budget.currency);
  const most = Math.max(...budget.lines.map((l) => l.amount), 1);
  const spare = budget.limit === null ? null : budget.limit - budget.total;
  return (
    <>
      <h2 className="total">{cash(budget.total)}</h2>
      <p className="meta">
        Estimated total for {plural(brief.travelers, "person").replace("persons", "people")}
        {brief.travelers > 1 && <span>{cash(budget.per_person)} each</span>}
        {spare !== null && (
          <span className={spare < 0 ? "problem" : "good"}>
            {cash(Math.abs(spare))} {spare < 0 ? "over" : "under"} your {cash(budget.limit!)} budget
          </span>
        )}
      </p>
      <table className="budget">
        <thead className="sr">
          <tr>
            <th>Category</th>
            <th>Share</th>
            <th>Amount</th>
          </tr>
        </thead>
        <tbody>
          {budget.lines.map((line) => (
            <tr key={line.key} title={`${line.label}: ${cash(line.amount)}, ${Math.round((100 * line.amount) / budget.total)}% of the total`}>
              <th scope="row">
                {line.label}
                <small>{line.basis}</small>
              </th>
              <td className="bar-cell">
                <span className="bar" style={{ width: `${(100 * line.amount) / most}%` }} />
                <span className="sr">{Math.round((100 * line.amount) / budget.total)}%</span>
              </td>
              <td>{cash(line.amount)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!plan.flights && <p className="hint">Travel to your first stop isn't included.</p>}
    </>
  );
}

function Prep({ plan, storageKey }: { plan: Plan; storageKey: string }) {
  const key = `packed:${storageKey}`;
  const [packed, setPacked] = useState<string[]>(() => {
    try {
      return JSON.parse(localStorage.getItem(key) ?? "[]");
    } catch {
      return [];
    }
  });
  const toggle = (item: string) => {
    const next = packed.includes(item) ? packed.filter((p) => p !== item) : [...packed, item];
    setPacked(next);
    localStorage.setItem(key, JSON.stringify(next));
  };
  return (
    <>
      <h2>Packing</h2>
      <ul className="packing">
        {plan.packing.map((item) => (
          <li key={item}>
            <label>
              <input type="checkbox" checked={packed.includes(item)} onChange={() => toggle(item)} />
              <span>{item}</span>
            </label>
          </li>
        ))}
      </ul>
      <h2>Good to know</h2>
      <ul className="tips">
        {plan.tips.map((tip) => (
          <li key={tip}>
            <MapPin size={16} aria-hidden /> {tip}
          </li>
        ))}
      </ul>
      {plan.links.length > 0 && (
        <>
          <h2>Read more</h2>
          <ul className="tips">
            {plan.links.map((link) => (
              <li key={link.url}>
                <Out href={link.url}>{link.title}</Out>
              </li>
            ))}
          </ul>
        </>
      )}
      <h2>How this plan was checked</h2>
      <ul className="tips">
        {plan.checks.map((check) => (
          <li key={check.name}>
            {check.ok ? (
              <Check size={16} className="good" aria-label="Passed" />
            ) : (
              <TriangleAlert size={16} className="problem" aria-label="Needs attention" />
            )}
            <span>
              <b>{check.name}.</b> {check.detail}
            </span>
          </li>
        ))}
      </ul>
    </>
  );
}
