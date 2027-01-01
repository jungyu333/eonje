// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { LevelScale } from "@/components/station/LevelScale";
import { levelClass } from "@/components/station/levels";

test("five cells stand between the two words", () => {
  // GIVEN nothing: the scale is always the same
  // WHEN it is drawn
  const { container } = render(<LevelScale />);

  // THEN it reads from free to busy, with the cells in the middle
  const parts = Array.from(container.querySelectorAll("*")).filter(
    (element) => element.childElementCount === 0,
  );
  expect(parts.map((part) => (part.tagName === "I" ? "cell" : part.textContent))).toEqual([
    "여유",
    "cell",
    "cell",
    "cell",
    "cell",
    "cell",
    "붐빔",
  ]);
});

test("the cells have the colors of the levels 1 to 5 in order", () => {
  // GIVEN nothing: the scale is always the same
  // WHEN it is drawn
  const { container } = render(<LevelScale />);

  // THEN each cell has the color that the strips and the heatmap use for that level, and no other
  const colors = Array.from(container.querySelectorAll("i")).map((cell) =>
    Array.from(cell.classList).filter((name) => name.startsWith("bg-")),
  );
  expect(colors).toEqual([1, 2, 3, 4, 5].map((level) => [levelClass(level)]));
  expect(colors.flat()).toEqual(["bg-ramp-1", "bg-ramp-2", "bg-ramp-3", "bg-ramp-4", "bg-ramp-5"]);
});

test("the cells are hidden from a screen reader, the words are not", () => {
  // GIVEN nothing: the scale is always the same
  // WHEN it is drawn
  const { container } = render(<LevelScale />);

  // THEN only what can be read is read
  for (const cell of container.querySelectorAll("i")) {
    expect(cell.closest('[aria-hidden="true"]')).not.toBeNull();
  }
  for (const word of ["여유", "붐빔"]) {
    expect(screen.getByText(word).closest("[aria-hidden]")).toBeNull();
  }
});
