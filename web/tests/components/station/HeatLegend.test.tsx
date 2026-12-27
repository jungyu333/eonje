// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { HeatLegend } from "@/components/station/HeatLegend";

const PERIOD = { start: "2026-11-29", end: "2026-12-26" };

test("the legend names both ends, the missing data and the period", () => {
  // GIVEN the period of the aggregate
  // WHEN the legend is drawn
  render(<HeatLegend period={PERIOD} />);

  // THEN each of them is there to read
  for (const text of ["한가함", "붐빔", "자료 부족", "11월 29일 ~ 12월 26일"]) {
    expect(screen.getByText(text)).toBeInTheDocument();
  }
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
