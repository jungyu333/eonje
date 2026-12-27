// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { BackLink } from "@/components/station/BackLink";

const { back } = vi.hoisted(() => ({ back: vi.fn<() => void>() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ back }) }));

/** Whether the last click was taken from the link. */
let prevented: boolean | undefined;

/** Reads the result of a click after everything else, and keeps jsdom from following the link. */
function readClick(event: Event) {
  prevented = event.defaultPrevented;
  event.preventDefault();
}

beforeEach(() => {
  back.mockReset();
  prevented = undefined;
  document.addEventListener("click", readClick);
});

afterEach(() => {
  document.removeEventListener("click", readClick);
  vi.unstubAllGlobals();
});

/** The history of this tab within this site; `undefined` is a browser that does not tell. */
function historyAt(index: number | undefined) {
  vi.stubGlobal("navigation", index === undefined ? undefined : { currentEntry: { index } });
}

function link(): HTMLElement {
  return screen.getByRole("link", { name: "뒤로" });
}

test("it is a link to the find screen", () => {
  // GIVEN the station screen
  // WHEN the link is drawn
  render(<BackLink />);

  // THEN it leads somewhere without any script too
  expect(link()).toHaveAttribute("href", "/");
  expect(link()).toHaveTextContent(/^뒤로$/);
});

test.each([1, 7])("with %i screens of this site before it, it goes back", (index) => {
  // GIVEN a visitor who came from the list
  historyAt(index);
  render(<BackLink />);

  // WHEN the link is pressed
  fireEvent.click(link());

  // THEN the list opens as it was left, once, and the link is not followed too
  expect(prevented).toBe(true);
  expect(back).toHaveBeenCalledTimes(1);
});

test.each<[string, () => void]>([
  ["the first screen of the tab", () => historyAt(0)],
  ["a browser that does not tell its history", () => historyAt(undefined)],
  ["a page without a current entry", () => vi.stubGlobal("navigation", { currentEntry: null })],
])("on %s the link is followed", (_case, prepare) => {
  // GIVEN a visitor who came from outside, or of whom that cannot be ruled out
  prepare();
  render(<BackLink />);

  // WHEN the link is pressed
  fireEvent.click(link());

  // THEN nobody is sent out of the site
  expect(prevented).toBe(false);
  expect(back).not.toHaveBeenCalled();
});

test.each(["ctrlKey", "metaKey", "shiftKey", "altKey"])(
  "with %s the browser opens the link its own way",
  (modifier) => {
    // GIVEN a visitor who came from the list
    historyAt(3);
    render(<BackLink />);

    // WHEN the link is pressed to open it elsewhere
    fireEvent.click(link(), { [modifier]: true });

    // THEN this tab does not go back
    expect(prevented).toBe(false);
    expect(back).not.toHaveBeenCalled();
  },
);
