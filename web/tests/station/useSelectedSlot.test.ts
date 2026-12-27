// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { expect, test } from "vitest";

import type { Slot } from "@/station/pattern";
import { useSelectedSlot } from "@/station/useSelectedSlot";

const NOW: Slot = { dow: 3, hour: 18 };

function start(now: Slot = NOW) {
  return renderHook(() => useSelectedSlot(now)).result;
}

test("the first slot is now", () => {
  // GIVEN the time of the answer
  // WHEN nothing was chosen yet
  const selected = start();

  // THEN the picture starts there
  expect(selected.current.slot).toStrictEqual(NOW);
  expect(selected.current.isNow).toBe(true);
});

test("a selected slot is not now, until it is the same one", () => {
  // GIVEN the slot of now
  const selected = start();

  // WHEN another one is selected
  act(() => selected.current.select({ dow: 5, hour: 9 }));

  // THEN it is held
  expect(selected.current.slot).toStrictEqual({ dow: 5, hour: 9 });
  expect(selected.current.isNow).toBe(false);

  // WHEN the slot of now is selected by hand
  act(() => selected.current.select({ dow: 3, hour: 18 }));

  // THEN it counts as now, as another object too
  expect(selected.current.isNow).toBe(true);
});

test.each<[string, Slot, number, Slot]>([
  ["one hour on", NOW, 1, { dow: 3, hour: 19 }],
  ["one hour back", NOW, -1, { dow: 3, hour: 17 }],
  ["on over the end of the week", { dow: 7, hour: 23 }, 1, { dow: 1, hour: 0 }],
  ["back over the start of the week", { dow: 1, hour: 0 }, -1, { dow: 7, hour: 23 }],
])("a step goes %s", (_case, now, hours, expected) => {
  // GIVEN a slot
  const selected = start(now);

  // WHEN one step is made
  act(() => selected.current.step(hours));

  // THEN the day follows the hour
  expect(selected.current.slot).toStrictEqual(expected);
  expect(selected.current.isNow).toBe(false);
});

test("two steps made at once are both counted", () => {
  // GIVEN a visitor who presses faster than the screen is drawn
  const selected = start();

  // WHEN two steps come before the next drawing
  act(() => {
    selected.current.step(1);
    selected.current.step(1);
  });

  // THEN none is lost
  expect(selected.current.slot).toStrictEqual({ dow: 3, hour: 20 });
});

test("an arrow key moves the slot and says so", () => {
  // GIVEN the slot of now
  const selected = start();

  // WHEN an arrow key is pressed
  let moved: boolean | undefined;
  act(() => {
    moved = selected.current.key("ArrowRight");
  });

  // THEN the caller knows that the key was used
  expect(moved).toBe(true);
  expect(selected.current.slot).toStrictEqual({ dow: 3, hour: 19 });
});

test("another key changes nothing and says so", () => {
  // GIVEN the slot of now
  const selected = start();

  // WHEN a key that is not for moving is pressed
  let moved: boolean | undefined;
  act(() => {
    moved = selected.current.key("Enter");
  });

  // THEN the caller can leave it to the browser
  expect(moved).toBe(false);
  expect(selected.current.slot).toStrictEqual(NOW);
});

test("reset goes back to now", () => {
  // GIVEN a slot far from now
  const selected = start();
  act(() => selected.current.select({ dow: 7, hour: 0 }));

  // WHEN it is reset
  act(() => selected.current.reset());

  // THEN it is now again
  expect(selected.current.slot).toStrictEqual(NOW);
  expect(selected.current.isNow).toBe(true);
});
