# Weather-Aware Truck Routing

Web application for comparing commercial truck routes by arrival-time weather along the corridor. Built with **Django REST Framework** and **React (Vite, TypeScript, MapLibre GL JS)**.

## Features

- Fetches up to 2–3 distinct heavy-goods vehicle (`driving-hgv`) routes from **OpenRouteService**, factoring in load weight (`profile_params.restrictions.weight`), with 24-hour route caching and singleflight request coalescing.
- Places route checkpoints dynamically (`10 mi` under `150 mi`, `25 mi` for `150–500 mi`, `50 mi` above `500 mi`) and computes arrival times along each route.
- Fetches hourly wind speed, wind gusts, rain, and snowfall forecasts from **Open-Meteo** in batched corridor requests and interpolates conditions at each checkpoint's ETA.
- Classifies checkpoint risk (`Low`, `Moderate`, `High`, `Severe`, `No Travel`, or `Unknown`) with load-weight wind escalation rules and ranks routes lexicographically.
- Displays risk-colored route stretches, checkpoint popups, destination-timezone ETAs, a 0–48h interactive heatmap slider, and a compact **API Usage** dashboard (`GET /api/usage/`).

## Tech Stack

- **Backend:** Python 3.12, Django, Django REST Framework, `httpx`, `timezonefinder`, `django-redis`, `redis`, `whitenoise`, `gunicorn`
- **Frontend:** React 19, TypeScript, Vite, TanStack Query, MapLibre GL JS

## Setup

### Backend

```bash
cd backend
python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py createcachetable   # Only needed if REDIS_URL is empty
python manage.py runserver
```

Add your OpenRouteService API key to `backend/.env`:

```env
ORS_API_KEY=your_openrouteservice_api_key
```

### Frontend

```bash
cd frontend
npm install
cp .env.example .env
npm run dev
```

Open `http://localhost:5173`. When `VITE_API_BASE_URL` is blank, Vite proxies `/api/*` requests to `http://127.0.0.1:8000`.

## Environment Variables

### Backend (`backend/.env.example`)

| Variable | Default | Notes |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | *(required when `DEBUG=false`)* | Django secret key |
| `DEBUG` | `false` | Set `true` for local development |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated hostnames (`RENDER_EXTERNAL_HOSTNAME` added automatically) |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Allowed frontend origins (trailing slashes stripped) |
| `ORS_API_KEY` | `""` | OpenRouteService API key (routing & Pelias geocoding) |
| `ORS_BASE_URL` | `https://api.heigit.org/openrouteservice` | ORS directions base URL |
| `ORS_GEOCODE_BASE_URL` | `https://api.heigit.org/pelias/v1` | ORS Pelias geocoding base URL |
| `REDIS_URL` | `""` | Redis cache, global rate-limiter, and distributed lock URL (uses SQLite `DatabaseCache` + non-global process guard when empty) |
| `ORS_ROUTE_CACHE_TTL_SECONDS` | `86400` | Route cache lifetime in seconds (24 hours) |
| `ORS_GEOCODE_CACHE_TTL_SECONDS` | `2592000` | Geocoding cache lifetime in seconds (30 days) |
| `ORS_DIRECTIONS_RPM` | `35` | Application Directions V2 cap (below ORS 40/min limit) |
| `ORS_GEOCODE_RPM` | `90` | Application Geocoding cap (below ORS 100/min limit) |
| `ORS_MAX_DIRECTIONS_VARIANTS` | `2` | Target preference variants per cold trip (`recommended` + `shortest`; 3rd non-highway variant runs only if `< 2` distinct routes found) |
| `ORS_SINGLEFLIGHT_WAIT_SECONDS` | `25.0` | Max seconds concurrent followers wait on an in-flight route/geocode lock |
| `ORS_SINGLEFLIGHT_LOCK_SECONDS` | `35` | Distributed Redis lock expiry (seconds) |
| `USAGE_DASHBOARD_TOKEN` | `""` | Optional bearer/`X-Usage-Token` to restrict `GET /api/usage/` |
| `FORECAST_HORIZON_DAYS` | `16` | Forecast window from current UTC time |
| `WIND_BASIS` | `gust_max` | `"gust_max"` (`max(sustained, gust)`) or `"sustained"` |
| `CONNECT_TIMEOUT_SECONDS` | `5.0` | TCP/TLS connect timeout |
| `ORS_TIMEOUT_SECONDS` | `30.0` | Per-request ORS read timeout |
| `ORS_TOTAL_BUDGET_SECONDS` | `45.0` | Overall ORS variant time budget |
| `OPEN_METEO_TIMEOUT_SECONDS` | `15.0` | Open-Meteo read timeout |

### Frontend (`frontend/.env.example`)

| Variable | Default | Notes |
| --- | --- | --- |
| `VITE_API_BASE_URL` | `""` | Leave empty for same-origin / Vite proxy, or set to Render URL |
| `VITE_MAP_STYLE_URL` | `https://tiles.openfreemap.org/styles/liberty` | MapLibre style URL |

## Risk & Ranking Rules

1. **Risk Thresholds:**
   - **Wind (mph):** `< 25` Low, `25–<35` Moderate, `35–<45` High, `45–<55` Severe, `>= 55` No Travel
   - **Rain (in/hr):** `< 0.10` Low, `0.10–<0.25` Moderate, `0.25–<0.50` High, `0.50–1.00` Severe, `> 1.00` No Travel
   - **Snow (in/hr):** `< 0.5` Low, `0.5–<1.0` Moderate, `1.0–<2.0` High, `2.0–3.0` Severe, `> 3.0` No Travel
   - **Load Escalation:** Wind `45–54 mph` with load `> 30,000 lb` escalates to **No Travel**; wind `35–44 mph` with load `> 40,000 lb` escalates to **Severe**.
2. **Route Ranking:** Lexicographic sort putting blocked (`No Travel`) routes last, then fewest `No Travel` miles, fewest `Severe` miles, fewest `High` miles, lowest distance-weighted average risk, shortest duration, and fewest `Unknown` miles.

## API Endpoints

- `GET /api/health/` — Service health and active configuration
- `GET /api/geocode/?q=` — Location search via OpenRouteService Pelias (30-day cached)
- `POST /api/analyze/` — Route analysis, checkpoint weather scoring, and ranking
- `GET /api/heatmap/<analysis_id>/` — 48-hour gridded corridor risk data (1-hour cached; returns `410` on expiry)
- `GET /api/usage/?window=1h|24h|7d` — Aggregated ORS telemetry, cache hit ratio, observed quota, and rate-limiter status

## Deployment & Persistent Redis Setup (Render + Upstash)

- **Backend:** `backend/Dockerfile`, `backend/Procfile`, and `render.yaml` configure Gunicorn + WhiteNoise and run `migrate` / `createcachetable`.
- **Configuring Redis (`REDIS_URL`) on Render:**
  1. Create a free Redis database at [upstash.com](https://upstash.com) (choose a region close to your Render service, e.g. `us-west-1` or `eu-central-1`).
  2. Copy the TLS Redis connection URL (`rediss://default:<password>@<host>:<port>`).
  3. In the Render dashboard → **Environment**, add `REDIS_URL` with that URL and click **Save Changes**.
  4. Verify via `/api/usage/` that `rate_limiter.mode` reports `"redis_global"` and `global_rate_limit_enforced` is `true`.
- **Frontend:** `frontend/vercel.json` and `frontend/netlify.toml` configure SPA routing for `npm run build` (`frontend/dist`). Set `VITE_API_BASE_URL` to your backend URL and add that frontend URL to `CORS_ALLOWED_ORIGINS` on Render.
