import { afterEach, describe, expect, test, vi } from "vitest";

import {
  type ConditionKey,
  type Conditions,
  findHref,
  hasConditions,
  hasFilters,
  lastPage,
  listValues,
  PAGE_SIZE,
  readConditions,
  type SearchParams,
  toApiQuery,
  withCondition,
  withoutFields,
  withoutFilters,
  withPage,
} from "@/find/conditions";

describe("readConditions", () => {
  test("the six known names are read as they are written, wrong values too", () => {
    // GIVEN a query with every known name, two of them with values the API refuses
    const searchParams = {
      q: "강남",
      sigungu_code: "11680,11650",
      facility: "A0",
      speed: "x",
      restricted: "false",
      page: "0",
    };

    // WHEN the conditions are read
    const conditions = readConditions(searchParams);

    // THEN nothing is checked or converted: the API tells which value is wrong
    expect(conditions).toStrictEqual({
      q: "강남",
      sigungu_code: "11680,11650",
      facility: "A0",
      speed: "x",
      restricted: "false",
      page: "0",
    });
  });

  test("unknown names are dropped", () => {
    // GIVEN a query with a tracking name and a name the screen decides by itself
    // WHEN the conditions are read
    const conditions = readConditions({ q: "a", utm_source: "mail", page_size: "100" });

    // THEN only the known name is left
    expect(conditions).toStrictEqual({ q: "a" });
  });

  test.each([
    ["empty", ""],
    ["only spaces", "   "],
    ["undefined", undefined],
  ])("a value that is %s counts as not given", (_case, value) => {
    // GIVEN a name without a real value next to one that has it
    // WHEN the conditions are read
    const conditions = readConditions({ q: value, speed: "fast" });

    // THEN the name has no key at all
    expect(conditions).toStrictEqual({ speed: "fast" });
  });

  test("spaces around a value are removed", () => {
    // GIVEN a value with a space on both sides
    // WHEN the conditions are read
    const conditions = readConditions({ q: " 강남 " });

    // THEN only the word is left
    expect(conditions).toStrictEqual({ q: "강남" });
  });

  test("the last value of a repeated name is used", () => {
    // GIVEN a name that came twice, which Next hands over as an array
    // WHEN the conditions are read
    const conditions = readConditions({ speed: ["fast", "slow"] });

    // THEN the last one wins, as in the backend
    expect(conditions).toStrictEqual({ speed: "slow" });
  });

  test("an empty query gives empty conditions", () => {
    // GIVEN no query
    // WHEN the conditions are read
    const conditions = readConditions({});

    // THEN there are none
    expect(conditions).toStrictEqual({});
  });
});

describe("hasConditions", () => {
  test.each<[string, Conditions]>([
    ["no conditions", {}],
    ["only a page", { page: "2" }],
  ])("%s is nothing to look for", (_case, conditions) => {
    // GIVEN an address that names no station filter
    // WHEN it is asked whether there is something to look for
    const found = hasConditions(conditions);

    // THEN there is not
    expect(found).toBe(false);
  });

  test.each<[ConditionKey, string]>([
    ["q", "강남"],
    ["sigungu_code", "11680"],
    ["facility", "A0"],
    ["speed", "fast"],
    ["restricted", "false"],
  ])("%s alone is something to look for", (key, value) => {
    // GIVEN a single condition other than the page
    // WHEN it is asked whether there is something to look for
    const found = hasConditions({ [key]: value });

    // THEN there is
    expect(found).toBe(true);
  });
});

describe("hasFilters", () => {
  test.each<[string, Conditions]>([
    ["no conditions", {}],
    ["only a search word", { q: "강남" }],
    ["only a page", { page: "2" }],
    ["a search word and a page", { q: "강남", page: "2" }],
  ])("%s is no filter", (_case, conditions) => {
    // GIVEN an address that narrows nothing down
    // WHEN it is asked whether a filter is on
    const found = hasFilters(conditions);

    // THEN there is nothing to clear
    expect(found).toBe(false);
  });

  test.each<[ConditionKey, string]>([
    ["sigungu_code", "11680"],
    ["facility", "A0"],
    ["speed", "fast"],
    ["restricted", "false"],
    ["restricted", "true"],
  ])("%s=%s alone is a filter", (key, value) => {
    // GIVEN a single filter
    // WHEN it is asked whether a filter is on
    const found = hasFilters({ [key]: value });

    // THEN there is
    expect(found).toBe(true);
  });
});

describe("findHref", () => {
  test("no conditions give the bare address", () => {
    // GIVEN no conditions
    // WHEN the address is made
    const href = findHref({});

    // THEN there is no question mark left behind
    expect(href).toBe("/");
  });

  test("the names are always written in the same order", () => {
    // GIVEN every condition, put in backwards
    const conditions: Conditions = {
      page: "2",
      restricted: "false",
      speed: "fast",
      facility: "A0",
      sigungu_code: "11680",
      q: "a",
    };

    // WHEN the address is made
    const href = findHref(conditions);

    // THEN the order does not follow the object
    expect(href).toBe("/?q=a&sigungu_code=11680&facility=A0&speed=fast&restricted=false&page=2");
  });

  test("names that are missing leave no gap in the order", () => {
    // GIVEN three conditions, put in backwards
    // WHEN the address is made
    const href = findHref({ page: "2", speed: "fast", q: "a" });

    // THEN only those three are written
    expect(href).toBe("/?q=a&speed=fast&page=2");
  });

  test.each<[string, Conditions, string]>([
    [
      "Korean, a space and an ampersand",
      { q: "강남 역&a" },
      "/?q=%EA%B0%95%EB%82%A8+%EC%97%AD%26a",
    ],
    ["a comma", { sigungu_code: "11680,11650" }, "/?sigungu_code=11680%2C11650"],
  ])("%s in a value is encoded", (_case, conditions, expected) => {
    // GIVEN a value with characters that mean something else in an address
    // WHEN the address is made
    const href = findHref(conditions);

    // THEN they are escaped
    expect(href).toBe(expected);
  });

  test("reading the address back gives the same conditions", () => {
    // GIVEN every condition, with values that need encoding
    const conditions: Conditions = {
      q: "강남 역&a",
      sigungu_code: "11680,11650",
      facility: "A0",
      speed: "fast",
      restricted: "false",
      page: "3",
    };

    // WHEN the address is made and its query is read again
    const query = new URL(findHref(conditions), "http://web.test").searchParams;
    const searchParams: SearchParams = Object.fromEntries(query);

    // THEN nothing is lost or changed on the way
    expect(readConditions(searchParams)).toStrictEqual(conditions);
  });
});

describe("withCondition", () => {
  test("a new condition is added and the others stay", () => {
    // GIVEN a search
    // WHEN a speed is chosen
    const next = withCondition({ q: "a" }, "speed", "fast");

    // THEN both are there
    expect(next).toStrictEqual({ q: "a", speed: "fast" });
  });

  test("a condition that is already there takes the new value", () => {
    // GIVEN a search with a speed
    // WHEN the other speed is chosen
    const next = withCondition({ q: "a", speed: "fast" }, "speed", "slow");

    // THEN the old value is gone
    expect(next).toStrictEqual({ q: "a", speed: "slow" });
  });

  test("undefined takes the condition out", () => {
    // GIVEN a search with a speed
    // WHEN the speed is cleared
    const next = withCondition({ q: "a", speed: "fast" }, "speed", undefined);

    // THEN its key is gone, not left as undefined
    expect(next).toStrictEqual({ q: "a" });
  });

  test.each<[string, string | undefined, Conditions]>([
    ["setting", "slow", { q: "a", speed: "slow" }],
    ["clearing", undefined, { q: "a" }],
  ])("%s a condition goes back to the first page", (_case, value, expected) => {
    // GIVEN the third page of a filtered list
    // WHEN the filter changes
    const next = withCondition({ q: "a", speed: "fast", page: "3" }, "speed", value);

    // THEN the page is not carried over to the new list
    expect(next).toStrictEqual(expected);
  });

  test.each([
    ["setting", "slow"],
    ["clearing", undefined],
  ])("%s a condition leaves the given object alone", (_case, value) => {
    // GIVEN conditions that other links on the screen also start from
    const conditions: Conditions = { q: "a", speed: "fast", page: "3" };

    // WHEN one link changes a condition
    withCondition(conditions, "speed", value);

    // THEN the original is as it was
    expect(conditions).toStrictEqual({ q: "a", speed: "fast", page: "3" });
  });
});

describe("withoutFilters", () => {
  const FILTERS: Conditions = {
    sigungu_code: "11680",
    facility: "A0",
    speed: "fast",
    restricted: "false",
  };

  test("only the search word is left", () => {
    // GIVEN the third page of a search with every filter on
    // WHEN the filters are cleared
    const next = withoutFilters({ q: "강남", ...FILTERS, page: "3" });

    // THEN the word is searched again from the first page
    expect(next).toStrictEqual({ q: "강남" });
  });

  test("without a search word nothing is left", () => {
    // GIVEN the third page of a list with every filter on and no word
    // WHEN the filters are cleared
    const next = withoutFilters({ ...FILTERS, page: "3" });

    // THEN there is no key for the word either, and the address is the first screen
    expect(next).toStrictEqual({});
    expect(findHref(next)).toBe("/");
  });

  test("the given object is left alone", () => {
    // GIVEN conditions that other links on the screen also start from
    const conditions: Conditions = { q: "a", speed: "fast", page: "3" };

    // WHEN one link clears the filters
    withoutFilters(conditions);

    // THEN the original is as it was
    expect(conditions).toStrictEqual({ q: "a", speed: "fast", page: "3" });
  });
});

describe("withPage", () => {
  test("a later page is written as text and the others stay", () => {
    // GIVEN a search on its first page
    // WHEN the fourth page is chosen
    const next = withPage({ q: "a" }, 4);

    // THEN the page is a condition like the others
    expect(next).toStrictEqual({ q: "a", page: "4" });
  });

  test("the second page is already written", () => {
    // GIVEN a search on its first page
    // WHEN the smallest page that needs writing is chosen
    const next = withPage({ q: "a" }, 2);

    // THEN it is in the conditions
    expect(next).toStrictEqual({ q: "a", page: "2" });
  });

  test.each([1, 0, -1])("page %i is not written", (page) => {
    // GIVEN the third page of a search
    // WHEN the first page, or one before it, is chosen
    const next = withPage({ q: "a", page: "3" }, page);

    // THEN the address is the one without a page
    expect(next).toStrictEqual({ q: "a" });
  });

  test.each([4, 1])("moving to page %i leaves the given object alone", (page) => {
    // GIVEN the third page of a search
    const conditions: Conditions = { q: "a", page: "3" };

    // WHEN a link to another page is made
    withPage(conditions, page);

    // THEN the original is as it was
    expect(conditions).toStrictEqual({ q: "a", page: "3" });
  });
});

describe("withoutFields", () => {
  test("the named conditions are taken out and the others stay", () => {
    // GIVEN two values the API refused
    // WHEN they are taken out
    const next = withoutFields({ q: "a", page: "0", speed: "x" }, ["page", "speed"]);

    // THEN what was right is kept
    expect(next).toStrictEqual({ q: "a" });
  });

  test("unknown names among the known ones are passed over", () => {
    // GIVEN one name from the address and one that is never there
    // WHEN they are taken out
    const next = withoutFields({ q: "a", speed: "x" }, ["page_size", "speed"]);

    // THEN the address could be fixed, so it is not null
    expect(next).toStrictEqual({ q: "a" });
  });

  test.each<[string, string[]]>([
    ["no names", []],
    ["only a name that is never in the address", ["page_size"]],
    ["a known name that this address does not have", ["speed"]],
  ])("%s to take out gives null", (_case, fields) => {
    // GIVEN an error that nothing in this address explains
    // WHEN the names are taken out
    const next = withoutFields({ q: "a" }, fields);

    // THEN there is no fixed address: sending the same one again would never end
    expect(next).toBeNull();
  });

  test("the given object is left alone", () => {
    // GIVEN conditions with a wrong value
    const conditions: Conditions = { q: "a", speed: "x" };

    // WHEN the wrong one is taken out
    withoutFields(conditions, ["speed"]);

    // THEN the original is as it was
    expect(conditions).toStrictEqual({ q: "a", speed: "x" });
  });
});

describe("listValues", () => {
  test.each<[string, string | undefined, string[]]>([
    ["a missing value", undefined, []],
    ["one code", "11680", ["11680"]],
    ["two codes", "11680,11650", ["11680", "11650"]],
    ["codes with empty pieces between and after", "11680,,11650,", ["11680", "11650"]],
  ])("%s is split into its codes", (_case, value, expected) => {
    // GIVEN the value of a condition that can hold several codes
    // WHEN it is split
    const values = listValues(value);

    // THEN only real codes are in the list
    expect(values).toStrictEqual(expected);
  });
});

describe("lastPage", () => {
  test.each([
    [0, 1],
    [1, 1],
    [20, 1],
    [21, 2],
    [41, 3],
  ])("%i stations in pages of 20 end on page %i", (count, expected) => {
    // GIVEN a number of stations
    // WHEN the last page is worked out
    const page = lastPage(count, 20);

    // THEN a started page counts, and there is always a first one
    expect(page).toBe(expected);
  });
});

describe("toApiQuery", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  test("the page size is twenty and is always sent", () => {
    // GIVEN no conditions
    // WHEN the query is made
    const query = toApiQuery({});

    // THEN the size is the one the screen counts its pages with, and there is no page key
    expect(query).toStrictEqual({ page_size: 20 });
    expect(PAGE_SIZE).toBe(20);
  });

  test("a query without a page has no page key", () => {
    // GIVEN a search on its first page
    // WHEN the query is made
    const query = toApiQuery({ q: "a" });

    // THEN the page is left to the API's default
    expect(query).not.toHaveProperty("page");
  });

  test.each<[string, Conditions, Record<string, string | number>]>([
    [
      "a page that is not a number",
      { q: "a", page: "abc" },
      { q: "a", page: "abc", page_size: 20 },
    ],
    ["a restricted of false", { restricted: "false" }, { restricted: "false", page_size: 20 }],
  ])("%s is passed on as the text it was", (_case, conditions, expected) => {
    // GIVEN a value whose API type is not text
    // WHEN the query is made
    const query = toApiQuery(conditions);

    // THEN it is not converted: checking values is the API's work
    expect(query).toStrictEqual(expected);
  });

  test("the given object is left alone", () => {
    // GIVEN conditions with a page
    const conditions: Conditions = { q: "a", page: "2" };

    // WHEN the query is made
    toApiQuery(conditions);

    // THEN the original is as it was
    expect(conditions).toStrictEqual({ q: "a", page: "2" });
  });

  test("the client sends every value in the query string", async () => {
    // GIVEN the app's own client over a fetch that keeps the addresses
    const called: string[] = [];
    vi.stubEnv("API_BASE_URL", "http://backend.test:8000");
    vi.stubGlobal("fetch", async (request: Request) => {
      called.push(request.url);
      return Response.json({ code: 200, message: "OK", data: {} });
    });
    // The client is built once per module load and keeps the fetch and the address of that moment
    vi.resetModules();
    const { api } = await import("@/api/client");
    const query = toApiQuery({
      q: "강남",
      sigungu_code: "11680,11650",
      restricted: "false",
      page: "abc",
    });

    // WHEN the station list is asked for
    await api().GET("/v1/stations", { params: { query } });

    // THEN one request went out, with each value as it was in the address of the screen
    expect(called).toHaveLength(1);
    const url = new URL(called.join());
    expect(url.pathname).toBe("/v1/stations");
    expect(Object.fromEntries(url.searchParams)).toStrictEqual({
      q: "강남",
      sigungu_code: "11680,11650",
      restricted: "false",
      page: "abc",
      page_size: "20",
    });
  });
});
