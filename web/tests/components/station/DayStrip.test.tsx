// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { expect, test } from "vitest";

import { DayStrip } from "@/components/station/DayStrip";

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);

/** Levels for a whole day: level 1 everywhere except the hours given. */
function dayWith(levels: Record<number, number | null>): (number | null)[] {
  return HOURS.map((hour) => {
    const level = levels[hour];
    return level === undefined ? 1 : level;
  });
}

function cells(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>("i"));
}

function cellAt(container: HTMLElement, hour: number): HTMLElement {
  const cell = container.querySelector<HTMLElement>(`i[data-hour="${hour}"]`);
  if (cell === null) throw new Error(`no cell for hour ${hour}`);
  return cell;
}

function rampClasses(cell: HTMLElement): string[] {
  return Array.from(cell.classList).filter((name) => name.startsWith("bg-ramp-"));
}

/** The hours of the cells that have the class. */
function hoursWith(container: HTMLElement, className: string): number[] {
  return cells(container)
    .filter((cell) => cell.classList.contains(className))
    .map((cell) => Number(cell.dataset.hour));
}

test("the strip has 24 cells, one for each hour from 0 to 23 in order", () => {
  // GIVEN levels for a whole day
  // WHEN the strip is drawn
  const { container } = render(<DayStrip levels={dayWith({})} nowHour={14} />);

  // THEN each cell carries its hour
  expect(cells(container).map((cell) => cell.dataset.hour)).toEqual(HOURS.map(String));
});

test("levels 1 to 5 are drawn with the ramp color of the same number", () => {
  // GIVEN a day whose first five hours have the levels 1 to 5
  const levels = dayWith({ 0: 1, 1: 2, 2: 3, 3: 4, 4: 5 });

  // WHEN the strip is drawn
  const { container } = render(<DayStrip levels={levels} nowHour={14} />);

  // THEN each of those cells has its own ramp color and no other
  expect([0, 1, 2, 3, 4].map((hour) => rampClasses(cellAt(container, hour)))).toEqual([
    ["bg-ramp-1"],
    ["bg-ramp-2"],
    ["bg-ramp-3"],
    ["bg-ramp-4"],
    ["bg-ramp-5"],
  ]);
});

test("an hour without a level is hatched and has no ramp color", () => {
  // GIVEN a day whose 9 o'clock has too little data
  const levels = dayWith({ 9: null });

  // WHEN the strip is drawn
  const { container } = render(<DayStrip levels={levels} nowHour={14} />);

  // THEN that cell is hatched instead of painted
  expect(cellAt(container, 9)).toHaveClass("bg-hatch");
  expect(rampClasses(cellAt(container, 9))).toEqual([]);
});

test.each([0, 6, 9])("the unknown level %i is hatched and has no ramp color", (level) => {
  // GIVEN a level this version of the web app does not know
  const levels = dayWith({ 9: level });

  // WHEN the strip is drawn
  const { container } = render(<DayStrip levels={levels} nowHour={14} />);

  // THEN no color is guessed for it
  expect(cellAt(container, 9)).toHaveClass("bg-hatch");
  expect(rampClasses(cellAt(container, 9))).toEqual([]);
});

test("without levels all 24 cells are hatched", () => {
  // GIVEN a station that has no levels at all
  // WHEN the strip is drawn
  const { container } = render(<DayStrip levels={null} nowHour={14} />);

  // THEN the strip is still whole
  expect(hoursWith(container, "bg-hatch")).toEqual(HOURS);
});

test("hours missing from the end of the levels are hatched", () => {
  // GIVEN levels for the first three hours only
  // WHEN the strip is drawn
  const { container } = render(<DayStrip levels={[1, 2, 3]} nowHour={14} />);

  // THEN every hour after them is hatched
  expect(hoursWith(container, "bg-hatch")).toEqual(HOURS.slice(3));
});

test.each([0, 14, 23])("at %i o'clock only the cell of that hour is outlined", (nowHour) => {
  // GIVEN the current hour, the ends of the day included
  // WHEN the strip is drawn
  const { container } = render(<DayStrip levels={dayWith({})} nowHour={nowHour} />);

  // THEN one cell is outlined, and it is that hour
  expect(hoursWith(container, "outline-now")).toEqual([nowHour]);
});

test.each([null, 0, 6, 9])("a current hour with the level %s is not outlined", (level) => {
  // GIVEN a current hour that is hatched because it has no level to point at
  const levels = dayWith({ 14: level });

  // WHEN the strip is drawn
  const { container } = render(<DayStrip levels={levels} nowHour={14} />);

  // THEN no cell is outlined, not a neighbor either
  expect(hoursWith(container, "outline-now")).toEqual([]);
});

test("without levels no cell is outlined", () => {
  // GIVEN a station that has no levels at all
  // WHEN the strip is drawn
  const { container } = render(<DayStrip levels={null} nowHour={14} />);

  // THEN the current hour is hatched like the others
  expect(hoursWith(container, "outline-now")).toEqual([]);
});

test("the only text in the strip is the hours 0, 6, 12 and 18", () => {
  // GIVEN levels for a whole day
  // WHEN the strip is drawn
  const { container } = render(<DayStrip levels={dayWith({})} nowHour={14} />);

  // THEN the four labels are there in order, and nothing else is written
  expect(container.textContent).toBe("0시6시12시18시");
});

test("the whole strip is hidden from screen readers", () => {
  // GIVEN levels for a whole day
  // WHEN the strip is drawn
  const { container } = render(<DayStrip levels={dayWith({})} nowHour={14} />);

  // THEN its outermost element is hidden, since the sentence of the row already says it
  expect(container.firstElementChild).toHaveAttribute("aria-hidden", "true");
});
