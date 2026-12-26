import { afterEach, beforeEach, expect, test, vi } from "vitest";

let called: string[];

beforeEach(() => {
  called = [];
  vi.stubEnv("API_BASE_URL", "http://backend.test:8000");
  vi.stubGlobal("fetch", async (request: Request) => {
    called.push(`${request.method} ${request.url}`);
    return Response.json({ code: 200, message: "OK", data: {} });
  });
  // The client is built once per module load and keeps the fetch and the address of that moment
  vi.resetModules();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

test("a station is asked for at the configured address with its ID in the path", async () => {
  // GIVEN a client for the configured backend
  const { api } = await import("@/api/client");

  // WHEN one station is asked for
  await api().GET("/v1/stations/{stat_id}", { params: { path: { stat_id: "PL000809" } } });

  // THEN the ID takes the place of the path parameter
  expect(called).toEqual(["GET http://backend.test:8000/v1/stations/PL000809"]);
});

test("the station list is asked for with its filters in the query string", async () => {
  // GIVEN a client for the configured backend
  const { api } = await import("@/api/client");

  // WHEN the list is asked for with filters
  await api().GET("/v1/stations", {
    params: { query: { speed: "fast", restricted: false, page: 2 } },
  });

  // THEN each filter is a query parameter under its API name
  expect(called).toEqual([
    "GET http://backend.test:8000/v1/stations?speed=fast&restricted=false&page=2",
  ]);
});
