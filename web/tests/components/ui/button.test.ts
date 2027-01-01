import { expect, test } from "vitest";

import { PILL, PILL_PAIR_ITEM, PILL_PICKER, PILL_ROW_ACTION } from "@/components/ui/button";

// jsdom has no layout: it cannot tell how large a pill is or what covers its focus ring.
// These tests watch the class names that were measured in a browser instead.

const PILLS: [string, string][] = [
  ["PILL", PILL],
  ["PILL_PICKER", PILL_PICKER],
  ["PILL_PAIR_ITEM", PILL_PAIR_ITEM],
];

test.each([...PILLS, ["PILL_ROW_ACTION", PILL_ROW_ACTION] as [string, string]])(
  "%s has an unseen area as high as a finger needs",
  (_name, classes) => {
    // GIVEN the classes of something in the filter row
    const names = classes.split(" ");

    // WHEN the ones that make the area to press are looked for
    const insets = names.filter((name) => name.startsWith("after:-inset-y-"));

    // THEN the area has a height of its own: an inset is counted from inside the border, and falls short
    expect(names).toContain("after:h-touch");
    expect(insets).toEqual([]);
  },
);

test.each(PILLS)("%s itself is lower than the area to press", (_name, classes) => {
  // GIVEN the classes of a pill
  // WHEN they are split into names
  const names = classes.split(" ");

  // THEN what is seen has the small height, and nothing stretches it
  expect(names).toContain("h-control-sm");
  expect(names).not.toContain("min-h-touch");
});

test("the focused half of a pair comes above the other half", () => {
  // GIVEN the classes of one half, which touches the other
  // WHEN they are split into names
  const names = PILL_PAIR_ITEM.split(" ");

  // THEN the neighbor does not cover its focus ring
  expect(names).toContain("focus-visible:z-1");
});
