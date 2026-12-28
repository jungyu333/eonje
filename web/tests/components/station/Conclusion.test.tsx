// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { describe, expect, test } from "vitest";

import { Conclusion } from "@/components/station/Conclusion";

import { sentence } from "../../station/detail";

const TEXT = "저녁 6시부터 밤 10시까지 붐벼요";

/** The paragraph of the conclusion, the texts that are underlined in it and its icons. */
function draw(given: Parameters<typeof Conclusion>[0]["sentence"]) {
  const { container } = render(<Conclusion sentence={given} />);
  return {
    paragraph: container.querySelector("p")!,
    underlined: Array.from(container.querySelectorAll(".bg-underline")).map(
      (part) => part.textContent,
    ),
    icons: Array.from(container.querySelectorAll("svg")),
  };
}

describe("the underlined part", () => {
  test.each([
    ["at the start", "저녁 6시부터 밤 10시까지"],
    ["in the middle", "밤 10시"],
    ["at the end", "붐벼요"],
    ["all of it", TEXT],
  ])("a highlight %s is underlined and the sentence stays whole", (_case, highlight) => {
    // GIVEN a sentence and the part of it that tells the time
    // WHEN the conclusion is drawn
    const { paragraph, underlined } = draw(sentence(TEXT, { highlight }));

    // THEN only that part is marked, and no letter is lost or doubled
    expect(underlined).toEqual([highlight]);
    expect(paragraph.textContent).toBe(TEXT);
  });

  test.each([
    ["missing", null],
    ["empty", ""],
    ["not in the sentence", "아침 8시"],
  ])("a highlight that is %s underlines nothing", (_case, highlight) => {
    // GIVEN a sentence without a part to mark
    // WHEN the conclusion is drawn
    const { paragraph, underlined } = draw(sentence(TEXT, { highlight }));

    // THEN the sentence is as the API wrote it
    expect(underlined).toEqual([]);
    expect(paragraph.textContent).toBe(TEXT);
  });
});

describe("the size", () => {
  test("no_data is small", () => {
    // GIVEN a sentence that has no pattern to tell
    // WHEN the conclusion is drawn
    const { paragraph, icons } = draw(sentence("아직 기록이 모자라요", { kind: "no_data" }));

    // THEN it is not shouted, and it is not a warning
    expect(paragraph).toHaveClass("text-heading", "md:text-title");
    expect(paragraph).not.toHaveClass("text-display-sm");
    expect(paragraph).not.toHaveClass("md:text-display");
    expect(paragraph).not.toHaveClass("bg-danger");
    expect(icons).toEqual([]);
  });

  test.each(["busy", "quiet", "mostly_free", "mostly_full", "all_day", "free"] as const)(
    "%s is large",
    (kind) => {
      // GIVEN a sentence that tells a pattern
      // WHEN the conclusion is drawn
      const { paragraph, icons } = draw(sentence(TEXT, { kind }));

      // THEN it is the largest text of the screen, and it is not a warning
      expect(paragraph).toHaveClass("text-display-sm", "md:text-display");
      expect(paragraph).not.toHaveClass("text-heading");
      expect(paragraph).not.toHaveClass("bg-danger");
      expect(icons).toEqual([]);
    },
  );
});

describe("a dead station", () => {
  const DEAD = "지금은 충전기가 모두 고장 상태예요";

  test("the sentence is a warning with an icon that is not read aloud", () => {
    // GIVEN the sentence of a station whose chargers are all broken
    // WHEN the conclusion is drawn
    const { paragraph, icons } = draw(sentence(DEAD, { kind: "out_of_service" }));

    // THEN it has the colour of faults and one icon, and the words of the API as they are
    expect(paragraph).toHaveClass("bg-danger");
    expect(paragraph.textContent).toBe(DEAD);
    expect(icons).toHaveLength(1);
    expect(icons[0]).toHaveAttribute("aria-hidden", "true");
  });

  test("the warning has neither the large nor the small size of a conclusion", () => {
    // GIVEN the sentence of a dead station
    // WHEN the conclusion is drawn
    const { paragraph } = draw(sentence(DEAD, { kind: "out_of_service" }));

    // THEN it is written like the line about faults of the chargers
    for (const size of ["text-display-sm", "md:text-display", "text-heading", "md:text-title"]) {
      expect(paragraph).not.toHaveClass(size);
    }
  });

  test("a highlight is not underlined in the warning", () => {
    // GIVEN a sentence of a dead station that comes with a part to mark
    // WHEN the conclusion is drawn
    const { paragraph, underlined } = draw(
      sentence(DEAD, { kind: "out_of_service", highlight: "모두 고장" }),
    );

    // THEN nothing is marked and no letter is lost
    expect(underlined).toEqual([]);
    expect(paragraph.textContent).toBe(DEAD);
  });
});
