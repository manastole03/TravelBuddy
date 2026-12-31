import { useState } from "react";

const INTERESTS = ["Food", "History", "Art", "Nature", "Nightlife", "Shopping", "Beaches", "Family"];
const CURRENCIES = ["USD", "EUR", "GBP", "INR", "CAD", "AUD", "JPY"];

/** A form for people who would rather fill in fields than write a sentence. */
export function Builder({ onBuild, disabled }: { onBuild: (m: string) => void; disabled: boolean }) {
  const [interests, setInterests] = useState<string[]>([]);

  function build(data: FormData) {
    const get = (name: string) => String(data.get(name) ?? "").trim();
    const parts = [`Plan ${get("days")} days in ${get("to")}`];
    if (get("from")) parts.push(`travelling from ${get("from")}`);
    if (get("start")) parts.push(`starting ${get("start")}`);
    const people = get("people");
    parts.push(`for ${people} ${people === "1" ? "person" : "people"}`);
    if (get("budget")) parts.push(`with a total budget of ${get("budget")} ${get("currency")}`);
    let text = `${parts.join(", ")}. Comfort level: ${get("comfort")}. Pace: ${get("pace")}.`;
    if (interests.length) text += ` Interests: ${interests.join(", ").toLowerCase()}.`;
    if (get("needs")) text += ` Also: ${get("needs")}.`;
    onBuild(text);
  }

  return (
    <form
      className="builder"
      onSubmit={(e) => {
        e.preventDefault();
        build(new FormData(e.currentTarget));
      }}
    >
      <label className="wide">
        Where to
        <input name="to" required maxLength={120} placeholder="City, country or a few of them" />
      </label>
      <label className="wide">
        Leaving from
        <input name="from" maxLength={80} placeholder="Optional, adds flights" />
      </label>
      <label>
        Start date
        <input name="start" type="date" min={new Date().toISOString().slice(0, 10)} />
      </label>
      <label>
        Days
        <input name="days" type="number" min={1} max={14} defaultValue={5} required />
      </label>
      <label>
        Travellers
        <input name="people" type="number" min={1} max={20} defaultValue={2} required />
      </label>
      <div className="pair">
        <label>
          Total budget
          <input name="budget" type="number" min={1} placeholder="Optional" />
        </label>
        <label>
          Currency
          <select name="currency">
            {CURRENCIES.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
      </div>
      <label>
        Comfort
        <select name="comfort" defaultValue="mid">
          <option value="budget">Budget</option>
          <option value="mid">Mid-range</option>
          <option value="comfort">Comfortable</option>
          <option value="luxury">Luxury</option>
        </select>
      </label>
      <label>
        Pace
        <select name="pace" defaultValue="balanced">
          <option value="relaxed">Relaxed</option>
          <option value="balanced">Balanced</option>
          <option value="packed">Packed</option>
        </select>
      </label>
      <fieldset className="wide">
        <legend>Interests</legend>
        {INTERESTS.map((name) => (
          <label key={name} className="toggle">
            <input
              type="checkbox"
              checked={interests.includes(name)}
              onChange={() =>
                setInterests((now) =>
                  now.includes(name) ? now.filter((n) => n !== name) : [...now, name],
                )
              }
            />
            {name}
          </label>
        ))}
      </fieldset>
      <label className="wide">
        Anything else
        <input name="needs" maxLength={300} placeholder="Vegetarian, step-free, no early mornings" />
      </label>
      <button className="button primary wide" disabled={disabled}>
        Plan this trip
      </button>
    </form>
  );
}
