import { createServer, type RequestListener, type Server } from "node:http";
import type { AddressInfo } from "node:net";

import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { unwrap } from "@/api/envelope";

let called: string[];
let server: Server | undefined;

/** The app's own `api` over the real fetch, with a local server in place of the backend. */
async function apiServedBy(listener: RequestListener) {
  const started = createServer(listener);
  server = started;
  await new Promise<void>((resolve) => started.listen(0, "127.0.0.1", resolve));
  const { port } = started.address() as AddressInfo;
  // Take back the fetch stubbed for every test: these tests are about the real one
  vi.unstubAllGlobals();
  vi.stubEnv("API_BASE_URL", `http://127.0.0.1:${port}`);
  const { api } = await import("@/api/client");
  return api;
}

/** Keeps the real timeout signal but makes it fire after 300 ms, whatever the client asks for. */
function shortenTimeout() {
  const timeout = AbortSignal.timeout.bind(AbortSignal);
  vi.spyOn(AbortSignal, "timeout").mockImplementation(() => timeout(300));
}

beforeEach(() => {
  called = [];
  // Failures are logged on purpose; keep them out of the test output
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.stubEnv("API_BASE_URL", "http://backend.test:8000");
  vi.stubGlobal("fetch", async (request: Request) => {
    called.push(`${request.method} ${request.url}`);
    return Response.json({ code: 200, message: "OK", data: {} });
  });
  // The client is built once per module load and keeps the fetch and the address of that moment
  vi.resetModules();
});

afterEach(() => {
  server?.close();
  // The servers that never finish an answer still hold their connection
  server?.closeAllConnections();
  server = undefined;
  // A replaced AbortSignal.timeout left in place would break the calls of the next test
  vi.restoreAllMocks();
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

test("a call is given eight seconds", async () => {
  // GIVEN a client for the configured backend
  const timeout = vi.spyOn(AbortSignal, "timeout");
  const { api } = await import("@/api/client");

  // WHEN something is asked for
  await api().GET("/v1/districts");

  // THEN the limit is the one of design.md: longer than the 5 s at which the backend cuts a query
  expect(timeout).toHaveBeenCalledExactlyOnceWith(8000);
});

test("a backend that accepts the connection and never answers is unreachable", async () => {
  // GIVEN a server that takes the request and stays silent
  shortenTimeout();
  const api = await apiServedBy(() => {});

  // WHEN it is asked for the districts
  const result = await unwrap(api().GET("/v1/districts"));

  // THEN the wait ends in a value, not in an exception
  expect(result).toStrictEqual({ ok: false, status: null, reason: "unreachable" });
});

test("a backend that stops in the middle of the body is unreachable", async () => {
  // GIVEN a server that sends the status and the start of the body, and then nothing
  shortenTimeout();
  const api = await apiServedBy((_request, response) => {
    response.writeHead(200, { "Content-Type": "application/json" });
    response.write('{"code":200,');
  });

  // WHEN it is asked for the districts
  const result = await unwrap(api().GET("/v1/districts"));

  // THEN the limit also covers reading the body, and the 200 that came is not reported
  expect(result).toStrictEqual({ ok: false, status: null, reason: "unreachable" });
});

test("a backend that answers in time gives its data", async () => {
  // GIVEN a server that answers at once
  const api = await apiServedBy((_request, response) => {
    response.writeHead(200, { "Content-Type": "application/json" });
    response.end(JSON.stringify({ code: 200, message: "OK", data: { results: [] } }));
  });

  // WHEN it is asked for the districts
  const result = await unwrap(api().GET("/v1/districts"));

  // THEN the time limit does not get in the way
  expect(result).toStrictEqual({ ok: true, data: { results: [] } });
});
