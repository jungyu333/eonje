// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import ErrorScreen from "@/app/error";

beforeEach(() => {
  // The screen logs the error it receives; keep it out of the test output
  vi.spyOn(console, "error").mockImplementation(() => undefined);
});

afterEach(() => {
  vi.restoreAllMocks();
});

test("the error screen says in its heading that loading failed", () => {
  // GIVEN an error thrown while a screen was drawn
  const error = new Error("secret detail");

  // WHEN the error screen is drawn
  render(<ErrorScreen error={error} retry={vi.fn<() => void>()} />);

  // THEN the main heading says so
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^불러오지 못했어요$/);
});

test("pressing the reload button calls retry once", () => {
  // GIVEN the error screen with a retry function
  const retry = vi.fn<() => void>();
  render(<ErrorScreen error={new Error("secret detail")} retry={retry} />);

  // WHEN the button is pressed once
  fireEvent.click(screen.getByRole("button", { name: "다시 불러오기" }));

  // THEN retry ran once, so drawing the screen did not call it by itself
  expect(retry).toHaveBeenCalledTimes(1);
});

test("the error screen does not show the text of the error", () => {
  // GIVEN an error whose text is not meant for visitors
  const error = new Error("secret detail");

  // WHEN the error screen is drawn
  render(<ErrorScreen error={error} retry={vi.fn<() => void>()} />);

  // THEN the text is nowhere in the page, attributes included
  expect(document.body.innerHTML).not.toContain("secret detail");
});

test("the error screen logs the error to the console", () => {
  // GIVEN an error thrown while a screen was drawn
  const error = new Error("secret detail");

  // WHEN the error screen is drawn
  render(<ErrorScreen error={error} retry={vi.fn<() => void>()} />);

  // THEN the console received that error
  expect(console.error).toHaveBeenCalledWith(error);
});

test("the error screen does not apologize", () => {
  // GIVEN an error thrown while a screen was drawn
  const error = new Error("secret detail");

  // WHEN the error screen is drawn
  render(<ErrorScreen error={error} retry={vi.fn<() => void>()} />);

  // THEN no apology is on the screen
  expect(document.body).not.toHaveTextContent("죄송");
});
