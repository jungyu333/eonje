// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { RecordVisit } from "@/components/station/RecordVisit";
import { readRecents } from "@/recents/store";

const GANGNAM = { id: "ME000001", name: "강남구청 주차장", address: "학동로 426" };
const NAMELESS = { id: "ME000002", name: null, address: null };

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
});

test("an opened station is recorded and nothing is drawn", () => {
  // GIVEN the screen of a station
  // WHEN it is opened
  const { container } = render(<RecordVisit {...GANGNAM} />);

  // THEN what the list needs is stored
  expect(readRecents()).toStrictEqual([GANGNAM]);
  expect(container).toBeEmptyDOMElement();
});

test("the next station on the same screen is recorded too", () => {
  // GIVEN an opened station
  const { rerender } = render(<RecordVisit {...GANGNAM} />);

  // WHEN another one takes its place
  rerender(<RecordVisit {...NAMELESS} />);

  // THEN the newer one is first
  expect(readRecents()).toStrictEqual([NAMELESS, GANGNAM]);
});

test("the same station drawn again is one visit", () => {
  // GIVEN an opened station
  const { rerender } = render(<RecordVisit {...GANGNAM} />);
  const setItem = vi.spyOn(Storage.prototype, "setItem");

  // WHEN the screen is drawn again, for another speed for example
  rerender(<RecordVisit {...GANGNAM} />);

  // THEN nothing is written
  expect(setItem).not.toHaveBeenCalled();
});
