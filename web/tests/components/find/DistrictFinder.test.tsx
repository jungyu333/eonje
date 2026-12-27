// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { DistrictFinder } from "@/components/find/DistrictFinder";
import type { Option } from "@/components/find/OptionList";

const GANGNAM: Option = { code: "11680", label: "강남구", station_count: 1062 };
const SEOCHO: Option = { code: "11650", label: "서초구", station_count: 5 };
const NAMELESS: Option = { code: "99999", label: null, station_count: 11 };

function finderButton(): HTMLElement {
  return screen.getByRole("button", { name: "동네로 찾기" });
}

/** Draws the finder and opens its list. */
function renderOpen(districts: readonly Option[]): HTMLElement {
  render(<DistrictFinder districts={districts} />);
  fireEvent.click(finderButton());
  return screen.getByRole("list", { name: "지역" });
}

test("the button has a short name, and the rest describes it", () => {
  // GIVEN a finder that was not pressed yet
  // WHEN it is drawn
  render(<DistrictFinder districts={[GANGNAM, SEOCHO]} />);

  // THEN the hint is not a part of the name
  expect(finderButton()).toHaveAccessibleName("동네로 찾기");
  expect(finderButton()).toHaveAccessibleDescription("구를 고르면 그 동네의 충전소가 나와요");
  expect(finderButton()).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByRole("list")).not.toBeInTheDocument();
});

test("the list is in the part the button names, without a dark line at its top", () => {
  // GIVEN a finder
  // WHEN the list is opened
  const list = renderOpen([GANGNAM, SEOCHO]);

  // THEN the button leads to it, and the round box above has no line under it
  const panel = document.getElementById(finderButton().getAttribute("aria-controls")!);
  expect(panel).toContainElement(list);
  expect(list).not.toHaveClass("border-strong");
});

test("pressing the button opens the list of areas", () => {
  // GIVEN a closed finder
  render(<DistrictFinder districts={[GANGNAM, SEOCHO]} />);

  // WHEN the button is pressed
  fireEvent.click(finderButton());

  // THEN the list is there, and the button says so
  expect(screen.getByRole("list", { name: "지역" })).toBeInTheDocument();
  expect(finderButton()).toHaveAttribute("aria-expanded", "true");
});

test("pressing the button again closes the list", () => {
  // GIVEN an open finder
  renderOpen([GANGNAM, SEOCHO]);

  // WHEN the button is pressed again
  fireEvent.click(finderButton());

  // THEN the list is gone, and the button says so
  expect(screen.queryByRole("list")).not.toBeInTheDocument();
  expect(finderButton()).toHaveAttribute("aria-expanded", "false");
});

test("each row leads to the list of its area and nothing else", () => {
  // GIVEN two areas
  // WHEN the list is opened
  const list = renderOpen([GANGNAM, SEOCHO]);

  // THEN the area is the only condition in the address
  const links = within(list).getAllByRole("link");
  expect(links.map((link) => link.getAttribute("href"))).toEqual([
    "/?sigungu_code=11680",
    "/?sigungu_code=11650",
  ]);
});

test("an area without a name has no row", () => {
  // GIVEN a code the API has no name for
  // WHEN the list is opened
  const list = renderOpen([NAMELESS, SEOCHO]);

  // THEN only the named area can be chosen
  const rows = within(list).getAllByRole("listitem");
  expect(rows).toHaveLength(1);
  expect(rows[0]).toHaveTextContent("서초구");
});

test("no row is marked as chosen", () => {
  // GIVEN the first screen, where nothing is chosen yet
  // WHEN the list is opened
  const list = renderOpen([GANGNAM, SEOCHO]);

  // THEN no link has the attribute, not even with the value "false"
  for (const link of within(list).getAllByRole("link")) {
    expect(link).not.toHaveAttribute("aria-current");
  }
});
