// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { SearchBox } from "@/components/find/SearchBox";

/** The hidden inputs in the order they are sent, as name and value. */
function hiddenInputs(container: HTMLElement): [string, string][] {
  return Array.from(container.querySelectorAll<HTMLInputElement>('input[type="hidden"]')).map(
    (input) => [input.name, input.value],
  );
}

test("the search box is a search form that goes to the find screen", () => {
  // GIVEN nothing searched yet
  // WHEN the search box is drawn
  render(<SearchBox id="find-search" />);

  // THEN the form leads to /
  expect(screen.getByRole("search")).toHaveAttribute("action", "/");
});

test("the input is found by its label and has the name q and the given id", () => {
  // GIVEN the id chosen by the screen
  // WHEN the search box is drawn
  render(<SearchBox id="find-search" />);

  // THEN the label leads to that input, and its text is sent as q
  const input = screen.getByLabelText("충전소 이름이나 주소");
  expect(input).toHaveAttribute("id", "find-search");
  expect(input).toHaveAttribute("name", "q");
});

test("the empty input shows an example, and its label says what it is for", () => {
  // GIVEN nothing searched yet
  // WHEN the search box is drawn
  render(<SearchBox id="find-search" />);

  // THEN the example does not replace the label, which only a screen reader reads
  const input = screen.getByPlaceholderText("예) 강남구청 또는 테헤란로 152");
  expect(input).toHaveAccessibleName("충전소 이름이나 주소");
  expect(input).toHaveClass("placeholder:text-caption");
  expect(screen.getByText("충전소 이름이나 주소")).toHaveClass("sr-only");
});

test("the current search word is in the input", () => {
  // GIVEN a visitor who searched for a word
  // WHEN the search box is drawn
  render(<SearchBox id="find-search" q="강남" />);

  // THEN the word is there to be corrected
  expect(screen.getByLabelText("충전소 이름이나 주소")).toHaveValue("강남");
});

test("without a search word the input is empty", () => {
  // GIVEN nothing searched yet
  // WHEN the search box is drawn
  render(<SearchBox id="find-search" />);

  // THEN the input has no text
  expect(screen.getByLabelText("충전소 이름이나 주소")).toHaveValue("");
});

test("the search box has a submit button", () => {
  // GIVEN a visitor who types Korean, where Enter alone would cut the last letter
  // WHEN the search box is drawn
  render(<SearchBox id="find-search" />);

  // THEN there is a button that sends the form
  expect(screen.getByRole("button", { name: "찾기" })).toHaveAttribute("type", "submit");
});

test("the input takes at most 50 characters", () => {
  // GIVEN the length the API accepts
  // WHEN the search box is drawn
  render(<SearchBox id="find-search" />);

  // THEN the input stops at it
  expect(screen.getByLabelText("충전소 이름이나 주소")).toHaveAttribute("maxlength", "50");
});

test("without conditions to keep there are no hidden inputs", () => {
  // GIVEN a search box that clears the filters
  // WHEN it is drawn
  const { container } = render(<SearchBox id="find-search" q="강남" />);

  // THEN the search word is all that is sent
  expect(hiddenInputs(container)).toEqual([]);
});

test("the filters are kept as hidden inputs, the search word and the page are not", () => {
  // GIVEN every condition the address can hold
  const keep = {
    q: "강남",
    sigungu_code: "11680",
    facility: "B0",
    speed: "fast",
    restricted: "false",
    page: "3",
  };

  // WHEN the search box is drawn
  const { container } = render(<SearchBox id="find-search" q="강남" keep={keep} />);

  // THEN the four filters are sent unchanged; q is the visible input and a search starts at page 1
  expect(hiddenInputs(container)).toEqual([
    ["sigungu_code", "11680"],
    ["facility", "B0"],
    ["speed", "fast"],
    ["restricted", "false"],
  ]);
});

test("a condition that is not set has no hidden input", () => {
  // GIVEN one filter only
  // WHEN the search box is drawn
  const { container } = render(<SearchBox id="find-search" keep={{ speed: "fast" }} />);

  // THEN no empty value is sent for the others
  expect(hiddenInputs(container)).toEqual([["speed", "fast"]]);
});

test("the compact search box is low", () => {
  // GIVEN a place without room for a finger-sized box
  // WHEN the search box is drawn compact
  render(<SearchBox id="header-search" compact />);

  // THEN both the input and the button are low
  const input = screen.getByLabelText("충전소 이름이나 주소");
  expect(input).toHaveClass("h-6");
  expect(input).not.toHaveClass("h-touch");
  const button = screen.getByRole("button", { name: "찾기" });
  expect(button).toHaveClass("size-6");
  expect(button).not.toHaveClass("size-touch");
});

test("the search box is finger-sized unless it is asked to be compact", () => {
  // GIVEN a screen that is also used by touch
  // WHEN the search box is drawn
  render(<SearchBox id="find-search" />);

  // THEN both the input and the button have the touch size
  const input = screen.getByLabelText("충전소 이름이나 주소");
  expect(input).toHaveClass("h-touch");
  expect(input).not.toHaveClass("h-6");
  const button = screen.getByRole("button", { name: "찾기" });
  expect(button).toHaveClass("size-touch");
  expect(button).not.toHaveClass("size-6");
});

test("typing in the search box darkens its border instead of drawing the focus ring", () => {
  // GIVEN an input that gets the focus from a mouse click too
  // WHEN the search box is drawn
  render(<SearchBox id="find-search" />);

  // THEN the form reacts with its border only
  const form = screen.getByRole("search");
  expect(form).toHaveClass("focus-within:border-strong");
  expect(form).not.toHaveClass("focus-ring-within");
});
