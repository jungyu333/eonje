import createClient from "openapi-fetch";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { unwrap } from "@/api/envelope";
import type { paths } from "@/api/schema";

/** The real client over a stubbed fetch, so that `unwrap` receives what the library really returns. */
function clientAnswering(fetch: () => Promise<Response>) {
  return createClient<paths>({ baseUrl: "http://backend.test:8000", fetch });
}

/** The app's own `api` over a stubbed global fetch that answers 200 with `body` as JSON. */
async function apiAnsweringOk(body: unknown) {
  vi.stubEnv("API_BASE_URL", "http://backend.test:8000");
  vi.stubGlobal("fetch", async () => Response.json(body));
  // The client is built once per module load and keeps the fetch of that moment
  vi.resetModules();
  const { api } = await import("@/api/client");
  return api;
}

/** Bodies that are valid JSON but not `{code, message, data}`, as another service could answer. */
const NOT_ENVELOPES: { name: string; body: unknown }[] = [
  { name: "an object without data", body: { status: "ok" } },
  { name: "a JSON string", body: "hello" },
  { name: "null", body: null },
];

beforeEach(() => {
  // Failures are logged on purpose; keep them out of the test output
  vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

test("a success gives the data without the envelope", async () => {
  // GIVEN a backend that answers with one district
  const data = { results: [{ code: "11680", label: "강남구", station_count: 3 }] };
  const client = clientAnswering(async () => Response.json({ code: 200, message: "OK", data }));

  // WHEN the answer is unwrapped
  const result = await unwrap(client.GET("/v1/districts"));

  // THEN only the data is left
  expect(result).toStrictEqual({ ok: true, data });
});

test("an error gives the status and the reason without the message", async () => {
  // GIVEN a backend that does not know the station
  const client = clientAnswering(async () =>
    Response.json(
      { code: 404, message: "Station not found.", data: { reason: "station_not_found" } },
      { status: 404 },
    ),
  );

  // WHEN the answer is unwrapped
  const result = await unwrap(
    client.GET("/v1/stations/{stat_id}", { params: { path: { stat_id: "NOPE" } } }),
  );

  // THEN the reason is there, and neither the message nor an empty `fields` is
  expect(result).toStrictEqual({ ok: false, status: 404, reason: "station_not_found" });
});

test("invalid input also gives the fields that were wrong", async () => {
  // GIVEN a backend that rejects the page number
  const fields = { page: ["A valid integer is required."] };
  const client = clientAnswering(async () =>
    Response.json(
      { code: 400, message: "Invalid input.", data: { reason: "invalid", fields } },
      { status: 400 },
    ),
  );

  // WHEN the answer is unwrapped
  const result = await unwrap(client.GET("/v1/stations", { params: { query: { page: 0 } } }));

  // THEN the wrong fields come with the reason
  expect(result).toStrictEqual({ ok: false, status: 400, reason: "invalid", fields });
});

test("a reason this web version does not know is passed on as it came", async () => {
  // GIVEN a newer backend with a reason that is not in the schema
  const client = clientAnswering(async () =>
    Response.json(
      { code: 429, message: "Too many requests.", data: { reason: "throttled" } },
      { status: 429 },
    ),
  );

  // WHEN the answer is unwrapped
  const result = await unwrap(client.GET("/v1/districts"));

  // THEN the reason is kept, not replaced
  expect(result).toStrictEqual({ ok: false, status: 429, reason: "throttled" });
});

test("a backend that cannot be reached is unreachable with no status", async () => {
  // GIVEN a connection that fails before any answer
  const client = clientAnswering(async () => {
    throw new TypeError("fetch failed");
  });

  // WHEN the request is unwrapped
  const result = await unwrap(client.GET("/v1/districts"));

  // THEN the failure is a value, not an exception
  expect(result).toStrictEqual({ ok: false, status: null, reason: "unreachable" });
});

test("an error page from a proxy is unreachable with its status", async () => {
  // GIVEN a proxy that answers 502 with HTML in place of the backend
  const client = clientAnswering(
    async () =>
      new Response("<html><body>502 Bad Gateway</body></html>", {
        status: 502,
        headers: { "Content-Type": "text/html" },
      }),
  );

  // WHEN the answer is unwrapped
  const result = await unwrap(client.GET("/v1/districts"));

  // THEN it is told apart from an error of the backend
  expect(result).toStrictEqual({ ok: false, status: 502, reason: "unreachable" });
});

test.each(NOT_ENVELOPES)("a 200 whose body is $name is unreachable", async ({ body }) => {
  // GIVEN an address that answers 200 with something other than the envelope
  const api = await apiAnsweringOk(body);

  // WHEN the answer is unwrapped
  const result = await unwrap(api().GET("/v1/districts"));

  // THEN it is a failure with the status that came, not a success without data
  expect(result).toStrictEqual({ ok: false, status: 200, reason: "unreachable" });
});

test.each(NOT_ENVELOPES)("a 200 whose body is $name is logged", async ({ body }) => {
  // GIVEN an address that answers 200 with something other than the envelope
  const api = await apiAnsweringOk(body);

  // WHEN the answer is unwrapped
  await unwrap(api().GET("/v1/districts"));

  // THEN the server log has a trace of it
  expect(console.error).toHaveBeenCalledOnce();
});

test("a success whose data is null is still a success", async () => {
  // GIVEN a backend that answers with the envelope around null
  const api = await apiAnsweringOk({ code: 200, message: "OK", data: null });

  // WHEN the answer is unwrapped
  const result = await unwrap(api().GET("/v1/districts"));

  // THEN having the data key is enough, whatever its value
  expect(result).toStrictEqual({ ok: true, data: null });
});
