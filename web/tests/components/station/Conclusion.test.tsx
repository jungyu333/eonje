// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { describe, expect, test } from "vitest";

import { Conclusion } from "@/components/station/Conclusion";

import { sentence } from "../../station/detail";

const TEXT = "저녁 6시부터 밤 10시까지 붐벼요";

/** The paragraph of the conclusion and the texts that are underlined in it. */
function draw(given: Parameters<typeof Conclusion>[0]["sentence"]) {
  const { container } = render(<Conclusion sentence={given} />);
  return {
    paragraph: container.querySelector("p")!,
    underlined: Array.from(container.querySelectorAll(".bg-underline")).map(
      (part) => part.textContent,
    ),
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
  test.each(["no_data", "out_of_service"] as const)("%s is small", (kind) => {
    // GIVEN a sentence that has no pattern to tell
    // WHEN the conclusion is drawn
    const { paragraph } = draw(sentence("아직 기록이 모자라요", { kind }));

    // THEN it is not shouted
    expect(paragraph).toHaveClass("text-heading");
    expect(paragraph).not.toHaveClass("text-display-sm");
  });

  test.each(["busy", "quiet", "mostly_free", "mostly_full", "all_day", "free"] as const)(
    "%s is large",
    (kind) => {
      // GIVEN a sentence that tells a pattern
      // WHEN the conclusion is drawn
      const { paragraph } = draw(sentence(TEXT, { kind }));

      // THEN it is the largest text of the screen
      expect(paragraph).toHaveClass("text-display-sm");
      expect(paragraph).not.toHaveClass("text-heading");
    },
  );
});
