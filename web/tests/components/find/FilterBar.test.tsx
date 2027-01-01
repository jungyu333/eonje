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

const EVERYONE = "누구나 쓸 수 있는 곳만";
const RESTRICTED_ONLY = "이용이 제한된 곳만";
const CLEAR = "조건 지우기";

/** The icons as lucide names them in the class of their `svg`. */
const ARROW = "svg.lucide-chevron-down";
const CHECK = "svg.lucide-check";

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
  test("the filters are in order: area, facility, fast, slow, open to everyone", () => {
    // GIVEN no conditions
    // WHEN the filter bar is drawn
    const container = renderBar({});

    // THEN the two that open a list are buttons and the rest are links
    const pills = Array.from(container.querySelectorAll("a, button"));
    expect(pills.map((pill) => [pill.tagName, pill.textContent])).toEqual([
      ["BUTTON", "지역"],
      ["BUTTON", "시설"],
      ["A", "급속"],
      ["A", "완속"],
      ["A", EVERYONE],
    ]);
  });

  test("only the two that open a list have an arrow, after their name", () => {
    // GIVEN links that are on, so that they show whatever icon they have
    // WHEN the filter bar is drawn
    const container = renderBar({ speed: "fast", restricted: "false" });

    // THEN the arrows are in the two buttons, and a screen reader does not see them
    const arrows = Array.from(container.querySelectorAll(ARROW));
    expect(arrows.map((arrow) => arrow.closest("a, button"))).toEqual([
      button("지역"),
      button("시설"),
    ]);
    expect(arrows.map((arrow) => arrow.previousSibling?.textContent)).toEqual(["지역", "시설"]);
    for (const arrow of arrows) {
      expect(arrow).toHaveAttribute("aria-hidden", "true");
    }
  });

  test("the two speeds are a group of their own", () => {
    // GIVEN no conditions
    // WHEN the filter bar is drawn
    renderBar({});

    // THEN the group has a name, and nothing but the two links
    const group = screen.getByRole("group", { name: "충전 속도" });
    expect(Array.from(group.children)).toEqual([link("급속"), link("완속")]);
    expect(group.textContent).toBe("급속완속");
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
    [EVERYONE, "/?q=a&restricted=false"],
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
    expect(link(EVERYONE)).toHaveAttribute("data-on", "true");
    expect(link(EVERYONE)).toHaveAttribute("aria-current", "true");
    expect(link(EVERYONE)).toHaveAttribute("href", "/?q=a");
  });

  test("open to everyone is off for restricted=true and its link replaces it", () => {
    // GIVEN an address written by hand that asks for the opposite
    // WHEN the filter bar is drawn
    renderBar({ q: "a", restricted: "true" });

    // THEN the filter does not claim to be chosen, and the two are never asked for together
    expect(link(EVERYONE)).toHaveAttribute("data-on", "false");
    expect(link(EVERYONE)).not.toHaveAttribute("aria-current");
    expect(link(EVERYONE)).toHaveAttribute("href", "/?q=a&restricted=false");
  });

  test("restricted=true has a filter of its own that is on and can be taken away", () => {
    // GIVEN an address written by hand that asks for restricted stations
    // WHEN the filter bar is drawn
    renderBar({ q: "a", restricted: "true" });

    // THEN the condition is seen, and pressing it turns it off
    expect(link(RESTRICTED_ONLY)).toHaveAttribute("data-on", "true");
    expect(link(RESTRICTED_ONLY)).toHaveAttribute("aria-current", "true");
    expect(link(RESTRICTED_ONLY)).toHaveAttribute("href", "/?q=a");
  });

  test.each<[string, Conditions]>([
    ["no condition on it", {}],
    ["restricted=false", { restricted: "false" }],
  ])("with %s there is no filter for restricted stations", (_case, conditions) => {
    // GIVEN an address the screen itself can lead to
    // WHEN the filter bar is drawn
    renderBar(conditions);

    // THEN nobody is offered to look for stations they cannot use
    expect(screen.queryByText(RESTRICTED_ONLY)).not.toBeInTheDocument();
  });

  test.each([
    [EVERYONE, "false"],
    [RESTRICTED_ONLY, "true"],
  ])("%s has a check before its name when it is on", (name, restricted) => {
    // GIVEN the value that turns the filter on
    // WHEN the filter bar is drawn
    const container = renderBar({ speed: "fast", restricted });

    // THEN it is the only check, and a screen reader does not see it
    const checks = Array.from(container.querySelectorAll(CHECK));
    expect(checks.map((check) => check.closest("a, button"))).toEqual([link(name)]);
    expect(checks[0]?.nextSibling).toHaveTextContent(name);
    expect(checks[0]).toHaveAttribute("aria-hidden", "true");
  });

  test.each<[string, Conditions]>([
    ["no condition on it", {}],
    ["restricted=true", { restricted: "true" }],
  ])("with %s open to everyone has no check", (_case, conditions) => {
    // GIVEN conditions that leave the filter off
    // WHEN the filter bar is drawn
    renderBar(conditions);

    // THEN it does not look chosen
    expect(link(EVERYONE).querySelector(CHECK)).toBeNull();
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

  test.each<[string, Conditions, [string, string][]]>([
    [
      "a speed on",
      { q: "a", speed: "fast", page: "2" },
      [
        ["급속", "/?q=a"],
        ["완속", "/?q=a&speed=slow"],
        [EVERYONE, "/?q=a&speed=fast&restricted=false"],
        [CLEAR, "/?q=a"],
      ],
    ],
    [
      "restricted=true",
      { q: "a", restricted: "true", page: "2" },
      [
        ["급속", "/?q=a&speed=fast&restricted=true"],
        ["완속", "/?q=a&speed=slow&restricted=true"],
        [EVERYONE, "/?q=a&restricted=false"],
        [RESTRICTED_ONLY, "/?q=a"],
        [CLEAR, "/?q=a"],
      ],
    ],
  ])("with %s no filter link carries the page", (_case, conditions, expected) => {
    // GIVEN the second page of a filtered list
    // WHEN the filter bar is drawn
    renderBar(conditions);

    // THEN changing a filter goes back to the first page, whether it is turned on or off
    const links = screen.getAllByRole("link");
    expect(links.map((item) => [item.textContent, item.getAttribute("href")])).toEqual(expected);
  });
});

describe("clearing the filters", () => {
  test.each<[string, Conditions]>([
    ["no conditions", {}],
    ["only a search word", { q: "a" }],
    ["a search word and a page", { q: "a", page: "2" }],
  ])("with %s there is nothing to clear", (_case, conditions) => {
    // GIVEN an address without a filter
    // WHEN the filter bar is drawn
    renderBar(conditions);

    // THEN the link is not there
    expect(screen.queryByText(CLEAR)).not.toBeInTheDocument();
  });

  const FILTERS: [string, Conditions][] = [
    ["an area", { sigungu_code: "11680" }],
    ["a facility", { facility: "B0" }],
    ["a speed", { speed: "slow" }],
    ["open to everyone", { restricted: "false" }],
    ["restricted=true", { restricted: "true" }],
    ["all of them", { sigungu_code: "11680", facility: "B0", speed: "slow", restricted: "false" }],
  ];

  test.each(FILTERS)("with %s the link keeps only the search word", (_case, filters) => {
    // GIVEN the second page of a search with that filter on
    // WHEN the filter bar is drawn
    renderBar({ q: "강남", ...filters, page: "2" });

    // THEN what was searched for does not have to be typed again
    expect(link(CLEAR)).toHaveAttribute("href", "/?q=%EA%B0%95%EB%82%A8");
  });

  test.each(FILTERS)(
    "with %s and no search word it leads to the first screen",
    (_case, filters) => {
      // GIVEN that filter and nothing else
      // WHEN the filter bar is drawn
      renderBar(filters);

      // THEN no empty condition is left behind
      expect(link(CLEAR)).toHaveAttribute("href", "/");
    },
  );

  test("it is the last of the row", () => {
    // GIVEN conditions under which every other filter is there
    // WHEN the filter bar is drawn
    const container = renderBar({ sigungu_code: "11680", speed: "fast", restricted: "true" });

    // THEN a keyboard user passes every filter before it
    expect(Array.from(container.querySelectorAll("a, button")).at(-1)).toBe(link(CLEAR));
  });
});

describe("the focus when a link of the row goes away", () => {
  /** Draws the bar and returns how to draw it for other conditions. */
  function drawBar(conditions: Conditions): (next: Conditions) => void {
    const bar = (given: Conditions) => (
      <FilterBar conditions={given} districts={DISTRICTS} facilities={FACILITIES} />
    );
    const { rerender } = render(bar(conditions));
    return (next) => rerender(bar(next));
  }

  /** Presses a link the way a keyboard does: it has the focus when it is pressed. */
  function press(name: string): void {
    link(name).focus();
    fireEvent.click(link(name));
  }

  test.each<[string, Conditions]>([
    [CLEAR, { q: "a", speed: "fast" }],
    [RESTRICTED_ONLY, { q: "a", restricted: "true" }],
  ])("after %s is pressed it goes to open to everyone", (name, conditions) => {
    // GIVEN a keyboard user who pressed a link that is there only while its condition is on
    const redraw = drawBar(conditions);
    press(name);

    // WHEN the bar is drawn without that condition
    redraw({ q: "a" });

    // THEN the next key press goes on from the row, not from the top of the page
    expect(screen.queryByText(name)).not.toBeInTheDocument();
    expect(link(EVERYONE)).toHaveFocus();
  });

  test("it stays where the user has moved it while waiting", () => {
    // GIVEN a pressed link, and a user who went on to the area button before the answer came
    const redraw = drawBar({ q: "a", speed: "fast" });
    press(CLEAR);
    button("지역").focus();

    // WHEN the bar is drawn without the filters
    redraw({ q: "a" });

    // THEN the focus is not taken away from there
    expect(screen.queryByText(CLEAR)).not.toBeInTheDocument();
    expect(button("지역")).toHaveFocus();
  });

  test("it is not moved when nobody pressed the link that went away", () => {
    // GIVEN a link that has the focus but was not pressed
    const redraw = drawBar({ q: "a", speed: "fast" });
    link(CLEAR).focus();

    // WHEN the conditions change by themselves, as when the user goes back
    redraw({ q: "a" });

    // THEN the bar does not pull the focus to itself
    expect(screen.queryByText(CLEAR)).not.toBeInTheDocument();
    expect(document.body).toHaveFocus();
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
  /** The conditions under which every link of the row is there. */
  const EVERY_LINK: Conditions = { restricted: "true" };
  const LINKS = ["급속", "완속", EVERYONE, RESTRICTED_ONLY, CLEAR];

  test.each(LINKS)("%s says that the station list waits", (name) => {
    // GIVEN a pressed filter whose list has not arrived
    pendingLink.pending = true;

    // WHEN the filter bar is drawn
    renderBar(EVERY_LINK);

    // THEN the mark is inside the link and does not change its name
    const marks = link(name).querySelectorAll("[data-pending]");
    expect(marks).toHaveLength(1);
    expect(marks[0]).toHaveAttribute("data-pending", "list");
  });

  test("at rest no filter says so", () => {
    // GIVEN filters nobody has pressed
    // WHEN the filter bar is drawn
    const container = renderBar(EVERY_LINK);

    // THEN there is no mark
    expect(container.querySelectorAll("[data-pending]")).toHaveLength(0);
  });
});
