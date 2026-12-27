// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { FilterBar } from "@/components/find/FilterBar";
import type { Option } from "@/components/find/OptionList";
import type { Conditions } from "@/find/conditions";

const pendingLink = vi.hoisted(() => ({ pending: false }));

vi.mock("next/link", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useLinkStatus: () => ({ pending: pendingLink.pending }),
}));

const DISTRICTS: Option[] = [
  { code: "11680", label: "강남구", station_count: 1062 },
  { code: "11650", label: "서초구", station_count: 5 },
];
const SONGPA: Option = { code: "11710", label: "송파구", station_count: 700 };
const FACILITIES: Option[] = [
  { code: "B0", label: "주차", station_count: 3 },
  { code: "BO", label: null, station_count: 11 },
];
const PUBLIC: Option = { code: "A0", label: "공공", station_count: 20 };

function renderBar(
  conditions: Conditions,
  districts: readonly Option[] = DISTRICTS,
  facilities: readonly Option[] = FACILITIES,
): HTMLElement {
  const { container } = render(
    <FilterBar conditions={conditions} districts={districts} facilities={facilities} />,
  );
  return container;
}

function link(name: string | RegExp): HTMLElement {
  return screen.getByRole("link", { name });
}

function button(name: string): HTMLElement {
  return screen.getByRole("button", { name });
}

/** jsdom cannot open another page; stop the click after the component has seen it. */
function stopNavigation(event: Event): void {
  event.preventDefault();
}

beforeEach(() => {
  pendingLink.pending = false;
  window.addEventListener("click", stopNavigation);
});

afterEach(() => {
  window.removeEventListener("click", stopNavigation);
});

describe("pills", () => {
  test("the filters are in order: area, fast, slow, open to everyone, facility", () => {
    // GIVEN no conditions
    // WHEN the filter bar is drawn
    const container = renderBar({});

    // THEN the two that open a list are buttons and the rest are links
    const pills = Array.from(container.querySelectorAll("a, button"));
    expect(pills.map((pill) => [pill.tagName, pill.textContent])).toEqual([
      ["BUTTON", "지역"],
      ["A", "급속"],
      ["A", "완속"],
      ["A", "누구나 쓸 수 있는 곳만"],
      ["BUTTON", "시설"],
    ]);
  });

  test("without conditions no filter is on", () => {
    // GIVEN no conditions
    // WHEN the filter bar is drawn
    const container = renderBar({});

    // THEN nothing is painted as chosen
    expect(container.querySelectorAll('[data-on="true"]')).toHaveLength(0);
  });

  test.each([
    ["급속", "/?q=a&speed=fast"],
    ["완속", "/?q=a&speed=slow"],
    ["누구나 쓸 수 있는 곳만", "/?q=a&restricted=false"],
  ])("%s adds its condition to the search word", (name, href) => {
    // GIVEN a search word and no filters
    // WHEN the filter bar is drawn
    renderBar({ q: "a" });

    // THEN the link keeps the word and adds the filter
    expect(link(name)).toHaveAttribute("href", href);
  });

  test("the chosen speed is on and its link takes the speed away", () => {
    // GIVEN fast chargers only
    // WHEN the filter bar is drawn
    renderBar({ q: "a", speed: "fast" });

    // THEN pressing it again turns it off
    expect(link("급속")).toHaveAttribute("data-on", "true");
    expect(link("급속")).toHaveAttribute("aria-current", "true");
    expect(link("급속")).toHaveAttribute("href", "/?q=a");
  });

  test("the other speed is off and its link replaces the chosen one", () => {
    // GIVEN fast chargers only
    // WHEN the filter bar is drawn
    renderBar({ q: "a", speed: "fast" });

    // THEN the two speeds are never asked for together
    expect(link("완속")).toHaveAttribute("data-on", "false");
    expect(link("완속")).not.toHaveAttribute("aria-current");
    expect(link("완속")).toHaveAttribute("href", "/?q=a&speed=slow");
  });

  test("open to everyone is on for restricted=false and its link takes it away", () => {
    // GIVEN only stations open to everyone
    // WHEN the filter bar is drawn
    renderBar({ q: "a", restricted: "false" });

    // THEN pressing it again turns it off
    expect(link("누구나 쓸 수 있는 곳만")).toHaveAttribute("data-on", "true");
    expect(link("누구나 쓸 수 있는 곳만")).toHaveAttribute("aria-current", "true");
    expect(link("누구나 쓸 수 있는 곳만")).toHaveAttribute("href", "/?q=a");
  });

  test("open to everyone is off for restricted=true", () => {
    // GIVEN an address written by hand that asks for the opposite
    // WHEN the filter bar is drawn
    renderBar({ restricted: "true" });

    // THEN the filter does not claim to be chosen
    expect(link("누구나 쓸 수 있는 곳만")).toHaveAttribute("data-on", "false");
    expect(link("누구나 쓸 수 있는 곳만")).not.toHaveAttribute("aria-current");
  });

  test("a chosen filter is painted in the inverse color, not in the main color", () => {
    // GIVEN one chosen link and one chosen button
    // WHEN the filter bar is drawn
    const container = renderBar({ speed: "fast", sigungu_code: "11680" });

    // THEN both leave the main color to the search button
    const chosen = Array.from(container.querySelectorAll('[data-on="true"]'));
    expect(chosen.map((pill) => pill.textContent)).toEqual(["강남구", "급속"]);
    for (const pill of chosen) {
      expect(pill).toHaveClass("data-[on=true]:bg-inverse");
      expect(pill).not.toHaveClass("data-[on=true]:bg-action");
    }
  });

  test("no filter link carries the page", () => {
    // GIVEN the second page of a list with a filter on
    // WHEN the filter bar is drawn
    renderBar({ q: "a", speed: "fast", page: "2" });

    // THEN changing a filter goes back to the first page, whether it is turned on or off
    expect(screen.getAllByRole("link").map((item) => item.getAttribute("href"))).toEqual([
      "/?q=a",
      "/?q=a&speed=slow",
      "/?q=a&speed=fast&restricted=false",
    ]);
  });
});

describe("names of the area and facility buttons", () => {
  test.each<[string, Conditions, string]>([
    ["one area", { sigungu_code: "11680" }, "강남구"],
    ["two areas", { sigungu_code: "11680,11650" }, "지역 2곳"],
    ["an area that is not in the list", { sigungu_code: "99999" }, "지역 1곳"],
    ["one facility", { facility: "B0" }, "주차"],
  ])("with %s chosen the button is on and says so", (_case, conditions, name) => {
    // GIVEN what the address asks for
    // WHEN the filter bar is drawn
    renderBar(conditions);

    // THEN the button has the name when there is one to tell, or else the number
    expect(button(name)).toHaveAttribute("data-on", "true");
  });
});

describe("opening the lists", () => {
  test("at first both lists are closed", () => {
    // GIVEN a filter bar nobody has touched
    // WHEN it is drawn
    renderBar({});

    // THEN there is no list, and both buttons say so
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
    expect(button("지역")).toHaveAttribute("aria-expanded", "false");
    expect(button("시설")).toHaveAttribute("aria-expanded", "false");
  });

  test("pressing the area button opens the list of areas", () => {
    // GIVEN closed lists
    renderBar({});

    // WHEN the area button is pressed
    fireEvent.click(button("지역"));

    // THEN its list is there, and only that button is expanded
    expect(screen.getByRole("list", { name: "지역" })).toBeInTheDocument();
    expect(button("지역")).toHaveAttribute("aria-expanded", "true");
    expect(button("시설")).toHaveAttribute("aria-expanded", "false");
  });

  test("pressing the area button again closes the list", () => {
    // GIVEN the open list of areas
    renderBar({});
    fireEvent.click(button("지역"));

    // WHEN the same button is pressed
    fireEvent.click(button("지역"));

    // THEN the list is gone
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
    expect(button("지역")).toHaveAttribute("aria-expanded", "false");
  });

  test("pressing the facility button replaces the list of areas with that of facilities", () => {
    // GIVEN the open list of areas
    renderBar({});
    fireEvent.click(button("지역"));

    // WHEN the facility button is pressed
    fireEvent.click(button("시설"));

    // THEN one list is open, and it is the other one
    expect(screen.getAllByRole("list")).toEqual([screen.getByRole("list", { name: "시설" })]);
    expect(button("지역")).toHaveAttribute("aria-expanded", "false");
    expect(button("시설")).toHaveAttribute("aria-expanded", "true");
  });

  test("a facility without a name is not in the list", () => {
    // GIVEN two facilities, one of them without a name
    renderBar({});

    // WHEN the list of facilities is opened
    fireEvent.click(button("시설"));

    // THEN only the named one can be chosen
    const rows = within(screen.getByRole("list", { name: "시설" })).getAllByRole("listitem");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent("주차");
  });

  test("a row that is not chosen adds its area and goes back to the first page", () => {
    // GIVEN the second page of a filtered list
    renderBar({ q: "a", speed: "fast", page: "2" });

    // WHEN the list of areas is opened
    fireEvent.click(button("지역"));

    // THEN the row keeps the other conditions and drops the page
    expect(link(/서초구/)).toHaveAttribute("href", "/?q=a&sigungu_code=11650&speed=fast");
  });

  test("the chosen row takes its area away", () => {
    // GIVEN the second page of one area
    renderBar({ q: "a", sigungu_code: "11680", speed: "fast", page: "2" });

    // WHEN the list of areas is opened
    fireEvent.click(button("강남구"));

    // THEN pressing the chosen row again would undo it
    expect(link(/강남구/)).toHaveAttribute("href", "/?q=a&speed=fast");
  });

  test("pressing a row leaves the list open", () => {
    // GIVEN the open list of areas
    renderBar({});
    fireEvent.click(button("지역"));

    // WHEN a row is pressed
    fireEvent.click(link(/서초구/));

    // THEN the pressed link is still there to say that it waits; the next address closes the list
    expect(screen.getByRole("list", { name: "지역" })).toBeInTheDocument();
    expect(link(/서초구/)).toBeInTheDocument();
    expect(button("지역")).toHaveAttribute("aria-expanded", "true");
  });
});

describe("an open list when the bar is drawn again", () => {
  /** Draws the bar, opens the list of areas and returns how to draw the bar for other conditions. */
  function openAreas(conditions: Conditions): (next: Conditions) => void {
    const bar = (given: Conditions) => (
      <FilterBar conditions={given} districts={DISTRICTS} facilities={FACILITIES} />
    );
    const { rerender } = render(bar(conditions));
    fireEvent.click(button("지역"));
    return (next) => rerender(bar(next));
  }

  test("with the same conditions it stays open", () => {
    // GIVEN the open list of areas
    const redraw = openAreas({ q: "a" });

    // WHEN the bar is drawn again for the same address
    redraw({ q: "a" });

    // THEN nobody closed it
    expect(screen.getByRole("list", { name: "지역" })).toBeInTheDocument();
    expect(button("지역")).toHaveAttribute("aria-expanded", "true");
  });

  test("with other conditions it is closed", () => {
    // GIVEN the open list of areas
    const redraw = openAreas({ q: "a" });

    // WHEN the bar is drawn for another address
    redraw({ q: "a", speed: "fast" });

    // THEN the list does not cover the new stations
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
    expect(button("지역")).toHaveAttribute("aria-expanded", "false");
  });

  test("it does not open by itself when the first address comes back", () => {
    // GIVEN a list that was closed by turning a filter on
    const redraw = openAreas({ q: "a" });
    redraw({ q: "a", speed: "fast" });
    expect(screen.queryByRole("list")).not.toBeInTheDocument();

    // WHEN the filter is turned off again
    redraw({ q: "a" });

    // THEN the address it was opened at does not bring it back
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
    expect(button("지역")).toHaveAttribute("aria-expanded", "false");
  });

  test("after the address changed one press opens it again", () => {
    // GIVEN a list that was closed by another address
    const redraw = openAreas({ q: "a" });
    redraw({ q: "a", speed: "fast" });

    // WHEN the area button is pressed once
    fireEvent.click(button("지역"));

    // THEN the list is there, with rows that keep the new conditions
    expect(screen.getByRole("list", { name: "지역" })).toBeInTheDocument();
    expect(button("지역")).toHaveAttribute("aria-expanded", "true");
    expect(link(/서초구/)).toHaveAttribute("href", "/?q=a&sigungu_code=11650&speed=fast");
  });
});

describe("addresses that hold several values", () => {
  test("every chosen area is marked and pressing one takes away only that one", () => {
    // GIVEN an address with two areas, and a third one to choose from
    renderBar({ sigungu_code: "11680,11650" }, [...DISTRICTS, SONGPA]);

    // WHEN the list of areas is opened
    fireEvent.click(button("지역 2곳"));

    // THEN each chosen row leaves the other area in the address
    const list = within(screen.getByRole("list", { name: "지역" }));
    const chosen = list.getAllByRole("link", { current: true });
    expect(chosen.map((row) => row.getAttribute("href"))).toEqual([
      "/?sigungu_code=11650",
      "/?sigungu_code=11680",
    ]);
    expect(chosen[0]).toHaveTextContent("강남구");
    expect(chosen[1]).toHaveTextContent("서초구");
  });

  test("a row that is not chosen takes the place of all of them", () => {
    // GIVEN an address with two areas, and a third one to choose from
    renderBar({ sigungu_code: "11680,11650" }, [...DISTRICTS, SONGPA]);

    // WHEN the list of areas is opened
    fireEvent.click(button("지역 2곳"));

    // THEN the third row is not marked and asks for itself alone: the screen chooses one at a time
    expect(link(/송파구/)).not.toHaveAttribute("aria-current");
    expect(link(/송파구/)).toHaveAttribute("href", "/?sigungu_code=11710");
  });

  test("taking away the only area leaves no empty condition behind", () => {
    // GIVEN an address with one area and nothing else
    renderBar({ sigungu_code: "11680" });

    // WHEN the list of areas is opened
    fireEvent.click(button("강남구"));

    // THEN the chosen row leads to the first screen
    expect(link(/강남구/)).toHaveAttribute("href", "/");
  });

  test("a chosen facility is taken away by itself too", () => {
    // GIVEN an address with two facilities
    renderBar({ facility: "A0,B0" }, DISTRICTS, [PUBLIC, ...FACILITIES]);

    // WHEN the list of facilities is opened
    fireEvent.click(button("시설 2곳"));

    // THEN each row leaves the other facility
    expect(link(/공공/)).toHaveAttribute("href", "/?facility=B0");
    expect(link(/주차/)).toHaveAttribute("href", "/?facility=A0");
  });

  test("the other conditions stay and the page is dropped", () => {
    // GIVEN the third page of a filtered list with two areas
    renderBar({ sigungu_code: "11680,11650", speed: "fast", page: "3" });

    // WHEN the list of areas is opened
    fireEvent.click(button("지역 2곳"));

    // THEN only the area and the page are gone
    expect(link(/강남구/)).toHaveAttribute("href", "/?sigungu_code=11650&speed=fast");
  });
});

describe("waiting for the next list", () => {
  const TOGGLES = ["급속", "완속", "누구나 쓸 수 있는 곳만"];

  test.each(TOGGLES)("%s says that the station list waits", (name) => {
    // GIVEN a pressed filter whose list has not arrived
    pendingLink.pending = true;

    // WHEN the filter bar is drawn
    renderBar({});

    // THEN the mark is inside the link and does not change its name
    const marks = link(name).querySelectorAll("[data-pending]");
    expect(marks).toHaveLength(1);
    expect(marks[0]).toHaveAttribute("data-pending", "list");
  });

  test("at rest no filter says so", () => {
    // GIVEN filters nobody has pressed
    // WHEN the filter bar is drawn
    const container = renderBar({});

    // THEN there is no mark
    expect(container.querySelectorAll("[data-pending]")).toHaveLength(0);
  });
});
