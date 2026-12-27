// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import { PatternExplorer } from "@/components/station/PatternExplorer";
import { type HeatCell, type Slot, slotIndex } from "@/station/pattern";

const NOW: Slot = { dow: 3, hour: 18 };
const NO_SENTENCE = "기록이 충분하지 않아요";

/** 168 cells of level 1, each with a sentence that names its slot; `changes` are laid over them. */
function cellsWith(changes: [Slot, HeatCell][] = []): HeatCell[] {
  const cells: HeatCell[] = [];
  for (let dow = 1; dow <= 7; dow += 1) {
    for (let hour = 0; hour < 24; hour += 1) {
      cells.push({ level: 1, text: `문장 ${dow}-${hour}` });
    }
  }
  for (const [slot, cell] of changes) cells[slotIndex(slot)] = cell;
  return cells;
}

function draw(cells: HeatCell[] = cellsWith(), now: Slot = NOW): HTMLElement {
  return render(<PatternExplorer cells={cells} now={now} />).container;
}

function heatmap(): HTMLElement {
  return screen.getByRole("group");
}

function cell(slot: string): HTMLElement {
  const found = heatmap().querySelector<HTMLElement>(`[data-slot="${slot}"]`);
  if (found === null) throw new Error(`no cell ${slot}`);
  return found;
}

/** The slots that are marked as chosen. */
function chosen(): (string | undefined)[] {
  return Array.from(heatmap().querySelectorAll<HTMLElement>('[data-on="true"]')).map(
    (item) => item.dataset.slot,
  );
}

/** The line above the picture. */
function line(): HTMLElement {
  const found = document.querySelector<HTMLElement>("[aria-live]");
  if (found === null) throw new Error("no line for the chosen cell");
  return found;
}

function button(name: string): HTMLElement {
  return screen.getByRole("button", { name });
}

describe("the picture", () => {
  test("there is one cell for each hour of the week, from Monday to Sunday", () => {
    // GIVEN the cells of a week
    // WHEN the picture is drawn
    draw();

    // THEN they are in reading order, and a screen reader does not go through all of them
    const cells = Array.from(heatmap().querySelectorAll<HTMLElement>("[data-slot]"));
    expect(cells).toHaveLength(168);
    expect(cells[0]!.dataset.slot).toBe("1-0");
    expect(cells[23]!.dataset.slot).toBe("1-23");
    expect(cells[24]!.dataset.slot).toBe("2-0");
    expect(cells[167]!.dataset.slot).toBe("7-23");
    expect(cells.every((item) => item.getAttribute("aria-hidden") === "true")).toBe(true);
  });

  test("each cell is painted with its own level, and hatched without a known one", () => {
    // GIVEN cells of every level, one without a level and one from a newer backend
    draw(
      cellsWith([
        [
          { dow: 1, hour: 0 },
          { level: 2, text: "a" },
        ],
        [
          { dow: 2, hour: 5 },
          { level: 3, text: "a" },
        ],
        [
          { dow: 4, hour: 12 },
          { level: 4, text: "a" },
        ],
        [
          { dow: 7, hour: 23 },
          { level: 5, text: "a" },
        ],
        [
          { dow: 5, hour: 9 },
          { level: null, text: null },
        ],
        [
          { dow: 5, hour: 10 },
          { level: 6, text: "a" },
        ],
      ]),
    );

    // WHEN the cells are looked at
    // THEN the shade is at the slot it belongs to
    expect(cell("1-0")).toHaveClass("bg-ramp-2");
    expect(cell("2-5")).toHaveClass("bg-ramp-3");
    expect(cell("4-12")).toHaveClass("bg-ramp-4");
    expect(cell("7-23")).toHaveClass("bg-ramp-5");
    expect(cell("1-1")).toHaveClass("bg-ramp-1");
    expect(cell("5-9")).toHaveClass("bg-hatch");
    expect(cell("5-10")).toHaveClass("bg-hatch");
    expect(heatmap().querySelectorAll(".bg-hatch")).toHaveLength(2);
  });

  test("only the letter of today is heavy", () => {
    // GIVEN a Wednesday
    // WHEN the picture is drawn
    draw();

    // THEN the row of today can be found
    const heavy = ["월", "화", "수", "목", "금", "토", "일"].filter((name) =>
      within(heatmap()).getByText(name).classList.contains("font-heavy"),
    );
    expect(heavy).toEqual(["수"]);
  });

  test("the hours and the days around the cells are not read aloud", () => {
    // GIVEN a screen reader, which hears the line above the picture instead
    // WHEN the picture is drawn
    draw();

    // THEN no text in the picture is left for it
    for (const text of ["0시", "6시", "12시", "18시", "월", "화", "수", "목", "금", "토", "일"]) {
      expect(within(heatmap()).getByText(text)).toHaveAttribute("aria-hidden", "true");
    }
  });

  test("the picture is one stop for the keyboard, with a name", () => {
    // GIVEN a keyboard user
    // WHEN the picture is drawn
    draw();

    // THEN it takes the focus once and says how to move; the chosen cell shows the focus
    expect(heatmap()).toHaveAttribute("tabindex", "0");
    expect(heatmap()).toHaveAccessibleName(/화살표 키/);
    expect(heatmap()).toHaveClass("outline-none");
    expect(heatmap().querySelectorAll("button, a, [tabindex]")).toHaveLength(0);
  });
});

describe("the line of the chosen cell", () => {
  test("at first it is the cell of now", () => {
    // GIVEN Wednesday six o'clock in the evening
    // WHEN the picture is drawn
    draw();

    // THEN the line has its name, the mark of now and its sentence
    expect(chosen()).toEqual(["3-18"]);
    expect(within(line()).getByText("수요일 저녁 6시")).toBeInTheDocument();
    expect(within(line()).getByText("지금")).toBeInTheDocument();
    expect(within(line()).getByText("문장 3-18")).toBeInTheDocument();
    expect(line()).toHaveAttribute("aria-live", "polite");
  });

  test("a cell without a sentence says that there is not enough data", () => {
    // GIVEN a cell of now that the aggregate knows too little about
    // WHEN the picture is drawn
    draw(cellsWith([[NOW, { level: null, text: null }]]));

    // THEN it is not read as free
    expect(within(line()).getByText(NO_SENTENCE)).toBeInTheDocument();
  });

  test.each([
    ["한 시간 뒤", "3-19", "수요일 저녁 7시"],
    ["한 시간 앞", "3-17", "수요일 저녁 5시"],
  ])("%s moves to %s", (name, slot, title) => {
    // GIVEN the cell of now
    draw();

    // WHEN the button is pressed
    fireEvent.click(button(name));

    // THEN one cell is chosen, and the line is about it and no longer about now
    expect(chosen()).toEqual([slot]);
    expect(within(line()).getByText(title)).toBeInTheDocument();
    expect(within(line()).getByText(`문장 ${slot}`)).toBeInTheDocument();
    expect(within(line()).queryByText("지금")).not.toBeInTheDocument();
  });

  test("both buttons come after the text", () => {
    // GIVEN the line with its two buttons
    // WHEN it is drawn
    draw();

    // THEN what is chosen is read before the ways to change it
    for (const name of ["한 시간 앞", "한 시간 뒤"]) {
      expect(
        line().compareDocumentPosition(button(name)) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
    }
  });
});

describe("the keyboard", () => {
  test.each([
    ["ArrowLeft", "3-17"],
    ["ArrowRight", "3-19"],
    ["ArrowUp", "2-18"],
    ["ArrowDown", "4-18"],
  ])("%s moves to %s and does not scroll the page", (key, slot) => {
    // GIVEN the picture with the focus
    draw();

    // WHEN an arrow key is pressed
    const allowed = fireEvent.keyDown(heatmap(), { key });

    // THEN the browser does not use the key again
    expect(allowed).toBe(false);
    expect(chosen()).toEqual([slot]);
  });

  test.each(["Tab", "Enter", " ", "a"])("the key %j is left to the browser", (key) => {
    // GIVEN the picture with the focus
    draw();

    // WHEN another key is pressed
    const allowed = fireEvent.keyDown(heatmap(), { key });

    // THEN nobody is caught in the picture
    expect(allowed).toBe(true);
    expect(chosen()).toEqual(["3-18"]);
  });
});

describe("arrow keys with another key", () => {
  test.each([
    ["altKey", "ArrowLeft"],
    ["altKey", "ArrowRight"],
    ["metaKey", "ArrowLeft"],
    ["metaKey", "ArrowDown"],
    ["ctrlKey", "ArrowLeft"],
  ])("%s and %s are left to the browser", (modifier, key) => {
    // GIVEN the picture with the focus
    draw();

    // WHEN a shortcut of the browser is pressed, such as the one to go back
    const allowed = fireEvent.keyDown(heatmap(), { key, [modifier]: true });

    // THEN the browser gets it and the cell stays
    expect(allowed).toBe(true);
    expect(chosen()).toEqual(["3-18"]);
  });

  test("the shift key makes no difference", () => {
    // GIVEN the picture with the focus
    draw();

    // WHEN an arrow key is pressed with it
    const allowed = fireEvent.keyDown(heatmap(), { key: "ArrowRight", shiftKey: true });

    // THEN the cell moves as without it
    expect(allowed).toBe(false);
    expect(chosen()).toEqual(["3-19"]);
  });
});

describe("the way back to now", () => {
  test("at now its place is kept but it cannot be reached", () => {
    // GIVEN the cell of now
    // WHEN the picture is drawn
    draw();

    // THEN nothing below moves when it appears
    expect(button("지금으로 돌아가기").parentElement).toHaveClass("invisible");
    expect(button("지금으로 돌아가기")).toHaveAttribute("tabindex", "-1");
  });

  test("away from now it is shown and leads back", () => {
    // GIVEN another cell
    draw();
    fireEvent.click(button("한 시간 뒤"));
    const back = button("지금으로 돌아가기");
    expect(back.parentElement).not.toHaveClass("invisible");
    expect(back).not.toHaveAttribute("tabindex", "-1");

    // WHEN it is pressed
    fireEvent.click(back);

    // THEN the line is about now again
    expect(chosen()).toEqual(["3-18"]);
    expect(within(line()).getByText("지금")).toBeInTheDocument();
    expect(back.parentElement).toHaveClass("invisible");
  });

  test("the focus goes to the picture when the button disappears", () => {
    // GIVEN a keyboard user on the button
    draw();
    fireEvent.click(button("한 시간 뒤"));
    const back = button("지금으로 돌아가기");
    back.focus();
    expect(back).toHaveFocus();

    // WHEN it is pressed
    fireEvent.click(back);

    // THEN the next arrow key moves from now, and the focus is not lost with the button
    expect(heatmap()).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: "ArrowRight" });
    expect(chosen()).toEqual(["3-19"]);
  });
});

describe("a click", () => {
  /** Lays the cells out as a box of 240 x 70, 10 for each cell, whose corner is at (20, 10). */
  function layOut() {
    const rect = (left: number, top: number) =>
      ({ left, top, right: left + 10, bottom: top + 10 }) as DOMRect;
    vi.spyOn(cell("1-0"), "getBoundingClientRect").mockReturnValue(rect(20, 10));
    vi.spyOn(cell("7-23"), "getBoundingClientRect").mockReturnValue(rect(250, 70));
  }

  test.each([
    ["in the first cell", 25, 15, "1-0"],
    ["in the middle", 205, 35, "3-18"],
    ["just before the next column", 29, 15, "1-0"],
    ["at the start of the next column", 30, 15, "1-1"],
    ["at the start of the next row", 25, 20, "2-0"],
    ["in the last cell", 255, 75, "7-23"],
    ["on the far edge", 260, 80, "7-23"],
    ["left of the cells, on a day letter", 5, 45, "4-0"],
    ["above the cells, on an hour", 145, 2, "1-12"],
    ["beyond both ends", 1000, 1000, "7-23"],
  ])("%s picks the nearest cell", (_case, clientX, clientY, slot) => {
    // GIVEN cells too small to be hit one by one
    draw();
    layOut();

    // WHEN the picture is pressed there
    fireEvent.click(heatmap(), { clientX, clientY });

    // THEN the place decides, not the element under the finger
    expect(chosen()).toEqual([slot]);
    expect(within(line()).getByText(`문장 ${slot}`)).toBeInTheDocument();
  });

  test("on a cell itself the place decides too", () => {
    // GIVEN a laid out picture
    draw();
    layOut();

    // WHEN a cell is pressed and the click goes up to the picture
    fireEvent.click(cell("5-9"), { clientX: 115, clientY: 55 });

    // THEN it is counted once
    expect(chosen()).toEqual(["5-9"]);
  });

  test("without a size nothing is picked", () => {
    // GIVEN a picture that is not laid out, as everything in jsdom
    draw();

    // WHEN it is pressed
    fireEvent.click(heatmap(), { clientX: 25, clientY: 15 });

    // THEN there is no division by zero, and the cell stays
    expect(chosen()).toEqual(["3-18"]);
  });
});
