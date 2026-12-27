import { expect, test } from "vitest";

import { LEVELS, levelClass } from "@/components/station/levels";

test("each of the five levels has a shade of its own", () => {
  // GIVEN the levels of the API, from free to busy
  // WHEN their classes are asked for
  // THEN they are written in full, or Tailwind would not make them
  expect(LEVELS.map((level) => levelClass(level))).toEqual([
    "bg-ramp-1",
    "bg-ramp-2",
    "bg-ramp-3",
    "bg-ramp-4",
    "bg-ramp-5",
  ]);
});

test.each([null, 0, 6])("the level %s is hatched", (level) => {
  // GIVEN no level, or one this version does not know
  // WHEN its class is asked for
  // THEN no wrong shade is painted
  expect(levelClass(level)).toBe("bg-hatch");
});
