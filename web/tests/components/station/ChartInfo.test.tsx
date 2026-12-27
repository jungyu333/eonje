// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";

import { ChartInfo } from "@/components/station/ChartInfo";

const SOURCE = "자료: 한국환경공단 전기자동차 충전소 정보";

function draw(weeks = 4) {
  render(
    <>
      <ChartInfo weeks={weeks} />
      <button type="button">다른 단추</button>
    </>,
  );
}

function button(): HTMLElement {
  return screen.getByRole("button", { name: "이 그림에 대해" });
}

function outside(): HTMLElement {
  return screen.getByRole("button", { name: "다른 단추" });
}

/** A press as a browser sends it: the pointer first, then the click. */
function press(element: HTMLElement) {
  fireEvent.pointerDown(element);
  fireEvent.click(element);
}

function expectClosed() {
  expect(button()).toHaveAttribute("aria-expanded", "false");
  expect(button()).not.toHaveAttribute("aria-controls");
  expect(screen.queryByRole("note")).not.toBeInTheDocument();
}

test("at first only the button is there", () => {
  // GIVEN the legend of the picture
  // WHEN the button is drawn
  draw();

  // THEN the text is not in the way, and the button says that there is more
  expectClosed();
  expect(screen.queryByText(SOURCE)).not.toBeInTheDocument();
});

test.each([4, 3])("a press opens the text about %i weeks and the source", (weeks) => {
  // GIVEN the number of weeks in the aggregate
  draw(weeks);

  // WHEN the button is pressed
  press(button());

  // THEN the text is there and belongs to the button
  const note = screen.getByRole("note");
  expect(note).toHaveTextContent(
    `지난 ${weeks}주 동안 이 충전소가 요일과 시간마다 얼마나 붐볐는지 보여 드려요.`,
  );
  expect(note).toHaveTextContent(SOURCE);
  expect(button()).toHaveAttribute("aria-expanded", "true");
  expect(note.id).not.toBe("");
  expect(button()).toHaveAttribute("aria-controls", note.id);
});

describe("an open text", () => {
  test("closes with the button, and does not open again at once", () => {
    // GIVEN an open text
    draw();
    press(button());

    // WHEN the button is pressed again, which is also a press outside of the text
    press(button());

    // THEN the two do not undo each other
    expectClosed();
  });

  test("closes with Escape, and the focus goes back to the button", () => {
    // GIVEN an open text and the focus elsewhere
    draw();
    press(button());
    outside().focus();

    // WHEN Escape is pressed
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });

    // THEN the keyboard is where it was opened
    expectClosed();
    expect(button()).toHaveFocus();
  });

  test("stays with another key", () => {
    // GIVEN an open text
    draw();
    press(button());

    // WHEN a key that is not for closing is pressed
    fireEvent.keyDown(button(), { key: "Tab" });

    // THEN it can still be read
    expect(screen.getByRole("note")).toBeInTheDocument();
  });

  test("closes with a press outside, which keeps the focus it is given", () => {
    // GIVEN an open text
    draw();
    press(button());
    outside().focus();

    // WHEN something else is pressed
    fireEvent.pointerDown(outside());

    // THEN the focus is not taken from what was pressed
    expectClosed();
    expect(outside()).toHaveFocus();
  });

  test("stays with a press on the text itself", () => {
    // GIVEN an open text
    draw();
    press(button());

    // WHEN its words are pressed, to select them for example
    fireEvent.pointerDown(screen.getByRole("note"));
    fireEvent.pointerDown(screen.getByText(SOURCE));

    // THEN it can still be read
    expect(screen.getByRole("note")).toBeInTheDocument();
  });
});

test.each<[string, () => void]>([
  ["was never opened", () => {}],
  [
    "was closed again",
    () => {
      press(button());
      press(button());
    },
  ],
])("Escape does nothing to a text that %s", (_case, prepare) => {
  // GIVEN a closed text and the focus elsewhere
  draw();
  prepare();
  outside().focus();

  // WHEN Escape is pressed for another reason
  fireEvent.keyDown(outside(), { key: "Escape" });

  // THEN the focus is left alone
  expectClosed();
  expect(outside()).toHaveFocus();
});
