// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import ErrorScreen from "@/app/error";

/** Where the visitor is. The query is a new object every time it is read, as after a navigation. */
const address = vi.hoisted(() => ({ pathname: "/", query: "" }));
vi.mock("next/navigation", () => ({
  usePathname: () => address.pathname,
  useSearchParams: () => new URLSearchParams(address.query),
}));

/** Draws the error screen; `goTo` draws it again with another query in the address. */
function renderError(error: unknown = new Error("secret detail")) {
  const retry = vi.fn<() => void>();
  const reset = vi.fn<() => void>();
  const screenOf = () => <ErrorScreen error={error} retry={retry} reset={reset} />;
  const { container, rerender } = render(screenOf());
  const goTo = (query: string) => {
    address.query = query;
    rerender(screenOf());
  };
  return { container, retry, reset, goTo };
}

beforeEach(() => {
  address.pathname = "/";
  address.query = "";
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
  renderError(error);

  // THEN the main heading says so, and the line below it says when to come back
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^불러오지 못했어요$/);
  expect(screen.getByText("잠시 뒤에 다시 해 보세요.")).toBeInTheDocument();
});

test.each([
  ["/", "q=boom"],
  ["/my", ""],
  ["/stations/x1", ""],
  ["/stations/x1", "speed=fast"],
])("the ways out of an error at %s?%s are to load it again, then to leave", (pathname, query) => {
  // GIVEN an error thrown at an address that is not the bare find screen
  Object.assign(address, { pathname, query });

  // WHEN the error screen is drawn
  const { container } = renderError();

  // THEN the button comes before the link to the find screen, and there is no third way
  const [reload, leave, ...rest] = Array.from(container.querySelectorAll("a, button"));
  expect(reload).toBe(screen.getByRole("button", { name: "다시 불러오기" }));
  expect(reload).toHaveAttribute("type", "button");
  expect(leave).toBe(screen.getByRole("link", { name: "충전소 찾기" }));
  expect(leave).toHaveAttribute("href", "/");
  expect(rest).toEqual([]);
});

test("the only way out of an error on the bare find screen is to load it again", () => {
  // GIVEN an error thrown at the address the link would lead to
  Object.assign(address, { pathname: "/", query: "" });

  // WHEN the error screen is drawn
  const { container } = renderError();

  // THEN there is no link that would do nothing when pressed
  expect(Array.from(container.querySelectorAll("a, button"))).toEqual([
    screen.getByRole("button", { name: "다시 불러오기" }),
  ]);
});

test("the icons of the error screen are not read aloud", () => {
  // GIVEN an error thrown while a screen was drawn
  // WHEN the error screen is drawn
  const { container } = renderError();

  // THEN that of the screen and that of the button are both only to be seen
  const icons = Array.from(container.querySelectorAll("svg"));
  expect(icons.map((icon) => icon.getAttribute("aria-hidden"))).toEqual(["true", "true"]);
});

test("pressing the reload button calls retry once", () => {
  // GIVEN the error screen
  const { retry, reset } = renderError();

  // WHEN the button is pressed once
  fireEvent.click(screen.getByRole("button", { name: "다시 불러오기" }));

  // THEN retry ran once, so drawing the screen did not call it by itself
  expect(retry).toHaveBeenCalledTimes(1);
  // Clearing the error without fetching again would draw the same failure
  expect(reset).not.toHaveBeenCalled();
});

test.each([
  ["to no query", "q=boom", ""],
  ["to another query", "q=a", "q=b"],
  ["from no query", "", "q=a"],
])("the error is cleared once when the address changes %s", (_case, before, after) => {
  // GIVEN the error of a screen whose state is its query
  address.query = before;
  const { retry, reset, goTo } = renderError();

  // WHEN the visitor goes to the same screen with another query
  goTo(after);

  // THEN the new screen may be drawn, and what it already received is not fetched again
  expect(reset).toHaveBeenCalledTimes(1);
  expect(retry).not.toHaveBeenCalled();
});

test("the error stays while the query is the same", () => {
  // GIVEN the error of a screen that was opened with a query
  address.query = "q=boom";
  const { reset, goTo } = renderError();

  // WHEN it is drawn again with that query
  goTo("q=boom");

  // THEN neither the first drawing nor the second one cleared it
  expect(reset).not.toHaveBeenCalled();
});

test("the error screen does not show the text of the error", () => {
  // GIVEN an error whose text is not meant for visitors
  const error = new Error("secret detail");

  // WHEN the error screen is drawn
  renderError(error);

  // THEN the text is nowhere in the page, attributes included
  expect(document.body.innerHTML).not.toContain("secret detail");
});

test("the error screen logs the error to the console", () => {
  // GIVEN an error thrown while a screen was drawn
  const error = new Error("secret detail");

  // WHEN the error screen is drawn
  renderError(error);

  // THEN the console received that error
  expect(console.error).toHaveBeenCalledWith(error);
});

test("the error screen does not apologize", () => {
  // GIVEN an error thrown while a screen was drawn
  const error = new Error("secret detail");

  // WHEN the error screen is drawn
  renderError(error);

  // THEN no apology is on the screen
  expect(document.body).not.toHaveTextContent("죄송");
});
