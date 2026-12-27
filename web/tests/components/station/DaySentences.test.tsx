// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { DaySentences } from "@/components/station/DaySentences";

import { daySentence } from "../../station/detail";

test("the sentences are folded under a summary", () => {
  // GIVEN a sentence for a day
  // WHEN the list is drawn
  const { container } = render(<DaySentences days={[daySentence(1, "거의 늘 여유 있어요")]} />);

  // THEN the browser can open it without a script, and it is closed at first
  const details = container.querySelector("details")!;
  expect(details).not.toHaveAttribute("open");
  expect(details.querySelector("summary")!.textContent).toBe("요일별로 글로 보기");
  expect(details).toContainElement(screen.getByText("거의 늘 여유 있어요"));
});

test("each day has its name and its sentence, in the order received", () => {
  // GIVEN days that do not start on Monday
  const days = [
    daySentence(7, "낮에 붐벼요"),
    daySentence(1, "저녁에 붐벼요"),
    daySentence(3, "거의 늘 여유 있어요"),
  ];

  // WHEN the list is drawn
  const { container } = render(<DaySentences days={days} />);

  // THEN the order is the backend's
  const rows = Array.from(container.querySelectorAll("dl > div"));
  expect(rows.map((row) => Array.from(row.children).map((cell) => cell.textContent))).toEqual([
    ["일요일", "낮에 붐벼요"],
    ["월요일", "저녁에 붐벼요"],
    ["수요일", "거의 늘 여유 있어요"],
  ]);
});

test("without sentences there is nothing to unfold", () => {
  // GIVEN no days
  // WHEN the list is drawn
  const { container } = render(<DaySentences days={[]} />);

  // THEN the summary is not there either
  expect(container).toBeEmptyDOMElement();
});
