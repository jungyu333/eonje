// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { components } from "@/api/schema";
import type { SearchParams } from "@/find/conditions";

type StationList = components["schemas"]["StationList"];
type Path = "/v1/stations" | "/v1/districts" | "/v1/facilities";

const { redirect } = vi.hoisted(() => ({ redirect: vi.fn<(url: string) => never>() }));
vi.mock("next/navigation", () => ({ redirect, usePathname: () => "/" }));

const STATIONS: StationList = {
  count: 21,
  page: 2,
  page_size: 20,
  now: { dow: 6, hour: 14 },
  period: null,
  results: [
    {
      id: "ME000001",
      name: "강남구청 주차장",
      address: "서울 강남구 1",
      lat: 37.5172,
      lng: 127.0473,
      sigungu_code: "11680",
      facility: { code: "B0", label: "주차" },
      restricted: null,
      charger_count: { total: 10, fast: 2, slow: 8 },
      abnormal_count: 0,
      out_of_service: false,
      summary: { kind: "no_data", text: "아직 기록이 모자라요" },
      occupancy: null,
    },
  ],
};
const DISTRICTS = { results: [{ code: "11680", label: "강남구", station_count: 1062 }] };
const FACILITIES = { results: [{ code: "B0", label: "주차", station_count: 3 }] };

function success(data: unknown) {
  return () => Response.json({ code: 200, message: "OK", data });
}

function failure(status: number, reason: string, fields?: Record<string, string[]>) {
  const data = fields === undefined ? { reason } : { reason, fields };
  return () => Response.json({ code: status, message: "Failed.", data }, { status });
}

/** The addresses the page asked the backend for. */
let called: URL[];

/** A backend where everything works, except the paths given. */
function serve(answers: Partial<Record<Path, () => Response>> = {}) {
  const all: Record<string, () => Response> = {
    "/v1/stations": success(STATIONS),
    "/v1/districts": success(DISTRICTS),
    "/v1/facilities": success(FACILITIES),
    ...answers,
  };
  vi.stubGlobal("fetch", async (request: Request) => {
    const url = new URL(request.url);
    called.push(url);
    const answer = all[url.pathname];
    if (answer === undefined) throw new Error(`no answer for ${url.pathname}`);
    return answer();
  });
}

function calledPaths(): string[] {
  return called.map((url) => url.pathname).sort();
}

/** What the page gives back for an address: something to draw, or a rejection. */
async function findPage(searchParams: SearchParams) {
  const { default: FindPage } = await import("@/app/page");
  return FindPage({
    params: Promise.resolve({}),
    searchParams: Promise.resolve(searchParams),
  });
}

beforeEach(() => {
  called = [];
  // The real one also throws, so that nothing after it runs
  redirect.mockReset().mockImplementation((url) => {
    throw new Error(`redirected to ${url}`);
  });
  // Failures are logged on purpose; keep them out of the test output
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.stubEnv("API_BASE_URL", "http://backend.test:8000");
  // The client is built once per module load and keeps the address of that moment
  vi.resetModules();
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("without conditions", () => {
  test.each<[string, SearchParams]>([
    ["an empty query", {}],
    ["only an unknown name", { utm_source: "x" }],
    ["only a page", { page: "2" }],
  ])("%s shows the first screen and asks only for the areas", async (_case, searchParams) => {
    // GIVEN a backend that works
    serve();

    // WHEN the page is opened
    render(await findPage(searchParams));

    // THEN no list is asked for
    expect(calledPaths()).toEqual(["/v1/districts"]);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("충전소가 언제 붐비는지");
  });

  test("a failure of the areas is thrown", async () => {
    // GIVEN a backend that cannot give the areas
    serve({ "/v1/districts": failure(500, "server_error") });

    // WHEN the page is opened
    // THEN the error screen gets it
    await expect(findPage({})).rejects.toMatchObject({
      name: "ApiFailure",
      status: 500,
      reason: "server_error",
    });
  });
});

describe("with conditions", () => {
  test("the list and both sets of options are asked for and the results are shown", async () => {
    // GIVEN a backend that works
    serve();

    // WHEN the second page of a search is opened
    render(await findPage({ q: "강남", page: "2" }));

    // THEN each of the three is asked for once, and the station is on the screen
    expect(calledPaths()).toEqual(["/v1/districts", "/v1/facilities", "/v1/stations"]);
    expect(screen.getByRole("heading", { level: 1, name: "찾기" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /강남구청 주차장/ })).toHaveAttribute(
      "href",
      "/stations/ME000001",
    );
  });

  test("the list is asked for with the conditions of the address and the page size", async () => {
    // GIVEN a backend that works
    serve();

    // WHEN the second page of a search is opened
    await findPage({ q: "강남", page: "2" });

    // THEN the query has those and nothing else
    const stations = called.find((url) => url.pathname === "/v1/stations");
    expect(Object.fromEntries(stations!.searchParams)).toEqual({
      q: "강남",
      page: "2",
      page_size: "20",
    });
  });
});

describe("wrong values", () => {
  test.each<[string, SearchParams, string[], string]>([
    [
      "the search word when it was right",
      { q: "강남", page: "0", speed: "x" },
      ["page", "speed"],
      "/?q=%EA%B0%95%EB%82%A8",
    ],
    ["the first screen when nothing else was asked", { speed: "x" }, ["speed"], "/"],
  ])("the visitor is sent on to %s", async (_case, searchParams, names, href) => {
    // GIVEN a backend that refuses those values
    const fields = Object.fromEntries(names.map((name) => [name, ["Wrong value."]]));
    serve({ "/v1/stations": failure(400, "invalid", fields) });

    // WHEN the page is opened
    // THEN the address without them is opened instead
    await expect(findPage(searchParams)).rejects.toThrow("redirected to");
    expect(redirect).toHaveBeenCalledExactlyOnceWith(href);
  });

  test("an error about a name that is not in the address is thrown", async () => {
    // GIVEN a backend that refuses what the web app itself adds
    serve({ "/v1/stations": failure(400, "invalid", { page_size: ["Wrong value."] }) });

    // WHEN the page is opened
    // THEN it is not sent to the same address again and again
    await expect(findPage({ q: "강남" })).rejects.toMatchObject({
      name: "ApiFailure",
      status: 400,
      reason: "invalid",
    });
    expect(redirect).not.toHaveBeenCalled();
  });
});

describe("failures", () => {
  test.each<Path>(["/v1/stations", "/v1/districts", "/v1/facilities"])(
    "a failure of %s alone is thrown",
    async (path) => {
      // GIVEN a backend where only that one fails
      serve({ [path]: failure(500, "server_error") });

      // WHEN a search is opened
      // THEN the error screen gets it: half a screen is not shown
      await expect(findPage({ q: "강남" })).rejects.toMatchObject({
        name: "ApiFailure",
        status: 500,
        reason: "server_error",
      });
    },
  );

  test("a backend that cannot be reached is thrown as unreachable", async () => {
    // GIVEN no connection to the backend
    vi.stubGlobal("fetch", async () => {
      throw new TypeError("fetch failed");
    });

    // WHEN a search is opened
    // THEN the failure has no status
    await expect(findPage({ q: "강남" })).rejects.toMatchObject({
      name: "ApiFailure",
      status: null,
      reason: "unreachable",
    });
  });
});
