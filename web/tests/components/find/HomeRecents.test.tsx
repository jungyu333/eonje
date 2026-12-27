// @vitest-environment jsdom
import { act, render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";

import { HomeRecents } from "@/components/find/HomeRecents";
import { clearRecents, recordVisit } from "@/recents/store";

/** Opens stations 1 to `count`, so that the last one is the newest. */
function visit(count: number) {
  for (let index = 1; index <= count; index += 1) {
    recordVisit({ id: `S${index}`, name: `충전소 ${index}`, address: null });
  }
}

function names(): (string | null)[] {
  return screen.queryAllByRole("link").map((link) => link.textContent);
}

afterEach(() => {
  window.localStorage.clear();
});

test("a first visitor sees nothing of it", () => {
  // GIVEN no record
  // WHEN the first screen is drawn
  const { container } = render(<HomeRecents />);

  // THEN there is no label for an empty list
  expect(container).toBeEmptyDOMElement();
});

test("the five newest stations are listed", () => {
  // GIVEN seven opened stations
  visit(7);

  // WHEN the first screen is drawn
  render(<HomeRecents />);

  // THEN the older two are left to the other screen
  expect(screen.getByRole("heading", { level: 2, name: "최근 본 충전소" })).toBeInTheDocument();
  expect(names()).toEqual(["충전소 7", "충전소 6", "충전소 5", "충전소 4", "충전소 3"]);
});

test("the list follows what happens after it was drawn", () => {
  // GIVEN the screen of a first visitor
  render(<HomeRecents />);

  // WHEN a station is opened, and the list is cleared later
  act(() => visit(1));
  const afterVisit = names();
  act(() => clearRecents());

  // THEN both are seen without loading the screen again
  expect(afterVisit).toEqual(["충전소 1"]);
  expect(screen.queryByText("최근 본 충전소")).not.toBeInTheDocument();
});
