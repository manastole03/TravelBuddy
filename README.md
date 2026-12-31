# TravelBuddy

Describe a trip in your own words and get a day-by-day plan on a map. A team of AI agents researches
real places, weather, routes and hotels, writes the itinerary, checks it, and then answers questions
or changes it as you talk.

**[Try it live](https://travelbuddy-dusky.vercel.app)** · [See a sample trip](https://travelbuddy-dusky.vercel.app/sample)

![Day one of a Rome and Florence trip, with its stops numbered on a map](docs/screenshots/itinerary.webp)

- [What it does](#what-it-does)
- [Run it](#run-it)
- [How it works](#how-it-works)
- [Configuration](#configuration)
- [HTTP API](#http-api)
- [Use it from Claude, Cursor or another MCP client](#use-it-from-claude-cursor-or-another-mcp-client)
- [Test it](#test-it)
- [Deploy to Vercel](#deploy-to-vercel) or [anywhere else](#deploy-anywhere-else)
- [Limits worth knowing](#limits-worth-knowing)

## What it does

### Start with one sentence

Say where, how long, who and how much, in any order. Anything you leave out is assumed, and the plan
lists what was assumed. If you'd rather not type, there's a form.

![The home page, with a text box and four trip ideas](docs/screenshots/home.webp)

### Watch the agents work

Flights, hotels, weather and places are researched at the same time, and each step streams to the
page as it happens. You can stop at any point and continue later from the same step.

![The progress board, with six research steps done and the plan being written](docs/screenshots/agents.webp)

### Get a plan built from real places

Every sight, restaurant and hotel comes from Wikipedia, Wikivoyage or OpenStreetMap, with a map
position and a link. The planner picks places by id, and any id that isn't in the research is caught.
Pick a day and the map follows, with the stops numbered in order.

### Change it, or ask about it

![A question about evening temperatures, answered under the itinerary](docs/screenshots/chat.webp)

- **Changes stay where you asked for them.** "Something outdoors on the last afternoon" rewrites that
  day. Code discards edits to any other day, so the rest can't drift.
- **Questions get looked up.** The concierge reads your plan first, and can check places, weather,
  exchange rates and the web.

### See what it costs, and what to pack

| Budget | Before you go |
|---|---|
| ![Estimated costs by category, compared with the budget](docs/screenshots/budget.webp) | ![Packing list, tips and further reading](docs/screenshots/before-you-go.webp) |

Before you see a plan, code checks it for missing days, places that don't exist, repeats, clashing
times, long detours, missing travel between cities and overspending. Problems go back to the planner
once to be fixed. The results are listed under *Before you go*.

### Take it with you

Share a read-only link that you can revoke, add the trip to your calendar, copy it, or print it. It
works on phones and in dark mode.

| Phone | Dark mode |
|---|---|
| ![Home, itinerary and map on a phone](docs/screenshots/phone.webp) | ![An itinerary and its map in dark mode](docs/screenshots/dark.webp) |

## Run it

You need [Docker](https://www.docker.com/) and a free [Groq API key](https://console.groq.com/keys).

```bash
cp .env.example .env          # then set GROQ_API_KEY
docker compose up -d --build
```

Open <http://127.0.0.1:8000>.

### Without the app in Docker

You need Python 3.12+, [uv](https://docs.astral.sh/uv/) and Node 24.

```bash
docker compose up -d redis postgres
cd web && npm install && npm run build && cd ..
uv run python app.py
```

If port 8000 is taken, another copy is probably running. Stop it, or set `PORT` in `.env`.

When working on the interface, run `npm run dev` in `web/` for live reload on port 5173.

## How it works

```mermaid
flowchart LR
    M([Your message]) --> I[Intake]
    I -->|unclear| Q([Asks one question])
    I -->|question| C[Concierge] --> A([Answer])
    I -->|plan or change| L[Locate]
    L --> F[Flights] & H[Stays] & W[Weather] & P[Places]
    F & H & W & P --> D[Planner]
    D --> R{Review}
    R -->|problems| D
    R -->|passed| T([Your plan])
```

| Agent | What it does | Uses |
|---|---|---|
| Intake | Works out if you want a plan, a change or an answer, and which days a change is about | Small model |
| Locate | Finds each city, and asks if one can't be found | Open-Meteo geocoding |
| Flights | Picks airports, and estimates flight time and fare from distance | OurAirports, OpenFlights, AviationStack (optional) |
| Stays | Ranks hotels by distance to the centre and your comfort level | OpenStreetMap |
| Weather | Gets the forecast, or the average of recent years for later dates | Open-Meteo |
| Places | Shortlists sights, food and activities | Wikipedia, Wikivoyage, Tavily (optional) |
| Planner | Writes the itinerary from that research, or edits the existing one | Large model |
| Review | Checks the plan with code and returns what needs fixing | No model |
| Concierge | Answers questions, calling tools when the plan isn't enough | Small model |

### Design choices

| Choice | Why |
|---|---|
| Only intake, planner and concierge use a language model | Research is lookups and review is arithmetic. Code is faster, free and exact. |
| Two models: small for routing and chat, large for planning | Groq limits each model separately, so either can cover for the other. |
| Output is constrained to a JSON schema | The page renders data, not parsed prose. |
| A plan with missing days is rejected and retried | A busy model sometimes stops early. |
| Research is fingerprinted by its inputs | A follow-up only redoes the lookups it affects. |
| Every step is checkpointed in PostgreSQL | An interrupted plan continues from where it stopped. |
| Long trips are written up to 5 days at a time | Each request fits Groq's free tier. |
| Runs, limits and sessions don't rely on server memory | It works the same in one container or many serverless functions. |

### Privacy and safety

- There are no accounts. A random cookie identifies your browser, and only that browser can open its
  trips. Shared links are read-only and leave out the conversation.
- If you enter your own Groq key, it is encrypted into a cookie that page scripts can't read, for 12
  hours. It is never stored in the database.
- Text from websites is passed to the models as data, with instructions to ignore any commands in it.
- Runs are limited per visitor, with an optional daily cap for the whole site.

### Project layout

```
app.py              wiring, security headers, static files
api/index.py        the same app as a Vercel function
src/agents/         the graph and its agents
src/services/       travel data sources
src/api/            routes, streaming, sessions, calendar export
src/storage/        saved trips and database setup
src/core/           settings, cache, logging, Groq client
src/mcp_server.py   the same lookups as an MCP server
web/                React and TypeScript interface
tests/              runs offline against a fake Groq and fake data sources
```

**Built with** LangGraph, FastAPI, PostgreSQL, Redis, React 19, Vite, TypeScript and MapLibre.

## Configuration

Only `GROQ_API_KEY` is needed. [.env.example](.env.example) describes every setting.

| Variable | Default | What it does |
|---|---|---|
| `GROQ_API_KEY` | | Runs the agents. Without it, visitors enter their own in Settings. |
| `GROQ_MODEL` | `openai/gpt-oss-20b` | The small model |
| `GROQ_PLANNER_MODEL` | `openai/gpt-oss-120b` | The large model |
| `GROQ_REQUEST_TOKENS` | `8000` | Largest single request. Raise it on a paid Groq plan. |
| `TAVILY_API_KEY` | | Adds current events and tips to plans, and web search to chat |
| `AVIATIONSTACK_API_KEY` | | Adds which airlines are listed on a route |
| `HTTP_USER_AGENT` | `travel-planner/1.0` | Wikipedia allows more requests if this names a contact |
| `DATABASE_URL` | | PostgreSQL. Without it, trips are lost on restart. |
| `REDIS_URL` | | A faster cache. Without it, PostgreSQL is used. |
| `SESSION_SECRET` | random | Encrypts visitors' saved keys. Set it so they survive a restart. |
| `RUNS_PER_WINDOW` | `20` | Requests per visitor every 10 minutes |
| `SITE_RUNS_PER_DAY` | `0` (no cap) | Requests per day across all visitors who use your key |

## HTTP API

| Request | What it does |
|---|---|
| `POST /api/runs` | Plans, changes or answers. Body: `message`, and `trip_id` to continue a trip. Streams server-sent events. |
| `POST /api/trips/{id}/stop` | Stops a run and keeps what was finished |
| `GET /api/trips`, `GET /api/trips/{id}` | Lists or reads your trips |
| `DELETE /api/trips/{id}` | Deletes a trip |
| `PUT /api/trips/{id}/share` | Turns the shared link on or off |
| `GET /api/shared/{token}` | Reads a shared trip |
| `GET /api/trips/{id}/calendar.ics` | Exports to a calendar. Also under `/api/shared/{token}`. |
| `GET /health` | Says whether the database and cache respond |

```bash
curl -N -c cookies -b cookies http://127.0.0.1:8000/api/runs \
  -H 'Content-Type: application/json' -d '{"message": "3 days in Lisbon in May"}'
```

## Use it from Claude, Cursor or another MCP client

```json
{
  "mcpServers": {
    "travelbuddy": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/this/project", "python", "-m", "src.mcp_server"]
    }
  }
}
```

## Test it

```bash
uv run pytest
uv run ruff check .
cd web && npm run build
```

The tests need no keys or network. To work on the interface without using your Groq quota, see the top
of [tests/mock_groq.py](tests/mock_groq.py).

## Deploy to Vercel

The interface is served as static files and the API as one Python function. You need a Postgres
database; [Neon](https://neon.com/)'s free plan works.

```bash
npx vercel link
npx vercel integration add neon          # sets DATABASE_URL
npx vercel env add GROQ_API_KEY production
npx vercel env add SESSION_SECRET production   # any long random text, e.g. openssl rand -hex 32
```

Add these production variables too:

| Variable | Value | Why |
|---|---|---|
| `COOKIE_SECURE` | `true` | The site is HTTPS only |
| `TRUST_PROXY_HEADERS` | `true` | Limits apply per visitor, not to Vercel's proxy |
| `AUTO_MIGRATE` | `false` | Functions start faster without checking tables |
| `RUN_TIMEOUT_SECONDS` | `260` | Ends before Vercel's 300-second limit, so progress is saved |
| `DATABASE_POOL_SIZE` | `4` | Many small functions share one database |
| `SITE_RUNS_PER_DAY` | such as `40` | Visitors use your Groq quota |

Create the tables once, then deploy:

```bash
DATABASE_URL="your Neon connection string" uv run python -m src.storage.setup
npx vercel deploy --prod
```

## Deploy anywhere else

The Docker image serves everything on `$PORT`. Set `COOKIE_SECURE=true` behind HTTPS,
`TRUST_PROXY_HEADERS=true` if a proxy you control sits in front, and `SESSION_SECRET` so saved keys
survive a restart. With PostgreSQL configured you can run as many copies as you like.

## Limits worth knowing

- **Speed.** A plan of up to 5 days takes about 5 to 20 seconds. Longer trips can take a minute or two
  on Groq's free plan, because they wait for its per-minute limit.
- **Daily quota.** Groq's free plan also limits requests and tokens per day, which is enough for roughly
  20 plans. After that, visitors are told to add their own free key or come back later.
- **Prices.** Fares are estimated from distance, and other prices by the AI. Neither is a quote.
- **Accuracy.** Check opening hours, entry rules and visas before you go.
- **Weather.** For dates more than about two weeks away, it is the average of recent years.
- **Trips belong to a browser.** Clearing cookies loses access to them.
- **Length.** Trips are up to 14 days and 4 cities.
- **Open-Meteo's** free service is for non-commercial use.

## License

[GPL-3.0](LICENSE). Based on
[TravelBrain by KalyanM45](https://github.com/KalyanM45/TravelBrain-Multi-Agent-AI-Travel-Planner).
Place data from Wikipedia and Wikivoyage (CC BY-SA) and OpenStreetMap (ODbL), airports from OurAirports
and OpenFlights, maps by OpenFreeMap.
