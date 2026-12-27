// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";

import { Pager } from "@/components/find/Pager";

const pendingLink = vi.hoisted(() => ({ pending: false }));

vi.mock("next/link", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useLinkStatus: () => ({ pending: pendingLink.pending }),
}));

beforeEach(() => {
  pendingLink.pending = false;
});

/** What the element says is waiting, one entry for each mark in it. */
function pendingScopes(element: HTMLElement): (string | undefined)[] {
  return Array.from(element.querySelectorAll<HTMLElement>("[data-pending]")).map(
    (mark) => mark.dataset.pending,
  );
}

/** The end of the list in this direction: words that cannot be pressed. */
function expectNoWay(name: string): void {
  expect(screen.queryByRole("link", { name })).not.toBeInTheDocument();
  expect(screen.getByText(name)).toHaveAttribute("aria-disabled", "true");
}

test("the pager is a navigation named page", () => {
  // GIVEN a list of many pages
  // WHEN the pager is drawn
  render(<Pager conditions={{ q: "a" }} page={1} count={1062} pageSize={20} />);

  // THEN a screen reader can tell it from the menu
  expect(screen.getByRole("navigation", { name: "페이지" })).toBeInTheDocument();
});

test("the middle says the current page and the last page", () => {
  // GIVEN 1062 stations, which fill 53 pages and a part of one more
  // WHEN the second page is drawn
  render(<Pager conditions={{ q: "a", page: "2" }} page={2} count={1062} pageSize={20} />);

  // THEN the part counts as a page
  expect(screen.getByText("2 / 54")).toBeInTheDocument();
});

test("a page in the middle links to the one before and the one after", () => {
  // GIVEN the second page
  // WHEN the pager is drawn
  render(<Pager conditions={{ q: "a", page: "2" }} page={2} count={1062} pageSize={20} />);

  // THEN both keep the search word, and the first page is not written in the address
  expect(screen.getByRole("link", { name: "이전" })).toHaveAttribute("href", "/?q=a");
  expect(screen.getByRole("link", { name: "다음" })).toHaveAttribute("href", "/?q=a&page=3");
});

test("on the first page only the next page can be pressed", () => {
  // GIVEN an address without a page
  // WHEN the pager is drawn
  render(<Pager conditions={{ q: "a" }} page={1} count={1062} pageSize={20} />);

  // THEN there is no way back
  expectNoWay("이전");
  expect(screen.getByRole("link", { name: "다음" })).toHaveAttribute("href", "/?q=a&page=2");
});

test("on the last page only the previous page can be pressed", () => {
  // GIVEN the last of 54 pages
  // WHEN the pager is drawn
  render(<Pager conditions={{ q: "a", page: "54" }} page={54} count={1062} pageSize={20} />);

  // THEN there is no way on
  expect(screen.getByRole("link", { name: "이전" })).toHaveAttribute("href", "/?q=a&page=53");
  expectNoWay("다음");
});

test.each([
  ["a single page", 5],
  ["nothing found", 0],
])("with %s the pager says 1 / 1 and leads nowhere", (_case, count) => {
  // GIVEN a list that fits on one page, or an empty one
  // WHEN the pager is drawn
  render(<Pager conditions={{ q: "a" }} page={1} count={count} pageSize={20} />);

  // THEN the last page is never 0
  expect(screen.getByText("1 / 1")).toBeInTheDocument();
  expectNoWay("이전");
  expectNoWay("다음");
});

test("a page link that waits says that the station list waits", () => {
  // GIVEN a pressed page link whose list has not arrived
  pendingLink.pending = true;

  // WHEN a page in the middle is drawn
  render(<Pager conditions={{ q: "a", page: "2" }} page={2} count={1062} pageSize={20} />);

  // THEN both links can carry the mark
  expect(pendingScopes(screen.getByRole("link", { name: "이전" }))).toEqual(["list"]);
  expect(pendingScopes(screen.getByRole("link", { name: "다음" }))).toEqual(["list"]);
});

test.each([
  ["first", 1, "이전", "다음"],
  ["last", 54, "다음", "이전"],
])("on the %s page the side without a link has no mark", (_case, page, noWay, way) => {
  // GIVEN a page link that waits, on a page with one way to go
  pendingLink.pending = true;

  // WHEN the pager is drawn
  render(<Pager conditions={{ q: "a" }} page={page} count={1062} pageSize={20} />);

  // THEN only the link has the mark
  expect(pendingScopes(screen.getByText(noWay))).toEqual([]);
  expect(pendingScopes(screen.getByRole("link", { name: way }))).toEqual(["list"]);
});

test("at rest the pager has no mark", () => {
  // GIVEN page links nobody has pressed
  // WHEN the pager is drawn
  render(<Pager conditions={{ q: "a", page: "2" }} page={2} count={1062} pageSize={20} />);

  // THEN nothing waits
  expect(pendingScopes(screen.getByRole("navigation"))).toEqual([]);
});
