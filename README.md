# TravelBuddy

Describe a trip in your own words and get a day-by-day plan on a map. A team of AI agents researches
real places, weather, routes and hotels, writes the itinerary, checks it, and then answers questions
or changes it as you talk.

![A five-day Rome and Florence plan beside its map](docs/plan.png)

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

When working on the interface, run `npm run dev` in `web/` for live reload on port 5173.

## What it does

- **Plans from real places.** Every sight, restaurant and hotel comes from Wikipedia, Wikivoyage or
  OpenStreetMap, with a map position. The planner picks from them by id, so it can't invent one.
- **Shows its work.** Each agent's progress streams to the page as it happens.
- **Changes only what you ask.** "Swap day 2's museum" rewrites day 2. Code discards edits to any
  other day, so the rest can't drift.
- **Answers questions.** The concierge can look up places, weather, exchange rates and the web.
- **Checks itself.** Clashing times, repeats, long detours, missing travel and budget overruns are
  caught by code and sent back to be fixed. You can see the results under *Before you go*.
- **Goes with you.** Share a read-only link, add it to your calendar, copy it, or print it.

![The agents' progress, a plan on a phone, and its map](docs/screens.png)

## How it works

```
message → intake ─┬─ question → concierge (uses tools, streams the answer)
                  ├─ unclear  → asks one question back
                  └─ plan or change → locate ─┬─ flights ─┐
                                              ├─ stays   ─┤
                                              ├─ weather ─┼─ planner ⇄ review → plan
                                              └─ places  ─┘
```

| Choice | Why |
|---|---|
| Only intake, planner and concierge use a language model | Research is lookups and review is arithmetic. Code is faster, free and exact. |
| Two models: small for routing and chat, large for planning | Groq limits each model separately, so either can cover for the other. |
| Output is constrained to a JSON schema | The page renders data, not parsed prose. |
| Research is fingerprinted by its inputs | A follow-up only redoes the lookups it affects. |
| Every step is checkpointed in PostgreSQL | An interrupted plan continues from where it stopped. |
| The server keeps nothing in memory between requests | It runs the same in a container or as serverless functions. |
| Long trips are written up to 5 days at a time | Each request fits Groq's free tier. |

```
app.py              wiring, security headers, static files
api/index.py        the same app as a Vercel function
src/agents/         the graph and its agents
src/services/       travel data sources
src/api/            routes, streaming, sessions, calendar export
src/storage/        saved trips
src/core/           settings, cache, logging, Groq client
src/mcp_server.py   the same lookups as an MCP server
web/                React and TypeScript interface
tests/              runs offline against a fake Groq and fake data sources
```

## Configuration

Only `GROQ_API_KEY` is needed. [.env.example](.env.example) describes every setting.

| Variable | Adds |
|---|---|
| `TAVILY_API_KEY` | Current events and tips in plans, and web search in chat |
| `AVIATIONSTACK_API_KEY` | Which airlines are listed on a route |
| `HTTP_USER_AGENT` | More headroom with Wikipedia, if it names a contact |
| `SITE_RUNS_PER_DAY` | A daily cap across all visitors, to protect your AI quota on a public site |

A plan of up to 5 days takes about 5 to 20 seconds. On Groq's free tier longer trips can take a
minute or two, because they wait for the per-minute token limit. On a paid plan, raise
`GROQ_REQUEST_TOKENS`.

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

To work on the interface without using your Groq quota, see the top of
[tests/mock_groq.py](tests/mock_groq.py).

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

- Fares are estimated from distance, and other prices by the AI. Neither is a quote.
- For dates more than about two weeks away, weather is the average of recent years.
- There are no accounts. A trip belongs to the browser that made it, so clearing cookies loses access.
- Open-Meteo's free service is for non-commercial use.

## License

[GPL-3.0](LICENSE). Based on
[TravelBrain by KalyanM45](https://github.com/KalyanM45/TravelBrain-Multi-Agent-AI-Travel-Planner).
Place data from Wikipedia and Wikivoyage (CC BY-SA) and OpenStreetMap (ODbL), airports from OurAirports
and OpenFlights, maps by OpenFreeMap.
