// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { HeatLegend } from "@/components/station/HeatLegend";

const PERIOD = { start: "2026-11-29", end: "2026-12-26", weeks: 4 };

test("the legend names both ends, the missing data and the period", () => {
  // GIVEN the period of the aggregate
  // WHEN the legend is drawn
  render(<HeatLegend period={PERIOD} />);

  // THEN each of them is there to read
  for (const text of ["여유", "붐빔", "기록 부족", "11월 29일 ~ 12월 26일"]) {
    expect(screen.getByText(text)).toBeInTheDocument();
  }
});

test.each(["한가함", "자료 부족"])("the legend does not say %s", (word) => {
  // GIVEN a word that the rest of the service does not use for this
  // WHEN the legend is drawn
  const { container } = render(<HeatLegend period={PERIOD} />);

  // THEN it is nowhere in the legend
  expect(container).not.toHaveTextContent(word);
});

test("the button at the end tells about the weeks of this period", () => {
  // GIVEN an aggregate of three weeks
  const { container } = render(<HeatLegend period={{ ...PERIOD, weeks: 3 }} />);

  // WHEN the button in the legend is pressed
  const legend = container.firstElementChild as HTMLElement;
  const button = within(legend).getByRole("button", { name: "이 그림에 대해" });
  fireEvent.click(button);

  // THEN the text has that number, inside an element that may hold it (a paragraph may not)
  expect(screen.getByRole("note")).toHaveTextContent(/^지난 3주 동안/);
  expect(legend.tagName).toBe("DIV");
  expect(
    screen.getByText("기록 부족").compareDocumentPosition(button) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

test("the samples go from free to busy, and the hatch is the last", () => {
  // GIVEN the period of the aggregate
  // WHEN the legend is drawn
  const { container } = render(<HeatLegend period={PERIOD} />);

  // THEN there is one sample for each thing a cell can be, hidden from a screen reader
  const samples = Array.from(container.querySelectorAll("i"));
  expect(
    samples.map((sample) => Array.from(sample.classList).filter((name) => name.startsWith("bg-"))),
  ).toEqual([
    ["bg-ramp-1"],
    ["bg-ramp-2"],
    ["bg-ramp-3"],
    ["bg-ramp-4"],
    ["bg-ramp-5"],
    ["bg-hatch"],
  ]);
  for (const sample of samples) {
    expect(sample.closest("[aria-hidden]")).not.toBeNull();
  }
});
