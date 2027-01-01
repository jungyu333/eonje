// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";

import type { components } from "@/api/schema";
import { FindResults } from "@/components/find/FindResults";
import type { Option } from "@/components/find/OptionList";
import { PENDING_GROUP, PENDING_LIST } from "@/components/ui/pending";
import type { Conditions } from "@/find/conditions";

const pendingLink = vi.hoisted(() => ({ pending: false }));

vi.mock("next/link", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useLinkStatus: () => ({ pending: pendingLink.pending }),
}));

type StationList = components["schemas"]["StationList"];
type Row = components["schemas"]["StationRow"];

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);
const DISTRICTS: Option[] = [
  { code: "11680", label: "강남구", station_count: 1062 },
  { code: "11650", label: "서초구", station_count: 5 },
];
const FACILITIES: Option[] = [
  { code: "B0", label: "주차", station_count: 3 },
  { code: "BO", label: null, station_count: 11 },
];

/** A station whose strip has a level at every hour. */
function stationWith(id: string): Row {
  return {
    id,
    name: `충전소 ${id}`,
    address: "서울 강남구 1",
    lat: 37.5172,
    lng: 127.0473,
    sigungu_code: "11680",
    facility: { code: "B0", label: "주차" },
    restricted: null,
    charger_count: { total: 10, fast: 2, slow: 8 },
    abnormal_count: 0,
    out_of_service: false,
    summary: { kind: "free", text: "보통 5대 비어 있어요" },
    occupancy: { today: HOURS.map(() => 0.1), today_levels: HOURS.map(() => 1) },
  };
}

/** One page of a found list; each test states only the fields it is about. */
function listWith(fields: Partial<StationList> = {}): StationList {
  return {
    count: 1,
    page: 1,
    page_size: 20,
    now: { dow: 6, hour: 14 },
    period: {
      start: "2026-11-30",
      end: "2026-12-25",
      weeks: 4,
      min_observable_weeks: 2,
      computed_at: "2026-12-26T04:07:00+09:00",
    },
    results: [stationWith("ME000001")],
    ...fields,
  };
}

const NOTHING_FOUND = listWith({ count: 0, results: [] });
const PAST_THE_END = listWith({ count: 1105, page: 9999, results: [] });

function results(conditions: Conditions, list: StationList) {
  return (
    <FindResults
      conditions={conditions}
      list={list}
      districts={DISTRICTS}
      facilities={FACILITIES}
    />
  );
}

function renderResults(conditions: Conditions, list: StationList): HTMLElement {
  return render(results(conditions, list)).container;
}

/** Where the station rows lead, in the order they are drawn. */
function stationLinks(container: HTMLElement): (string | null)[] {
  return Array.from(container.querySelectorAll('a[href^="/stations/"]')).map((link) =>
    link.getAttribute("href"),
  );
}

/** The sentence that begins the legend above the rows. */
const LEGEND = /보통 이래요/;

/** No part of the legend is on the screen. */
function expectNoLegend(): void {
  for (const text of [LEGEND, "여유", "붐빔", "지금"]) {
    expect(screen.queryByText(text)).not.toBeInTheDocument();
  }
}

beforeEach(() => {
  pendingLink.pending = false;
});

describe("the top of the screen", () => {
  test("the search box holds the search word and keeps the filters", () => {
    // GIVEN a search word and a filter
    // WHEN the results are drawn
    renderResults({ q: "강남", speed: "fast" }, listWith());

    // THEN the word can be corrected, and searching again does not lose the filter
    const input = screen.getByLabelText("충전소 이름이나 주소");
    expect(input).toHaveAttribute("id", "find-search");
    expect(input).toHaveValue("강남");
    const hidden = screen.getByRole("search").querySelectorAll('input[type="hidden"]');
    expect(hidden).toHaveLength(1);
    expect(hidden[0]).toHaveAttribute("name", "speed");
    expect(hidden[0]).toHaveValue("fast");
  });

  test.each<[string, StationList]>([
    ["stations", listWith()],
    ["nothing found", NOTHING_FOUND],
    ["a page past the end", PAST_THE_END],
  ])("with %s the heading, the search box and the filters are there", (_case, list) => {
    // GIVEN any of the three things the list can hold
    // WHEN the results are drawn
    renderResults({ q: "강남" }, list);

    // THEN the visitor can always change what is asked for, under one main heading
    expect(screen.getAllByRole("heading", { level: 1 }).map((item) => item.textContent)).toEqual([
      "찾기",
    ]);
    expect(screen.getByRole("search")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "급속" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "지역" })).toBeInTheDocument();
  });
});

describe("stations", () => {
  test("there is one row for each result, in the order of the answer", () => {
    // GIVEN results in an order that is neither by ID nor by name
    const list = listWith({
      count: 3,
      results: [stationWith("ME000003"), stationWith("ME000001"), stationWith("ME000002")],
    });

    // WHEN the results are drawn
    const container = renderResults({ q: "강남" }, list);

    // THEN the order is the backend's
    expect(stationLinks(container)).toEqual([
      "/stations/ME000003",
      "/stations/ME000001",
      "/stations/ME000002",
    ]);
  });

  test.each<[string, Conditions, Partial<StationList>, string]>([
    ["no search word", { speed: "fast" }, {}, "1,044곳"],
    ["a search word", { q: "강남" }, {}, '"강남" 1,044곳'],
    ["no period", { speed: "fast" }, { period: null }, "1,044곳"],
    ["a search word and no period", { q: "강남" }, { period: null }, '"강남" 1,044곳'],
  ])("with %s the line above the rows says how many", (_case, conditions, fields, line) => {
    // GIVEN 1044 stations found
    // WHEN the results are drawn
    renderResults(conditions, listWith({ count: 1044, ...fields }));

    // THEN the line is the number and nothing more, whether there are strips or not
    expect(screen.getByText(line)).toBeInTheDocument();
  });

  test.each([
    [3, "수요일은 보통 이래요"],
    [7, "일요일은 보통 이래요"],
  ])("with a period the legend names the day %i of the answer", (dow, sentence) => {
    // GIVEN an answer made on that day of the week
    // WHEN the results are drawn
    renderResults({ q: "강남" }, listWith({ now: { dow, hour: 14 } }));

    // THEN the legend is there once, whatever the calendar of this machine says
    expect(screen.getByText(LEGEND)).toHaveTextContent(sentence);
  });

  test("without a period there is no legend", () => {
    // GIVEN stations before anything was aggregated
    // WHEN the results are drawn
    renderResults({ q: "강남" }, listWith({ period: null }));

    // THEN nothing explains strips that are not there
    expectNoLegend();
  });

  test("the count comes first, then the legend, then the rows", () => {
    // GIVEN a list of stations
    // WHEN the results are drawn
    renderResults({ q: "강남" }, listWith({ count: 1044 }));

    // THEN the legend is read before the strips it explains
    const count = screen.getByText('"강남" 1,044곳');
    const legend = screen.getByText(LEGEND);
    const row = screen.getByRole("link", { name: /충전소 ME000001/ });
    expect(count.compareDocumentPosition(legend) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(legend.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test("the current hour of the answer is outlined in the strip", () => {
    // GIVEN an answer made at nine o'clock
    // WHEN the results are drawn
    const container = renderResults({ q: "강남" }, listWith({ now: { dow: 6, hour: 9 } }));

    // THEN the outlined cell of the strip is that hour, whatever the clock of this machine says
    // (the sample in the legend is outlined too, but it is no hour)
    const outlined = Array.from(
      container.querySelectorAll<HTMLElement>("i[data-hour].outline-now"),
    );
    expect(outlined.map((cell) => cell.dataset.hour)).toEqual(["9"]);
  });

  test("with a period every row has a day strip", () => {
    // GIVEN two stations and a period behind their levels
    const list = listWith({
      count: 2,
      results: [stationWith("ME000001"), stationWith("ME000002")],
    });

    // WHEN the results are drawn
    const container = renderResults({ q: "강남" }, list);

    // THEN each one has its 24 cells
    expect(container.querySelectorAll("[data-hour]")).toHaveLength(2 * 24);
  });

  test("without a period the rows have no day strip", () => {
    // GIVEN two stations before anything was aggregated
    const list = listWith({
      count: 2,
      period: null,
      results: [stationWith("ME000001"), stationWith("ME000002")],
    });

    // WHEN the results are drawn
    const container = renderResults({ q: "강남" }, list);

    // THEN only the strips are missing: the list can still be used
    expect(container.querySelectorAll("[data-hour]")).toHaveLength(0);
    expect(stationLinks(container)).toEqual(["/stations/ME000001", "/stations/ME000002"]);
    expect(screen.getByRole("navigation", { name: "페이지" })).toBeInTheDocument();
  });

  test("the pager is made from the page, the count and the page size of the answer", () => {
    // GIVEN the second page of 137 stations
    // WHEN the results are drawn
    renderResults({ q: "강남", page: "2" }, listWith({ page: 2, count: 137, page_size: 20 }));

    // THEN it knows where it is
    const pager = screen.getByRole("navigation", { name: "페이지" });
    expect(within(pager).getByText("2 / 7")).toBeInTheDocument();
  });
});

describe("nothing found", () => {
  test.each<[string, Conditions, string]>([
    ["a search word", { q: "zzz" }, '"zzz"에 맞는 충전소가 없어요'],
    ["a word ending in a consonant", { q: "강남" }, '"강남"에 맞는 충전소가 없어요'],
    ["filters only", { speed: "fast" }, "조건에 맞는 충전소가 없어요"],
  ])("with %s the message says what was not found", (_case, conditions, title) => {
    // GIVEN an empty list
    // WHEN the results are drawn
    renderResults(conditions, NOTHING_FOUND);

    // THEN the title is below the heading of the screen, with a hint
    expect(screen.getByRole("heading", { level: 2, name: title })).toBeInTheDocument();
    expect(screen.getByText("이름의 일부나 도로 이름으로 다시 찾아 보세요.")).toBeInTheDocument();
  });

  test("there are no rows, no pager and no count", () => {
    // GIVEN an empty list
    // WHEN the results are drawn
    const container = renderResults({ q: "zzz" }, NOTHING_FOUND);

    // THEN nothing is left of the list
    expect(stationLinks(container)).toEqual([]);
    expect(screen.queryByRole("navigation", { name: "페이지" })).not.toBeInTheDocument();
    expect(screen.queryByText(/\d곳/)).not.toBeInTheDocument();
  });

  test.each<[string, Conditions, string]>([
    ["a word and a filter", { q: "zzz", speed: "fast" }, "/?q=zzz"],
    ["a word only", { q: "zzz" }, "/"],
    ["a filter only", { speed: "fast" }, "/"],
    ["a word and a page", { q: "zzz", page: "3" }, "/"],
    ["a filter and a page", { speed: "fast", page: "3" }, "/"],
    [
      "a word, every filter and a page",
      {
        q: "zzz",
        sigungu_code: "11680",
        facility: "B0",
        speed: "fast",
        restricted: "false",
        page: "3",
      },
      "/?q=zzz",
    ],
  ])("with %s clearing the conditions leads to the next wider search", (_case, given, href) => {
    // GIVEN an empty list for those conditions
    // WHEN the results are drawn
    renderResults(given, NOTHING_FOUND);

    // THEN the word is kept only when there is something else to take away
    const message = screen.getByRole("heading", { level: 2 }).parentElement!;
    expect(within(message).getByRole("link", { name: "조건 지우기" })).toHaveAttribute(
      "href",
      href,
    );
    // The filter bar may have a link of the same name: it leads to the same place
    for (const link of screen.getAllByRole("link", { name: "조건 지우기" })) {
      expect(link).toHaveAttribute("href", href);
    }
  });
});

describe("a page past the end", () => {
  test("the message says how many stations there are", () => {
    // GIVEN stations that were found, but none on this page
    // WHEN the results are drawn
    renderResults({ q: "강남", page: "9999" }, PAST_THE_END);

    // THEN it is not mistaken for nothing found
    expect(
      screen.getByRole("heading", { level: 2, name: "마지막 페이지를 지났어요" }),
    ).toBeInTheDocument();
    expect(screen.getByText("찾은 충전소는 1,105곳이에요.")).toBeInTheDocument();
  });

  test("the way out is the first page of the same search", () => {
    // GIVEN a page past the end of a search
    // WHEN the results are drawn
    renderResults({ q: "강남", page: "9999" }, PAST_THE_END);

    // THEN only the page is taken away, and there is no pager to go further
    expect(screen.getByRole("link", { name: "첫 페이지로" })).toHaveAttribute(
      "href",
      "/?q=%EA%B0%95%EB%82%A8",
    );
    expect(screen.queryByRole("navigation", { name: "페이지" })).not.toBeInTheDocument();
  });
});

describe("explaining the strips", () => {
  test.each<[string, StationList]>([
    ["nothing found", NOTHING_FOUND],
    ["a page past the end", PAST_THE_END],
  ])("with %s there is no legend", (_case, list) => {
    // GIVEN an answer without rows, although there is a period
    expect(list.period).not.toBeNull();

    // WHEN the results are drawn
    renderResults({ q: "강남" }, list);

    // THEN nothing explains strips that are not there
    expectNoLegend();
  });

  test.each<[string, StationList]>([
    ["stations", listWith()],
    ["stations and no period", listWith({ period: null })],
    ["nothing found", NOTHING_FOUND],
    ["a page past the end", PAST_THE_END],
  ])("with %s the strips are not called today's", (_case, list) => {
    // GIVEN any answer
    // WHEN the results are drawn
    const container = renderResults({ q: "강남" }, list);

    // THEN nobody takes the usual day for what happens today
    expect(container).not.toHaveTextContent("띠는 오늘 하루예요");
  });
});

describe("waiting for the next list", () => {
  /** The only element with all of the classes; throws when there is none or more than one. */
  function theOneWith(container: HTMLElement, classes: string): Element {
    const names = classes.split(" ");
    const found = Array.from(container.querySelectorAll("*")).filter((element) =>
      names.every((name) => element.classList.contains(name)),
    );
    if (found.length !== 1) throw new Error(`${found.length} elements have "${classes}"`);
    return found[0]!;
  }

  test("the rows and the pager are dimmed, the search box and the filters are not", () => {
    // GIVEN a list of stations
    // WHEN the results are drawn
    const container = renderResults({ q: "강남" }, listWith());

    // THEN only what is about to be replaced is in the part that is dimmed
    const dimmed = theOneWith(container, PENDING_LIST);
    expect(dimmed).toContainElement(screen.getByRole("link", { name: /충전소 ME000001/ }));
    expect(dimmed).toContainElement(screen.getByRole("navigation", { name: "페이지" }));
    expect(dimmed).not.toContainElement(screen.getByRole("search"));
    expect(dimmed).not.toContainElement(screen.getByRole("link", { name: "급속" }));
    expect(dimmed).not.toContainElement(screen.getByRole("button", { name: "지역" }));
  });

  test.each<[string, StationList, string]>([
    ["nothing found", NOTHING_FOUND, '"강남"에 맞는 충전소가 없어요'],
    ["a page past the end", PAST_THE_END, "마지막 페이지를 지났어요"],
  ])("with %s the message is dimmed", (_case, list, title) => {
    // GIVEN an answer without rows
    // WHEN the results are drawn
    const container = renderResults({ q: "강남" }, list);

    // THEN the message is in the part that is dimmed, as the rows would be
    expect(theOneWith(container, PENDING_LIST)).toContainElement(
      screen.getByRole("heading", { level: 2, name: title }),
    );
  });

  test("everything that can start the wait is in the group the dimmed part looks at", () => {
    // GIVEN a list of stations
    // WHEN the results are drawn
    const container = renderResults({ q: "강남" }, listWith());

    // THEN the marks of the search button, the filters and the pager are all seen from the list
    const group = theOneWith(container, PENDING_GROUP);
    expect(group).toContainElement(theOneWith(container, PENDING_LIST) as HTMLElement);
    expect(group).toContainElement(screen.getByRole("button", { name: "찾기" }));
    expect(group).toContainElement(screen.getByRole("link", { name: "급속" }));
    expect(group).toContainElement(screen.getByRole("navigation", { name: "페이지" }));
  });

  test("the pressed filter keeps the focus when its list arrives", () => {
    // GIVEN a keyboard user on the fast filter
    const { rerender } = render(results({ q: "강남" }, listWith()));
    const fast = screen.getByRole("link", { name: "급속" });
    fast.focus();
    expect(fast).toHaveFocus();

    // WHEN the list with that filter is drawn
    rerender(results({ q: "강남", speed: "fast" }, listWith()));

    // THEN the next key press goes on from the same place, not from the top of the page
    expect(fast).toHaveFocus();
    expect(screen.getByRole("link", { name: "급속" })).toBe(fast);
    expect(fast).toHaveAttribute("aria-current", "true");
  });

  test.each<[string, StationList, string]>([
    ["nothing found", NOTHING_FOUND, "조건 지우기"],
    ["a page past the end", PAST_THE_END, "첫 페이지로"],
  ])("with %s the way out says that the station list waits", (_case, list, name) => {
    // GIVEN a pressed way out whose list has not arrived
    pendingLink.pending = true;

    // WHEN the results are drawn
    renderResults({ q: "강남", page: "2" }, list);

    // THEN the mark is inside that link
    const marks = screen.getByRole("link", { name }).querySelectorAll("[data-pending]");
    expect(marks).toHaveLength(1);
    expect(marks[0]).toHaveAttribute("data-pending", "list");
  });

  test.each<[string, StationList]>([
    ["stations", listWith()],
    ["nothing found", NOTHING_FOUND],
    ["a page past the end", PAST_THE_END],
  ])("with %s nothing is marked at rest", (_case, list) => {
    // GIVEN a screen on which nothing was pressed
    // WHEN the results are drawn
    const container = renderResults({ q: "강남", page: "2" }, list);

    // THEN there is no mark anywhere
    expect(container.querySelectorAll("[data-pending]")).toHaveLength(0);
  });

  test("the open list of areas is closed when the address changes, not before", () => {
    // GIVEN the open list of areas
    const { rerender } = render(results({ q: "강남" }, listWith()));
    fireEvent.click(screen.getByRole("button", { name: "지역" }));

    // WHEN the same address is drawn again
    rerender(results({ q: "강남" }, listWith()));

    // THEN the list stays open
    expect(screen.getByRole("list", { name: "지역" })).toBeInTheDocument();

    // WHEN the answer for the chosen area is drawn
    rerender(results({ q: "강남", sigungu_code: "11680" }, listWith()));

    // THEN it does not cover the new list
    expect(screen.queryByRole("list", { name: "지역" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "강남구" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });
});
