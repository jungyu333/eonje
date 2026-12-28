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

test("the error screen says that loading failed and what to do", () => {
  // GIVEN an error thrown while a screen was drawn
  const error = new Error("secret detail");

  // WHEN the error screen is drawn
  render(<ErrorScreen error={error} retry={vi.fn<() => void>()} />);

  // THEN the main heading says so, and the line below it says when to come back
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^불러오지 못했어요$/);
  expect(screen.getByText("잠시 뒤에 다시 해 보세요.")).toBeInTheDocument();
});

test("the ways out of the error screen are to load it again, then to leave it", () => {
  // GIVEN an error thrown while a screen was drawn
  // WHEN the error screen is drawn
  const { container } = render(
    <ErrorScreen error={new Error("secret detail")} retry={vi.fn<() => void>()} />,
  );

  // THEN the button comes before the link to the find screen, and there is no third way
  const [reload, leave, ...rest] = Array.from(container.querySelectorAll("a, button"));
  expect(reload).toBe(screen.getByRole("button", { name: "다시 불러오기" }));
  expect(reload).toHaveAttribute("type", "button");
  expect(leave).toBe(screen.getByRole("link", { name: "충전소 찾기" }));
  expect(leave).toHaveAttribute("href", "/");
  expect(rest).toEqual([]);
});

test("the icons of the error screen are not read aloud", () => {
  // GIVEN an error thrown while a screen was drawn
  // WHEN the error screen is drawn
  const { container } = render(
    <ErrorScreen error={new Error("secret detail")} retry={vi.fn<() => void>()} />,
  );

  // THEN that of the screen and that of the button are both only to be seen
  const icons = Array.from(container.querySelectorAll("svg"));
  expect(icons.map((icon) => icon.getAttribute("aria-hidden"))).toEqual(["true", "true"]);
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
