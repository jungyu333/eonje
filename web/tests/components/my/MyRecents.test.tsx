// @vitest-environment jsdom
import { act, fireEvent, render, screen } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, test } from "vitest";

import { MyRecents } from "@/components/my/MyRecents";
import { clearRecents, recordVisit, RECENTS_STORAGE_KEY } from "@/recents/store";

const EMPTY = "최근 본 충전소가 여기에 모여요";

function visit(count: number) {
  for (let index = 1; index <= count; index += 1) {
    recordVisit({ id: `S${index}`, name: `충전소 ${index}`, address: null });
  }
}

function expectEmptyMessage() {
  expect(screen.getByRole("heading", { level: 2, name: EMPTY })).toBeInTheDocument();
  expect(screen.getByText("충전소를 열어 보면 다음에 바로 다시 열 수 있어요.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "충전소 찾기" })).toHaveAttribute("href", "/");
  expect(screen.queryByRole("button", { name: "기록 지우기" })).not.toBeInTheDocument();
}

afterEach(() => {
  window.localStorage.clear();
});

test("without a record it says what will be here", () => {
  // GIVEN a first visitor
  // WHEN the list is drawn
  render(<MyRecents />);

  // THEN there is a way on, and nothing to clear
  expectEmptyMessage();
});

test("all twenty stations are listed", () => {
  // GIVEN a full list
  visit(20);

  // WHEN it is drawn
  render(<MyRecents />);

  // THEN none is left out, the newest is first, and the empty message is not there
  const names = screen.getAllByRole("link").map((link) => link.textContent);
  expect(names).toHaveLength(20);
  expect([names[0], names[19]]).toEqual(["충전소 20", "충전소 1"]);
  expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("최근 본 충전소");
  expect(screen.getByRole("button", { name: "기록 지우기" })).toBeInTheDocument();
});

test("clearing empties the browser and the screen", () => {
  // GIVEN stored stations
  visit(3);
  render(<MyRecents />);

  // WHEN the button is pressed
  fireEvent.click(screen.getByRole("button", { name: "기록 지우기" }));

  // THEN nothing is left, and the screen says so at once
  expect(window.localStorage.getItem(RECENTS_STORAGE_KEY)).toBeNull();
  expectEmptyMessage();
});

describe("the keyboard focus", () => {
  /** Puts the focus on the button that clears the list, and presses it. */
  function clearByKeyboard() {
    const button = screen.getByRole("button", { name: "기록 지우기" });
    button.focus();
    expect(button).toHaveFocus();
    fireEvent.click(button);
  }

  test("goes to the way on when the pressed button disappears", () => {
    // GIVEN a keyboard user with a record
    visit(3);
    render(<MyRecents />);

    // WHEN the list is cleared
    clearByKeyboard();

    // THEN the next key press starts from what took its place
    expect(screen.getByRole("link", { name: "충전소 찾기" })).toHaveFocus();
  });

  test("is not taken by a screen that starts empty", () => {
    // GIVEN a first visitor
    // WHEN the screen is drawn
    render(<MyRecents />);

    // THEN the reading starts at the top as on every screen
    expect(screen.getByRole("link", { name: "충전소 찾기" })).toBeInTheDocument();
    expect(document.body).toHaveFocus();
  });

  test("is not taken when the list is cleared from elsewhere", () => {
    // GIVEN a record that nobody cleared here
    visit(1);
    render(<MyRecents />);

    // WHEN another tab clears it
    act(() => clearRecents());

    // THEN the visitor stays where they were
    expect(screen.getByRole("link", { name: "충전소 찾기" })).toBeInTheDocument();
    expect(document.body).toHaveFocus();
  });

  test("is moved once for each press, not for a later change from elsewhere", () => {
    // GIVEN a list that was cleared here, and the focus that moved on since
    visit(1);
    render(<MyRecents />);
    clearByKeyboard();
    (document.activeElement as HTMLElement).blur();

    // WHEN a station is opened and the list is cleared from elsewhere
    act(() => visit(1));
    expect(screen.getByRole("button", { name: "기록 지우기" })).toBeInTheDocument();
    act(() => clearRecents());

    // THEN the earlier press is forgotten
    expect(screen.getByRole("link", { name: "충전소 찾기" })).toBeInTheDocument();
    expect(document.body).toHaveFocus();
  });
});

test("the server does not claim to know the list", () => {
  // GIVEN a visitor with a record, which the server cannot see
  visit(1);

  // WHEN the server draws the screen
  const html = renderToString(<MyRecents />);

  // THEN neither state is sent: the wrong one would be seen for a moment
  expect(html).toBe("");
});
