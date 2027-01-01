// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { DayStrip } from "@/components/station/DayStrip";
import { StripLegend } from "@/components/station/StripLegend";

const FRIDAY = 5;

/** The cell that stands for "now": the one right before the word. */
function nowSample(): Element {
  const sample = screen.getByText("지금").previousElementSibling;
  if (sample === null) throw new Error('nothing stands before "지금"');
  return sample;
}

function outlineClasses(cell: Element): string[] {
  return Array.from(cell.classList)
    .filter((name) => name.includes("outline"))
    .sort();
}

test.each([
  [1, "월요일은 보통 이래요"],
  [2, "화요일은 보통 이래요"],
  [3, "수요일은 보통 이래요"],
  [4, "목요일은 보통 이래요"],
  [5, "금요일은 보통 이래요"],
  [6, "토요일은 보통 이래요"],
  [7, "일요일은 보통 이래요"],
])("on day %i it says %s", (dow, sentence) => {
  // GIVEN the day of the week of the answer
  // WHEN the legend is drawn
  render(<StripLegend dow={dow} />);

  // THEN the strips are said to be that day's usual, not today's
  expect(screen.getByText(sentence)).toBeInTheDocument();
});

test("the scale and the word for now are there to read", () => {
  // GIVEN a Friday
  // WHEN the legend is drawn
  render(<StripLegend dow={FRIDAY} />);

  // THEN none of the words is hidden from a screen reader
  for (const word of ["여유", "붐빔", "지금"]) {
    expect(screen.getByText(word).closest("[aria-hidden]")).toBeNull();
  }
});

test("the sample of now is outlined like the current hour of a strip", () => {
  // GIVEN a strip with a level at the current hour
  const { container } = render(<DayStrip levels={Array(24).fill(1)} nowHour={14} />);
  const currentHour = container.querySelector('[data-hour="14"]')!;

  // WHEN the legend is drawn
  render(<StripLegend dow={FRIDAY} />);

  // THEN the sample looks like what it explains, and only the word is read out
  expect(outlineClasses(nowSample())).toEqual(outlineClasses(currentHour));
  expect(nowSample()).toHaveClass("outline-2", "-outline-offset-2", "outline-now");
  expect(nowSample()).toHaveAttribute("aria-hidden", "true");
});

test.each([0, 8])("on the unknown day %i only the sentence about the day is missing", (dow) => {
  // GIVEN a day that is not in the week
  // WHEN the legend is drawn
  const { container } = render(<StripLegend dow={dow} />);

  // THEN no sentence without its day is left, and the rest still explains the strips
  expect(container).not.toHaveTextContent("은 보통 이래요");
  expect(container.textContent).toBe("여유붐빔지금");
  expect(container.querySelectorAll("i")).toHaveLength(5 + 1);
});

test("neither the missing data nor the period is in this legend", () => {
  // GIVEN a Friday
  // WHEN the legend is drawn
  const { container } = render(<StripLegend dow={FRIDAY} />);

  // THEN the text is the day, the scale and now, and no sample is hatched
  expect(container.textContent).toBe("금요일은 보통 이래요여유붐빔지금");
  expect(container.querySelector(".bg-hatch")).toBeNull();
});
