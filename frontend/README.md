# Agent Platform — web console

A React console for the Agent Platform API. You can sign in, configure agents, create tasks, run them, and inspect every execution's output, error, token usage and agent snapshot.

The stack is React 19, TypeScript (strict), Vite, Tailwind CSS v4 and Radix primitives in shadcn/ui style. It also uses Lucide icons, React Router 7, TanStack Query 5, React Hook Form, Zod and Sonner.

## Run it

```bash
# 1. API (repo root): database migrated, server on :8000
alembic upgrade head
uvicorn app.main:app --reload

# 2. Console
cd frontend
npm install
npm run dev            # http://localhost:5173
```

In development, Vite proxies `/api` to `VITE_DEV_API_PROXY_TARGET` (default `http://127.0.0.1:8000`). The browser only ever talks to its own origin, so the API needs no CORS configuration.

| Script | What it does |
|---|---|
| `npm run dev` | Dev server with the API proxy |
| `npm run typecheck` | `tsc -b` (strict, `noUncheckedIndexedAccess`) |
| `npm run lint` | ESLint (typescript-eslint, react-hooks, react-refresh) |
| `npm run build` | Typecheck, then production build to `dist/` |
| `npm run preview` | Serve `dist/` locally |

### Environment

| Variable | Default | Used for |
|---|---|---|
| `VITE_API_BASE_URL` | `/api/v1` | API base the app calls. For a separately hosted API, set an absolute URL; the API then needs CORS. |
| `VITE_DEV_API_PROXY_TARGET` | `http://127.0.0.1:8000` | Dev proxy target only |

### Production

`npm run build` produces static files. Serve `dist/` from any static host, with two rules:

- Rewrite unknown paths to `index.html`, because routing happens client-side.
- Reverse-proxy `/api` to the API on the same origin.

## Screens

| Route | Screen |
|---|---|
| `/sign-in`, `/register` | Auth (shows API health in the footer) |
| `/` | Overview: counts, tasks by status, recent tasks and executions |
| `/agents`, `/agents/new`, `/agents/:id`, `/agents/:id/edit` | Agent list, form (parameters gated by model), detail with its tasks |
| `/tasks`, `/tasks/:id` | Task list (status and agent filters), detail with the run form and execution history |
| `/executions`, `/executions/:id` | Execution monitor, and detail with timeline, error, output, input, conversation and agent snapshot |
| `/models` | Model catalog and provider availability |
| `/settings` | Profile, password, API access note, sign out, delete account |

The Google Stitch reference screens are in `design/`.

## Design system

- **Theme.** Dark by default, with a light theme (toggle in the user menu). Tokens are CSS variables in `src/styles/index.css`, exposed to Tailwind via `@theme`.
- **Type.** Geist for the interface, JetBrains Mono for IDs, models, tokens, timestamps and prompts. Base size is 13px.
- **Colour.** One accent, `#6E8BFF`. Status colours are reserved for status: queued (slate), running (blue, pulsing), completed (green), failed (red), cancelled (grey), pending (amber).
- **Shape.** 4px radius. Borders separate surfaces instead of shadows.
- **States.** Every data view has skeleton, empty, error (with the API `request_id` and a retry) and success states. Mutations show toasts, and destructive actions need confirmation.

## How it maps to the API

- **Auth.** The bearer token from `POST /auth/login` is kept in `sessionStorage` with its expiry. When it expires, or any request returns 401, the session ends and you are sent to sign-in, which then returns you to the page you were on.
- **Errors.** The API's `{error: {code, message, details, request_id}}` envelope becomes an `ApiError`. Validation errors in `details` (for example `body.config.max_tokens`) are mapped back onto the matching form fields.
- **Agent parameters.** These are gated by `GET /models`:
  - A parameter the chosen model doesn't support is disabled in the form.
  - `max_tokens` is capped at the model's `max_output_tokens`, mirroring server-side validation.
  - Clearing a field sends `null`, which removes it from the stored config.
- **Live updates.** These come from polling:
  - Executions in `created` or `running` are refetched every 2 s until they finish.
  - The task is refetched when its run ends, because the server sets task status from executions.
  - The sidebar polls `/health/ready` every 30 s.

## API gaps

The console uses only endpoints that exist. Where the API has no endpoint, the UI says so or works around it:

| Gap | What the console does |
|---|---|
| No endpoint lists all of a user's executions | `/executions` and the overview gather runs from the 20 most recently created tasks (one request per task). Older tasks' runs appear only on their task page. |
| No aggregate or stats endpoint | Counts come from the `total` field of list calls made with `limit=1` (one per task status). |
| Execution list for a task isn't paginated | The full list is fetched. |
| No cancel or retry for executions | Not offered. "Run again" opens the task's run form. |
| No streaming output | Polling every 2 s while a run is active. |
| No sorting or text search on list endpoints | Lists use the server order (newest first). Search filters only the loaded page or window. |
| No personal API keys | Settings explains how to use the login token. |
| No refresh token (tokens last 30 min) | The session ends at expiry and you sign in again. |
| `GET /agents/{id}/output` always returns 501 | Not used. Output is read from executions. |
| Task status is read-only | Shown with an explanation. It changes only through executions. |

**Added for this console:** `GET /api/v1/models`, a read-only list of the model catalog with a `provider_configured` flag. It lets the agent form offer valid models and parameters instead of hard-coding them.

## Limitations

- Model choices and parameter limits come from the catalog in the database. If no provider has an API key configured on the server, every run fails with `provider_unavailable` (the UI warns about this before you run).
- Changing your password revokes all tokens, including the current one, so the console signs you out.
- One bundle, about 740 kB minified (about 230 kB gzip). Route-level code splitting is a straightforward next step.
- No automated UI tests yet. QA so far: typecheck, lint, production build, and a scripted run of every route and the main flows in headless Chrome against a live API.
