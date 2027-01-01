# CLAUDE.md

## Project Overview

`eonje` (언제충전) is a Python 3.11 project managed by **uv**.
It collects EV charger status from the Korean public API (한국환경공단 EvCharger), stores raw responses,
derives occupancy history with Spark into Iceberg tables on SeaweedFS (the DW), and serves aggregated patterns from
Postgres through a Django REST service (`backend/`) and a Next web app (`web/`).
Design: `docs/design.md`. Requirements: `docs/requirements.md`. Read both before changing structure.

## Architecture

```
eonje/        # Pure Python package. Never imports airflow.
  cli/        # Task entrypoint: python -m eonje.cli <job> --run-id <id> --run-after <iso8601>
              #   app.py (parse, dispatch, exit code) · registry.py (name -> job) · jobs/ (one module per DAG task, wiring only;
              #   lake_maintenance.py holds the four Iceberg maintenance jobs)
  config.py   # Settings (pydantic-settings, EONJE_ prefix). The only place env vars are read.
  client/     # API client: request building, pagination, retry, response validation
              #   holidays.py is a separate API (public holidays for dim_date), not part of the EvCharger budget.
  budget/     # Daily call budget: usage lookup, run/skip decision, page cap
  collect/    # Collection flows (budget -> paging -> raw run). Combines client/budget/storage; HTTP client,
              #   filesystem and DB session factory are injected, never built here. Returns an outcome, not an exit code.
  load/       # Load flows: apply raw runs after the task's watermark to the DW (skip policy -> transform -> MERGE ->
              #   watermark). The raw read and the watermark advance are injected, so flows are tested with Spark alone.
              #   dates.py rebuilds dim_date (holiday fetch -> date rows) and overwrites it only when it changed.
              #   pending.py picks the runs to process (after the watermark, settled, one batch per day);
              #   observations.py loads them into stg.obs_status, one watermark per dataset.
              #   transitions.py derives core.evt_transition from stg.obs_status and advances charger_state, one
              #   batch per day; the state read and the Postgres commit are injected.
              #   sessions.py builds core.fact_session from core.evt_transition, one batch per detected day;
              #   the watermark advance is injected.
              #   mart_dims.py copies the current dimension rows to mart.station and mart.charger (no watermark:
              #   whole-table replace every run); the staging write and the replace are injected.
              #   observed.py (plain Python) picks the aggregation window, the observed time from delta-run
              #   manifests, and the hour cells of the window.
              #   occupancy.py computes the occupancy aggregate and replaces the four agg tables (no
              #   watermark); the staging write, the prepare and the replace are injected.
  storage/    # One subpackage per store:
              #   postgres/ models.py (SQLAlchemy ORM), db.py (engine, session), call_log.py, watermark.py,
              #             charger_state.py (COPY into a temp table, newer-only upsert), lock.py (advisory lock),
              #             mart.py (replace mart tables from their staging tables in one transaction:
              #             truncate + insert, or a prepared copy swapped in by rename)
              #   raw/      fs.py (S3 filesystem), paths.py, writer.py (Parquet write, collector), run.py (run + manifest)
              #   lake/     spark.py (SparkSession + Iceberg catalog, JDBC URL),
              #             iceberg.py (Iceberg table definitions), dims.py (dimension load I/O: raw run read, MERGE),
              #             dates.py (dim_date read, whole-table overwrite),
              #             observations.py (multi-run raw read tagged with run_key/source, insert-missing MERGE),
              #             merge.py (insert_missing for append-only tables, upsert for rows that change),
              #             maintenance.py (Iceberg procedures: compact, expire snapshots, remove orphan files),
              #             transitions.py (pending observations, per-day watermarks, charger_state JDBC read),
              #             sessions.py (new transitions, open sessions, session MERGE),
              #             mart.py (dimension read, sessions overlapping a window, JDBC write to a staging
              #             table in the mart schema)
  transform/  # Pure functions. Spark DataFrame in -> DataFrame out. No I/O. (dates.py is plain Python, no Spark.)
              #   text.py holds the raw-string cleanup shared by dims.py and observations.py, and the station
              #   name cleanup that mart_dims.py applies.
              #   mart_dims.py picks the mart rows (served regions, fast/slow, cleaned station name) and owns the
              #   mart column lists.
              #   occupancy.py picks the chargers to aggregate and turns sessions and observed time into the
              #   hourly aggregate rows (charger, station, station by speed).
  codes/      # Versioned code tables (YAML) + loader
backend/      # Django + DRF. Owns the serving (mart) tables: models and migrations. Reads pipeline tables as unmanaged models.
              #   Separate uv project. config/ (settings.py: Env via pydantic-settings, urls.py, views.py: /healthz and /schema, wsgi.py,
              #   errors.py: the one error body shape, the DRF exception handler, handler400..500,
              #   envelope.py: the three top-level response fields and the renderer that wraps success answers,
              #   schema.py: the OpenAPI hook that wraps the spec in the envelope, and the list of error reasons),
              #   mart/ (models.py: the mart tables, migrations/, management/commands/ensure_schema.py),
              #   pipeline/ (models.py: unmanaged, read-only models of pipeline tables: charger_state),
              #   stations/ (GET /v1/stations, /v1/stations/{stat_id}, /v1/districts, /v1/facilities: urls.py, views.py, selectors.py,
              #   serializers.py (responses, and the query serializer that maps parameter names to model
              #   names), schema.py (how the hand-made query fields appear in the OpenAPI spec), and the rule modules
              #   occupancy.py, codes.py, sentences.py (the Korean sentences the screens show as they are) and
              #   restrictions.py (operator restriction text -> one of six kinds with a fixed sentence); no models),
              #   schema.yaml (the generated OpenAPI spec, committed so that an API change shows up as a diff),
              #   tests/ (pytest-django; conftest.py runs DB tests in a throwaway schema). No auth/admin apps yet.
web/          # Next (TypeScript, App Router). Calls the API only; no business logic. Separate Node project (pnpm).
              #   Runs as a container on node A, deployed with the rest of the stack. Not public yet: its host port opens on
              #   `WEB_BIND` only (the Tailscale address in production). Screens: find (`/`), detail (`/stations/{id}`),
              #   my (`/my`).
              #   src/app/ (layout, page: the find screen, stations/[id]/, my/, healthz/route.ts, not-found, error,
              #   globals.css: the Tailwind theme, icon.svg, favicon.ico, apple-icon.png), src/api/ (schema.d.ts: generated types, client.ts, envelope.ts:
              #   unwrap, failure.ts: dataOrThrow), src/find/conditions.ts (URL query <-> conditions, no React),
              #   src/station/ (what the detail screen shows, as plain functions: pattern, chargers, facts, links,
              #   source; the hook useSelectedSlot),
              #   src/recents/ (recently viewed stations in localStorage: list functions, store, hook),
              #   src/env.ts, src/styles/tokens.css (every colour, size and spacing value), src/theme/ (light and
              #   dark), src/components/ (shell/: header, header search, bottom tabs, menu; find/: search box,
              #   filter bar, option list, pager, the two find views; station/: row, day strip, the legends (the
              #   scale in LevelScale is shared by the find legend line and the heatmap legend) and the detail
              #   screen's parts and levels.ts (heatmap colour classes); my/: recent rows, theme switch; state/; ui/),
              #   src/fonts/ (SUIT),
              #   tests/ (Vitest; mirrors src/, imports through `@/`; setup.ts).
dags/         # Thin Airflow DAGs (a plain folder, no __init__.py). DockerOperator running eonje.cli in a runtime image;
              #   EONJE_* settings are read at execution time and passed as private_environment. GitDagBundle in prod.
docker/       # One Dockerfile per runtime image: tasks/collector, tasks/spark, tasks/ml, backend, web
infra/        # compose.node-a.yaml, compose.node-b.yaml, postgres/init.sh, migrations/ (Alembic), .env.example
tests/        # unit/ (no Airflow, no network, no JVM), db/ (`db` marker, needs Postgres), spark/ (`spark` marker, runs
              #   inside the eonje-spark image: transform, storage/lake, load flows), fixtures/ (real API responses, keys removed)
docs/         # design.md, requirements.md, web-design.md (screens, colors, type, components, wording; mockups in web-design/),
              #   web-review.md (the pre-launch screen review: findings by bundle, and the status a fix PR updates)
```

## Boundary Rules

- **Airflow is known only in `dags/` and `docker/airflow/eonje_airflow/`.** `eonje/` and `backend/` never import `airflow`.
  DAG files import only `airflow`, stdlib, and `eonje_airflow` (shared DAG code such as `EonjeTask`, baked into the
  Airflow image so imports resolve the same with the dev folder mount and the prod GitDagBundle). They read env vars
  directly and never import `eonje`. `eonje_airflow` only grows: never remove or rename a name in it, because a rollback
  starts the old Airflow image while GitDagBundle still serves the new DAGs.
- **`eonje/` and `backend/` never import each other.** They meet only in Postgres tables. `eonje/` never imports Django.
  `backend/` is its own uv project (`backend/pyproject.toml`, `backend/uv.lock`); its image is built from the
  `backend/` context, so `eonje/` cannot be in it. Django settings are read in `backend/config/settings.py` only,
  from `DJANGO_*` env vars (`EONJE_API_*` already means the EvCharger API). `DJANGO_ALLOWED_HOSTS` is a JSON list.
  Tests that build `Env` themselves pass `_env_file=None` so the developer's env file never changes their result.
  Everything that imports `config.settings` (mypy, `manage.py check`, view tests) still reads the root env file on
  a dev PC; CI has none. `127.0.0.1` is always in `ALLOWED_HOSTS` because the container health check asks that host.
  Run backend commands through the `backend-*` make targets: the root environment has no Django, and the targets
  pass the check-only secret key that loading settings needs.
- **Every `/v1` answer, success or error, is `{"code", "message", "data"}`** and nothing else at the top
  (`envelope` in `backend/config/envelope.py`). `code` is the HTTP status as a number, and the real status is
  the same: never answer an error with 200. Success is wrapped in one place, `EnvelopeRenderer` (the default DRF
  renderer): views and serializers build only what goes in `data` and never write the three fields. `/healthz`
  is not wrapped (a plain Django view). An error's `data` is `{"reason"}` plus `fields` on invalid input, built
  by `error_body` in `backend/config/errors.py`. Views raise DRF exceptions (pass `code=` for a specific
  `reason`); never build an error body in a view, and never return an error as a plain `Response` (the renderer
  would wrap it as a success). A `reason` once served is never renamed: the web app branches
  on it. `message` is one English line for developers (`"OK"` on success). The DRF exception handler returns `None` for exceptions
  DRF does not know, so Django logs the stack (`django.request`) and `handler500` answers; never catch them there,
  and never put exception text in a response. Logs go to stdout through `logging_config` (`DJANGO_LOG_LEVEL`,
  upper-case names only); use `logging.getLogger(__name__)`, never `print`. DRF has no authentication classes
  because there is no `auth` app: with DRF's defaults every DRF view answers 500 (design.md section 9).
- **The API spec is generated, served at `GET /schema` (OpenAPI 3.1, `drf-spectacular`) and committed as
  `backend/schema.yaml`.** After any change to a serializer, a view's `@extend_schema`, a query parameter or
  `SPECTACULAR_SETTINGS`, run `make backend-schema` and commit the file with the change: `tests/test_schema_file.py`
  regenerates it and fails on a difference, and generation must end with no warnings. The web app's types will
  be built from this spec, so what a serializer declares is what the web compiles against. A response field
  that can be `None` is declared `allow_null=True` (the declaration does not change the answer; a missing one
  makes the web skip a null check, and `tests/test_schema_responses.py` validates real answers against the spec).
  A string with a fixed set of values is a `ChoiceField` whose choices come from the rule module's enum; adding
  a value is a change the web has not seen. Every response serializer has its own docstring (without one the
  base class's docstring is published). Each view names its `data` serializer with `@extend_schema` and an
  explicit `operation_id`; never write the envelope there. The envelope and the error responses are added to
  the spec in one place, `wrap_in_envelope` in `backend/config/schema.py`, and a new error `reason` (a new
  `code=` on a raised exception) goes into `REASONS` in that file: nothing ties that list to the code. A new
  hand-made serializer field needs its entry in `stations/schema.py`. `/schema` and `/docs` live outside `/v1`
  and are not wrapped. `/schema` is `SchemaView` in `config/views.py`, not the package's view as it is: that one
  copies the `version` query value into a response header (500 on a line break). `USE_I18N` stays off. `/docs` (Swagger UI, scripts from a CDN pinned to major 5) is registered only when
  `DEBUG` is on: never open it in production as it is (design.md section 9, "API 스펙").
- **Backend layers go one way: view -> selector -> rules; view -> serializer.** `views.py` does HTTP only (read
  the URL values, call a selector, answer through a serializer, raise a DRF exception). `selectors.py` holds every
  ORM query of the app and returns plain result objects. Rule modules (`stations/occupancy.py`, `stations/codes.py`,
  `stations/sentences.py`, `stations/restrictions.py`) never touch the database or import Django models: they take a `Protocol` or plain
  values. `sentences.py` and `occupancy.py` never import each other: the selector takes
  numbers from one and passes them to the other. Operator free text about a restriction (`limit_detail`) is never
  shown as written: `restrictions.py` sorts it into a kind by words, first match wins, and a text it is not sure
  of becomes `other` (a vaguer sentence is better than a wrong one); its word lists change together with
  `docs/web-design.md` section 7 ("이용 제한의 문장"). A sentence's `kind` once served is never renamed (the web
  app branches on it, like an error `reason`); its thresholds are constants in the rule modules, not settings, and
  change together with `docs/web-design.md` section 7. `serializers.py` is the only place
  where a column name meets a response name; a serializer never queries and never computes. The only thing it
  imports from a rule module is an enum, to declare a field's fixed values for the API spec; it never calls a rule function. Response and query
  parameter names are chosen for the API, not copied from columns. A query that sorts by a name a user will see
  states its collation (`Collate(..., NAME_COLLATION)` in `stations/selectors.py`, `ko-x-icu`): the database
  default (`en_US.utf8`) does not put Korean in dictionary order and took 1.7 s to sort 13,000 names. Sorting by
  an ID (`charger_id`) only needs a stable order and keeps the default. Writes will go in `services.py` (none in
  phase 1). Apps are split by owner: `mart` (tables Django owns), `pipeline` (unmanaged, read-only models of
  pipeline tables; change them only to follow `eonje/storage/postgres/models.py`), `stations` (the `/v1/stations`,
  `/v1/districts` and `/v1/facilities` code, no models) (design.md section 9, "backend의 층"). A URL names a
  resource in English: never a screen part (`station-filters`) and never romanized Korean (`/v1/sigungu`); field
  names such as `sigungu_code` stay. "A station the list shows" is defined once, in `selectors._alive_chargers`:
  anything that counts stations uses it, or a filter option's count will not match the list it opens.
- **Only the serving process limits query time.** `DJANGO_DB_STATEMENT_TIMEOUT_MS` defaults to 0 (no limit) and
  only the compose `backend` service sets it (5000); never give it to `backend-migrate`, tests or a hand-run
  `manage.py`, or a large migration dies at the limit. The value must stay below the pipeline's
  `EONJE_MART_LOCK_TIMEOUT_SEC` (10 s) so that no API query can outlast the aggregate job's wait for the swap
  lock; the two settings live on different sides, so check one when changing the other. Lock waits count toward
  the limit. This holds only while each query commits on its own: never turn on `ATOMIC_REQUESTS`, and never wrap
  mart reads in `transaction.atomic()` (the read lock would last for the whole transaction, not one query).
  Connections are reused (`CONN_MAX_AGE`) with health checks on; a reused connection reads a table swapped by
  rename without error (design.md section 9, "조회 서버의 DB 접속").
- **`web/` meets the rest only through the API.** It never opens a database connection and never reads code from
  `eonje/` or `backend/`. It is its own Node project (`web/package.json`, `web/pnpm-lock.yaml`; pnpm pinned by
  `packageManager`), and its image is built from the `web/` context. Computation (occupancy, "not enough data")
  stays in the API; the web app draws what it receives. Env vars are read in `web/src/env.ts` only; a `NEXT_PUBLIC_`
  value is baked into the image at build time, so never put a secret in one. Run web commands through the `web-*`
  make targets (they turn Next telemetry off). TypeScript 6 and ESLint 9 are pinned on purpose: `eslint-config-next`
  does not accept TypeScript 7 or ESLint 10 yet. The `@/` alias lives in both `tsconfig.json` and `vitest.config.mts`.
  The image sets `HOSTNAME=0.0.0.0`; without it the standalone server is unreachable on `127.0.0.1` in a container.
  The root `.gitignore` is Python's (`lib/`, `build/`, `data/`, ...); `!web/**/` switches its folder rules off under
  `web/`, and `web/.gitignore` decides what is ignored there, including Next's env files (design.md section 9,
  "웹 골격"). `/healthz` is `force-dynamic`: a prerendered answer is cached for a year and would hide a dead server.
- **The web calls the API in one place and styles with agreed names only** (design.md section 9, "화면의 기초").
  `web/src/api/schema.d.ts` is generated from the spec: never edit it; after an API change run `make web-types`
  (needs `make backend-run`) and commit it. Nothing checks that it is fresh. Screens never call `fetch` and never
  read `code`/`message`/`data`: they call `unwrap(api().GET(...))` (`src/api/client.ts`, `src/api/envelope.ts`),
  which never throws and returns `{ok, data}` or `{ok: false, status, reason}`. It checks the shape of what
  arrived on both sides, success too: the generated types are a promise, not a check. `reason` is the backend's, plus
  `unreachable`, which only the web adds (no answer, or an answer that is not an envelope). A screen branches on
  `reason` and `kind` only and shows sentences (`text`, `free_text`) as received. The API is called from the Next
  server only (`client.ts` imports `server-only`, so a client component that imports it stops the build; Vitest
  reads that package through an alias to its empty file); `API_BASE_URL` is read at call time (`apiBaseUrl()`),
  not at import, or `next build` needs it.
  Values live in `src/styles/tokens.css` (same names as `docs/web-design.md`; the dark values are written twice,
  for `data-theme="dark"` and for the device setting, and a test compares them); the class names a screen may
  use are listed in `@theme inline reference` in `src/app/globals.css`. Tailwind's default theme is not
  imported, so `text-red-500`, `p-6`, `rounded-lg`, `sm:` do not exist, and a class that is not generated fails
  silently: after using a new class, look for it in the built CSS. Spacing numbers are the design's, not
  Tailwind's (`p-1`..`p-7` = 4..48 px; `p-5` is 24 px). Never write a raw colour, a primitive (`cobalt-600`) or a
  pixel value in a component; add a token instead, in `tokens.css`, `globals.css`, `docs/web-design.md` and
  `docs/web-design/design-system.html` together. Parts (buttons, filters) come with the screen that uses them.
  **Change the design system first, then the part**: when a UI part's look, size, place or wording changes,
  edit `docs/web-design.md` and `docs/web-design/design-system.html` (and the token) before the component, and
  record what it was before and why it changed. A component edited first leaves the two documents stale.
  **The design is refined, not replaced.** UI/UX review uses the `impeccable` skill (`critique`, `audit`, then
  `clarify`, `onboard`, `harden`, `adapt`, `layout`, `typeset`, `polish`); never start its new-look flow (`shape`,
  new work, the look-pick page), and use `bolder`, `overdrive` or `colorize` only when the user picks them. A
  review covers both how a screen works and how finished it looks: tell the review agent so, or it reports
  usability only. `PRODUCT.md` at the root is the product summary that skill reads; the design authority stays
  `docs/web-design.md`, so never create a `DESIGN.md` (on Windows the skill takes `docs/design.md` for one: tell
  its review agents where the real one is). A suggestion that differs from `docs/web-design.md` is shown to the
  user, not applied (design.md section 11, 7-4).
  `menuOf` in `components/shell/menu.ts` decides which menu an address belongs to; a new screen's address goes
  there. Before using a Next API, read its page under `web/node_modules/next/dist/docs/` (`error.tsx` gets
  `retry` to fetch again; `reset` only clears the error and is used when the query changes, because Next clears
  an error only when the pathname changes and the find screen's state is its query). Never use Next's generated global types (`PageProps<"/">`, `LayoutProps`): they exist
  only after `next dev` or `next build` has run, CI type-checks before it builds, and a dev PC that already has
  `.next/` passes. Write the props type out. A test that renders starts with `// @vitest-environment jsdom`; give the Test session
  the whole behaviour list, it cannot see this conversation.
- **A screen's state is its URL, and an API failure is thrown** (design.md section 9, "찾기 화면"). The find
  screen reads the query, calls the API and draws; filters and pages are links to the next URL and search is a
  GET form (`next/form`), so no client state holds a condition. Reading the query and building the next URL
  live in `web/src/find/conditions.ts` (plain functions, tested without rendering): query names are the API's,
  values go to the API as raw strings (the web never validates them), and changing a condition drops `page`.
  Filter links use `replace scroll={false}` (no history entry); search and page links push. On `400 invalid`
  the page redirects once to the URL without the names in `fields`; when nothing can be removed it throws, so
  it never redirects to the same URL. Every other failure goes through `dataOrThrow` (`src/api/failure.ts`) to
  `error.tsx`: a screen handles a `reason` itself only when it has something else to show (`invalid` here,
  `station_not_found` on the detail screen). API calls are cut at 8 s in `client.ts` (`API_TIMEOUT_MS`): above
  the backend's 5 s query limit, so its `500` arrives first. The parts added for it are client components only
  where they hold "which list is open" (`FilterBar`, `DistrictFinder`) or read the address (`HeaderSearch`: the
  header has no search box on `/`, where the screen has its own). A selected filter uses the inverse colours, not the main
  colour; the search box shows focus as a thin border on the pill, one of two exceptions to the 3px focus ring (the heatmap is the other).
  Filter pills differ by what they do (`PILL` toggles, `PILL_PICKER` opens a list, `PILL_PAIR_ITEM` is one of two,
  in `components/ui/button.ts`). A pill shows 36px (`h-control-sm`) and is pressed at 44px: `after:` holds a
  44px-high area centred on it (`after:top-1/2 after:h-touch after:-translate-y-1/2`). Do not use an inset for
  that: it is measured from inside the border and gave 42px, and jsdom tests do not measure sizes, so measure in
  a browser. Rows of pills keep 16px between them. In the joined pair the focused item is raised
  (`focus-visible:z-1`), or the next item's background covers its focus ring.
  A link that disappears when pressed ("조건 지우기") cannot move focus in its own click, because it only goes
  away when the next screen arrives: `FilterBar` remembers the pressed element and moves focus after the render
  that removed it.
  A sentence that contains the search word must not attach a particle that depends on the final consonant
  (`"강남"에 맞는 ...`, never `"강남"로 ...`). An option with `label: null` is not listed.
- **No `loading.tsx` wraps a screen** (design.md section 9, "상세 화면"). A fallback that is sent first fixes the
  status at 200, so `notFound()` would answer 200 and a redirect would not be a 307 (measured; moving the file
  into the screen's folder does not help). Waiting is shown on the old screen instead: a `<Link>` that should
  show it has `<PendingMark />` inside (`useLinkStatus`), and what dims reads it through CSS `:has` with the
  class sets in `components/ui/pending.ts` (`PENDING_SELF` on the link, `PENDING_GROUP`/`PENDING_LIST` for the
  find list; `scope="list"` on links that change the list). Nothing dims before `delay-pending` (300 ms), the
  same wait after which the search button reads "찾는 중". One exception: a filter pill that is on dims at once
  when pressed (`PILL_BASE`), because the pressed control has to look pressed and is about to change anyway. Do not close or unmount a link on click: its pending
  state goes with it. `FilterBar` remembers the URL its list was opened at and treats another URL as closed;
  never remount it with a `key`, which drops keyboard focus from the filter just pressed.
- **What only the browser knows is drawn after the server's HTML** (design.md section 9, "상세 화면으로 만든 것").
  Recently viewed stations and the chosen theme live in `localStorage`; the server never sees them, so the
  public screens are the same HTML for everyone. Read them with `useSyncExternalStore` and a server snapshot
  of `null` ("not known yet") that draws nothing: an empty-state sentence must not flash for someone who has
  records. Storage access is wrapped in `try`: a browser that blocks it behaves as if there were no records.
  A visit is recorded only by `RecordVisit`, which the detail page renders on a `200`. Do not use
  `usePathname` inside a `not-found.tsx`: the dev server refetched the page endlessly (22 requests in 3 s);
  `ForgetStation` reads `location` once instead. On the detail screen the speed is in the URL (`?speed=`,
  `replace scroll={false}`) and the picked heatmap cell is not (a history entry per cell would break back).
  The route `id` arrives encoded: decode it before the API call. The heatmap is one focusable group whose
  focus shows as a thicker outline on the picked cell, the second exception to the 3px focus ring. When a
  press removes the pressed control ("기록 지우기", "지금으로 돌아가기"), move focus to what replaces it.
  Corners are `rounded-pill` for things to press, none for information, and `rounded-box` only for a
  pressable box too tall to be a pill.
- **External I/O lives only in `client/` and `storage/`.** `transform/` is pure: no HTTP, no DB, no filesystem.
  SparkSession creation, s3a reads, and JDBC writes belong in `storage/`.
- **API vocabulary (`statId`, `chgerId`, `stat`, ...) is translated once in `transform/`** (`observations.py` for status
  deltas, `dims.py` for the master) into internal
  names (`stat_id`, `charger_id`, `status_code`). Everything downstream uses internal names only.
- **Three stores, one role each:** raw Parquet in SeaweedFS (lake; a completed run is immutable), Iceberg `stg`/`core` on SeaweedFS
  (DW: observations, facts, SCD2 dimensions), Postgres `mart`/`ops` (serving aggregates, current state, call log,
  quality metrics). `backend/` reads Postgres only.
- **One schema source per store.** Postgres: `storage/postgres/models.py` for the pipeline tables
  (Alembic autogenerates from it); Django models and migrations in `backend/` for the serving (mart) tables, which Spark
  writes over JDBC. Iceberg: `storage/lake/iceberg.py`, applied by an idempotent job (`CREATE TABLE IF NOT EXISTS`, add missing
  columns) — never Alembic. Alembic ignores the `iceberg` catalog schema.
- **Bulk loads never use `session.add` per row.** Postgres: Spark writes a JDBC staging table, then
  `INSERT ... ON CONFLICT`. Iceberg: `MERGE INTO` for every keyed table except small ones rewritten whole (`dim_date`, only when its content changed) (`WHEN NOT MATCHED INSERT` for
  ignore-on-conflict) — never plain `append`, which duplicates rows on rerun because Iceberg has no unique constraints.
- **Raw responses are stored as received** — all columns as strings, unknown fields kept. Type conversion happens in
  `transform/`.
- **`__init__.py` files are empty.** No logic, no re-exports. Import from the module (`from eonje.cli.app import main`).
  `__main__.py` only delegates.
- Settings are read in `config.py` only. Collection interval, daily limit, page size, served regions are all settings,
  never literals.

## Data Rules

- Every task is **idempotent per `run_id`**: rerunning the same run produces the same tables. Raw: a completed run (manifest
  present) is never fetched again, because the API only serves the last N minutes and a refetch would relabel new data
  and delete the original; only an incomplete run is cleared and fetched again. `stg.obs_status` and `core.evt_transition`: ignore on conflict (facts are append-only; corrections are new rows).
  `core.fact_session`: `MERGE` that inserts missing sessions and closes open ones only (a closed session is never
  touched again). Aggregates: once a day, recompute the whole recent window (last N weeks) and replace it.
- **Transforms keep one watermark per task** (`ops.transform_watermark`). Each task commits its own writes, then its
  own watermark; an upstream task's watermark caps what the downstream task may process.
  Observation loading (`dedupe_load_obs`), transition derivation (`derive_transitions`) and session building
  (`upsert_sessions`) are the exception: one
  watermark per dataset (delta, full), because a master run can finish late and a shared watermark would move past
  it. Observation loading processes only settled runs (max lag + collect timeout after `collected_at`), one batch
  per day. Transition derivation orders observations by `(observed_at, run_key)` and applies only observations
  newer than the one that set `charger_state`, so the two watermarks need no merging (design.md section 7).
- **A session is a span of status 3 built from transitions**, not from `last_ts`/`last_te`/`now_ts`: those fields
  mean different things per operator. It opens at a transition into 3 and closes at that charger's next transition.
  It measures occupancy, not charging. Do not add field-based session logic without reading design.md section 7
  ("세션") and section 12.
- **Iceberg maintenance runs daily** (`lake_maintenance_daily`): compact, then expire snapshots, then remove orphan
  files. Order matters: files replaced by compaction are deleted only when their snapshots expire. Compaction covers
  only the append-only tables (`stg.obs_status`, `core.evt_transition`) and only partitions before today (KST).
  Snapshots are kept for `EONJE_ICEBERG_SNAPSHOT_RETENTION_DAYS` (3) and the last 10 always stay. Pass
  catalog-qualified names (`table.full_name`) to Iceberg procedures; a bare `schema.table` logs a stack trace on
  every call. `lake-list-orphans` is the dry run of `lake-remove-orphans` (design.md section 7).
- Filters meant to prune Iceberg files must be top-level conjuncts on plain columns. A struct comparison or an OR
  across sources is not pushed down; select per source and union (see `storage/lake/sessions.py`).
  `load_dims` skips a master run that must not be applied (empty, truncated, row count dropped) without advancing its
  watermark; a later applied run moves the watermark past it.
- **Cross-store writes go Iceberg first, Postgres last.** Transition derivation commits `core.evt_transition` (MERGE),
  then updates `ops.charger_state` and its watermarks in one Postgres transaction. The driver does that write over
  one connection (temp table + COPY + `ON CONFLICT`), not executor-side JDBC, which cannot share a transaction with
  the watermark. Only that task writes `charger_state`, under a Postgres advisory lock; if the lock is taken the job
  exits with the skip code instead of waiting. Never the reverse order: a failed
  Iceberg commit after a state update loses transitions for good. `charger_state` is a derived cache rebuildable from
  `core.evt_transition` plus `stg.obs_status` (a charger's first observation sets state without a transition).
- `statUpdDt` alone never makes a transition (operator-dependent heartbeat). Transitions are derived by comparing
  against `charger_state`. Once an observation is a transition, its `at` is `stat_upd_dt` when that lies after the
  previous observation and not after `observed_at`, else `observed_at`: the time the new status was reported, not
  the exact transition time.
- Postgres has two schemas with one owner each. `mart` belongs to Django (`backend/`): its connection uses
  `search_path=mart,public`, `manage.py ensure_schema` creates the schema, and it must run before `migrate`
  (without the schema Postgres silently creates the tables in `public`). The pipeline tables stay in `public`
  under Alembic (`ops.` in the docs is still a target name). Keep table names unqualified in the models
  of both sides and in pipeline SQL for pipeline tables: both test harnesses run in a temporary schema through
  `search_path`. `eonje/` reaches a mart table through `EONJE_MART_SCHEMA` (default `mart`), given to the
  connection (`currentSchema` for Spark JDBC, `search_path` for the driver), never as a prefix in SQL: the pipeline
  connection's own `search_path` is `public`, so a bare `station` there is not `mart.station`. Alembic compares the default
  schema only, so it never sees `mart`. One role (`eonje`) for both; do not add roles or grants.
- **Mart table names and columns are the contract between `eonje/` and `backend/`** (`backend/mart/models.py`).
  Every model sets `db_table` (Django's default would be `mart_<model>`) and keeps the DW's internal column names.
  Code values are stored as received. Keys are a surrogate `id` plus a unique constraint on the natural key; the `id`
  changes on every reload, so never expose it. No database foreign keys between mart tables (`db_constraint=False`):
  the aggregate job replaces whole tables. `dow` is 1=Mon ... 7=Sun, as in `core.dim_date` (design.md section 6).
- **A station name is cleaned only on the way to the mart** (`clean_station_name` in `transform/text.py`, called by
  `mart_stations`). `core.dim_station.stat_nm` stays as received: cleaning it in `transform/dims.py` would write a new
  SCD2 row for every renamed station each time the rule changes. Only listed shapes are removed (leading
  underscores, one leading `(NN년)` or `(출입제한)`; inner underscores become spaces). Company marks such as `(주)`
  are part of the name: never strip "any leading parenthesis". `(임시중단 ...)` stays too: stripping a mark that is
  still true would show a closed station as usable. A new shape goes into `_NAME_MARKS`
  and into design.md section 6 ("충전소 이름의 정리"). The list is sorted and searched in the database by this
  column, so a name is never fixed in the API or the web.
- **Mart tables are replaced whole, never written in place.** Spark writes a staging table (`<table>__stg`) over
  JDBC; the driver then runs `TRUNCATE` + `INSERT ... SELECT` + drop staging in one transaction with a
  `lock_timeout`, leaving `id` out of the column list. Tables written by one job are swapped in the same
  transaction. A job with zero rows to write fails and leaves the mart as it was (and leaves its empty staging
  tables; the next run overwrites them). Staging names are fixed, so a mart job holds a Postgres advisory lock and
  exits with the skip code when another run has it (`cli/jobs/copy_dims.py`).
- **Large mart tables are swapped by rename** (`MartTable(..., swap=True)`: `agg_occupancy_hourly`,
  `agg_station_hourly`, `agg_station_speed_hourly`), because `TRUNCATE` blocks readers until commit (61 s at 12.8M rows). `prepare_tables`
  loads `<table>__new`, a `LIKE ... INCLUDING ALL` copy, outside the swap transaction and drops the staging
  table; `replace_tables` then locks the target, fails with `MartShapeError` if its columns, check constraints
  or indexes differ from the copy (a migration ran in between; swapping would silently undo it), renames the
  copy in, drops the old table and gives indexes, constraints and the `id` sequence their original names back
  (Django migrations find them by name). Compare catalog objects by column name, never by column number: a
  dropped column leaves a gap that the copy does not have. The pipeline never states a mart column type or constraint: the
  structure is copied from the live table. Do not put on a mart table what `LIKE` does not copy (a foreign key,
  a trigger, a view over it, storage options such as autovacuum settings, row security, per-role grants) or two
  indexes with the same definition: the swap refuses them or cannot pair them. Small tables in the same job
  (`agg_period`) keep `TRUNCATE` and change in the same transaction, after the swaps: the lock on a big table
  may wait behind a long query, and a small table truncated first would block its readers for that long
  (design.md section 6, "큰 테이블의 교체").
- **The aggregate job skips, not fails, when transforms are behind.** `agg-occupancy` runs only when the delta
  watermarks of `derive_transitions` and `upsert_sessions` have both reached the end of the window (yesterday's
  end, KST); otherwise it exits with the skip code and the mart keeps the previous day. A window with no
  observed time at all fails instead of writing zeros. Runs collected after those watermarks do not count as
  observed time: their transitions are not sessions yet.
- **`ev_aggregate_daily` runs its tasks (`agg_occupancy`, `copy_dims`) without a dependency between them**: neither
  reads the other's output, and one failing or skipping must not stop the other. Mart tasks set
  `skip_on_exit_code=SKIPPED`; a skipped day is not retried (the next day recomputes the whole window). It
  has been on in production since 2026-12-15. Its timeouts and memory limit fit the first hand run there (444 s,
  driver 931 MiB) and the first scheduled run (about 422 s and 22 s, both done before 04:09 KST); a few more
  days are still to be watched (design.md sections 6, 7 and 12).
- A model change needs its migration in the same commit (`make backend-check` runs `makemigrations --check`). Run
  `uv run ruff format backend/mart/migrations` on a new migration before `make format`: generated lines are too
  long and the check step stops first. A new Django app also needs its `COPY` line in `docker/backend/Dockerfile` and its path in the `deploy` filter of
  `.github/workflows/ci.yml` (the filter lists what the image copies, so a change to `backend/tests/` does not deploy).
- Timestamps collected from Spark to the driver are naive in the Python process's timezone. Select
  `unix_micros(...)` and rebuild a UTC datetime (see `storage/lake/transitions.py`).
- All timestamps are timezone-aware. Naive datetimes are rejected at the storage boundary; stored values are UTC.
- Unknown status codes are stored, never rejected. Do not hardcode status enums; map at aggregation time via `codes/`.
- Missing observation windows are "unknown", not "available". They never enter an occupancy denominator.
- The daily API limit (`EONJE_API_DAILY_LIMIT`) must never be exceeded. Every call is logged to `api_call_log`;
  `budget/` decides before any fetch. This covers the EvCharger API only: holiday API calls (`client/holidays.py`) are
  not logged there, because every row in that table counts against the EvCharger budget.

## Spark Rules

- Collection is plain Python; every transform/aggregate after it runs on Spark (single engine, standalone, client mode).
- Read/write only via `s3a://` (SeaweedFS S3), the Iceberg catalog, and JDBC — never local paths (executors on other
  nodes cannot see them).
- **Iceberg tables only by catalog name** (`lake.stg.obs_status`), never by writing Parquet to their path. Partition by a
  KST date column per table (`*_date`: `observed_date`, `at_date`, `started_date`), not `days()` (UTC). Tables are
  compacted and snapshots expired daily.
- **`MERGE` conditions include the partition column range** taken from the source as date literals, because Spark rejects
  subqueries in `MERGE ... ON` (`t.observed_date IN (date'2026-11-03', ...)` plus the
  key). Matching on the key alone scans the whole, ever-growing table every run.
- No `collect()` / `toPandas()` on large data. Set `spark.sql.session.timeZone=Asia/Seoul`.
- jars and packages are baked into the `eonje-spark` image; never fetched at runtime. pyspark is the `spark` extra
  (`make install` installs it; plain `uv sync` drops it).
- Build the SparkSession only through `storage/lake/spark.py` (`spark_session`); never set `spark.sql.catalog.lake.*` by hand.
- Only one `iceberg_tables` may exist in the `eonje` DB (the `iceberg` schema). The JDBC catalog checks for it without a
  schema and silently skips creating it if another schema has one.
- Transforms are watermark-based: process every unprocessed raw run, not just the current one.
- A `MERGE` source must not reference the target table: a temp view over a DataFrame that reads the target fails to
  plan on Spark 4.1. Materialize it first with `freeze` from `storage/lake/merge.py`, never a bare
  `localCheckpoint()`: the default keeps the result in executor memory until the driver GCs, and a job looping
  over batches ran out of heap that way. Drop the temp view once the `MERGE` is done (`dropTempView`, in `finally`).
- Modules that import pyspark at import time (`transform/dims.py`, `transform/observations.py`, `transform/text.py`,
  `transform/transitions.py`, `transform/sessions.py`, `transform/mart_dims.py`, `transform/occupancy.py`, and the
  flows that import them:
  `load/dims.py`, `load/observations.py`, `load/transitions.py`, `load/sessions.py`, `load/mart_dims.py`,
  `load/occupancy.py`) are
  imported inside a job's `run()`, never at the top of a job module: the registry imports every job and the
  collector image has no pyspark.
  Modules that are plain Python or import pyspark only inside functions (`transform/dates.py`, `load/dates.py`,
  `load/pending.py`, `load/observed.py`, `storage/lake/`) are imported at the top, as `cli/jobs/load_dim_date.py` does. So nothing under
  `storage/` may import from `transform/` (except `transform/dates.py`).

## Runtime & Deployment

- Images per runtime under `docker/`; image name = folder name (`eonje-collector`, `eonje-spark`, `eonje-ml`,
  `eonje-backend`, `eonje-web`).
  Same entrypoint for every task image: `python -m eonje.cli <job> --run-id <id> --run-after <iso8601>`. Airflow's image never contains eonje or Spark.
  `eonje-backend` runs gunicorn on port 8000. Its compose service has no profile: the deploy script's final `up`
  starts it and waits for its health check, and `make up` starts it on a dev PC too (build the image first, and
  set `DJANGO_DEBUG=1` or a secret key in the env file). It is not public: the host port opens on `BACKEND_BIND`
  only (the Tailscale address in production). Right after the pull the deploy script runs `manage.py check`
  through the `backend` service, so a setting that cannot be parsed stops the deploy before anything is replaced.
  A rollback to a sha whose compose file still has the `backend` profile leaves the backend running on the newer image.
  The same image runs the `backend-migrate` tool service, which
  the deploy script runs after Alembic (`ensure_schema`, then `migrate`; design.md sections 8.3 and 9). So a merged
  model change alters the production schema: keep mart migrations compatible with the previous image. Its database
  address is `EONJE_DATABASE_URL`, the one setting it shares with the pipeline. The settings model hides input
  values in validation errors (`hide_input_in_errors`): deploy logs are public and the input includes that URL.
- The deploy workflow file that runs on a rollback is the one on `main`; only the compose file and script come
  from the target sha. Decide which images a sha needs from that sha's compose file, never from a fixed list.
- Images are pushed to GHCR tagged with the git sha. **No code on servers**: a node holds only `compose.yaml`, `.env`,
  and volumes; nobody runs `git pull` or `pip install` there. DAGs reach Airflow via GitDagBundle tracking the `deploy` ref, which CD moves after images are pushed.
- Node A (always on): Airflow, Postgres, SeaweedFS (S3), collector, API, cloudflared, Spark master (+worker until B).
  Node B (added on measured need): Spark worker, monitoring, local backup, model training. Stateful services stay on A.
- No inbound ports: public traffic via Cloudflare Tunnel, admin access via Tailscale.
- Details: `docs/design.md` sections 2.3, 2.5, 8.

## Error Handling Convention

- `client/`: retry transient HTTP errors with backoff (tenacity); raise after exhaustion. Never swallow a failed page
  silently — log it to `api_call_log` with the result code.
- `transform/`: raise on contract violations (missing required column); never catch broadly.
- `storage/`: raise on write failure. Writes are transactional per task.
- Unknown fields/codes in API responses are **not** errors: keep and report.

## Common Commands

All commands via **Makefile** (`make help` lists targets):

```
make install      # uv sync --all-extras
make hooks        # install the git hooks: pre-commit and pre-push (once per clone)
make check        # lint + typecheck + test — same as CI
make test ARGS="-k cli"
make test-debug   # -x -vv -l -s, stop at first failure with locals
make test-db      # tests that need Postgres (make up first)
make test-spark ARGS="-k dims"   # Spark tests inside the eonje-spark image (make build first); runs in
                                 # SPARK_TEST_WORKERS parallel workers (default 2), one Spark each
make build        # build runtime images under docker/ (eonje-collector:dev)
make run JOB=fetch-delta RUN_ID=manual__x RUN_AFTER=2026-10-28T01:10:00+00:00
make copy-dims    # copy the current dimensions to mart.station/mart.charger (after make load-dims, make backend-migrate)
make agg-occupancy RUN_AFTER=2026-11-09T00:00:00+00:00   # compute the occupancy aggregate and replace mart.agg_*;
                  # the window ends the day before RUN_AFTER (KST); without RUN_AFTER it is now
make backend-install   # backend/ has its own environment (backend/.venv)
make backend-migrate   # create the mart schema, then migrate (make up first)
make backend-migrate-image   # the same through the image, as the deploy does (make build, make up first)
make backend-check     # backend: ruff + mypy + manage.py check + makemigrations --check + pytest — same as CI
                       # (tests need Postgres: make up first)
make backend-test ARGS="tests/test_health.py"   # paths relative to backend/
make backend-schema    # regenerate backend/schema.yaml (run after an API change, commit the result)
make backend-run       # Django dev server on 127.0.0.1:8000 (DJANGO_DEBUG=1); Swagger UI at /docs
make backend-up        # restart only the backend container (make up starts it too); make backend-down removes it
make web-install       # web/ dependencies from the lockfile (needs Node 26 and pnpm 12; no corepack in Node 26)
make web-check         # web: ESLint + Prettier check + tsc + Vitest + next build — same as CI
make web-test ARGS="tests/app/healthz.test.ts"   # paths relative to web/
make web-run           # Next dev server on 127.0.0.1:3000; API=http://<addr>:8000 points it at another backend
                       # (the node's Tailscale address shows production data; never write that address in the repo)
make web-types         # regenerate web/src/api/schema.d.ts from the backend's /schema (make backend-run first)
make web-up            # web container (make up leaves it out: the dev server uses port 3000); make web-down removes it
```

## Output Language
- Write reports, questions, review findings, and summaries addressed to the user in **Korean**.
- Keep code, identifiers, test names, commit messages, and PR titles/bodies in English.
- Code comments and docstrings are written in **Korean** (the existing code is; this rule follows it). Test comments
  (GIVEN/WHEN/THEN) stay in English.
- When editing an existing file, keep the file's own language (`docs/` is written in Korean).

## Automatic Checks

- After you edit or write a `.py` file, a hook runs ruff on it (`.claude/hooks/ruff_edited.py`). It fixes what it
  can and tells you what is left; if it says the file was rewritten, read the file again before the next edit.
  Unused imports are reported, not removed.
- `.env` is off limits: the `Read(./.env)` deny rule covers file tools and `.claude/hooks/guard_env.py` refuses shell
  commands that name it. Use the make targets (they pass the env file themselves) or `infra/.env.example`; if a
  value is needed, ask the user. Do not look for another way to read it.
- A commit that touches `eonje/` runs `tests/unit/cli/test_registry.py` (the registry must import without pyspark).
  A push runs `make check`. DB and Spark tests are not in any hook: run them with the make targets.

## Git & PR Conventions

- Managed via custom commands: `/commit`, `/create-pr`, `/review`
- A feature, fix, or chore that becomes a pull request follows `.claude/skills/feature-flow/SKILL.md`
- Branch from `main`; never commit to `main` directly
- Squash merge PRs (`gh pr merge --squash`); PR title follows Conventional Commits
- Never commit `.env`, service keys, or fixtures containing a key
