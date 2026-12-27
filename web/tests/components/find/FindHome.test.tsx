// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";

import { FindHome } from "@/components/find/FindHome";
import type { Option } from "@/components/find/OptionList";
import { recordVisit } from "@/recents/store";

const DISTRICTS: Option[] = [
  { code: "11680", label: "강남구", station_count: 1062 },
  { code: "11650", label: "서초구", station_count: 5 },
];

afterEach(() => {
  window.localStorage.clear();
});

test("the heading says what the service is for", () => {
  // GIVEN a visitor who has not looked for anything yet
  // WHEN the first screen is drawn
  render(<FindHome districts={DISTRICTS} />);

  // THEN both halves of the sentence are in the one main heading
  const heading = screen.getByRole("heading", { level: 1 });
  expect(heading).toHaveTextContent("충전소가 언제 붐비는지");
  expect(heading).toHaveTextContent("알려 드려요");
});

test("the search box has the id of the find screen and keeps nothing", () => {
  // GIVEN no conditions
  // WHEN the first screen is drawn
  render(<FindHome districts={DISTRICTS} />);

  // THEN there is one search form, and only the search word is sent
  const form = screen.getByRole("search");
  expect(screen.getByLabelText("충전소 이름이나 주소")).toHaveAttribute("id", "find-search");
  expect(form.querySelectorAll('input[type="hidden"]')).toHaveLength(0);
});

test("the areas are behind a closed button", () => {
  // GIVEN areas to choose from
  // WHEN the first screen is drawn
  render(<FindHome districts={DISTRICTS} />);

  // THEN the button says it is closed, and the list is not there
  expect(screen.getByRole("button", { name: "동네로 찾기" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );
  expect(screen.queryByRole("list", { name: "지역" })).not.toBeInTheDocument();
});

test("the recent stations come after the button for the areas", () => {
  // GIVEN a visitor who opened a station before
  recordVisit({ id: "ME000001", name: "강남구청 주차장", address: null });

  // WHEN the first screen is drawn
  render(<FindHome districts={DISTRICTS} />);

  // THEN the ways to look for a station stay in their place
  const heading = screen.getByRole("heading", { level: 2, name: "최근 본 충전소" });
  const button = screen.getByRole("button", { name: "동네로 찾기" });
  expect(button.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByRole("link", { name: "강남구청 주차장" })).toHaveAttribute(
    "href",
    "/stations/ME000001",
  );
});

test("a first visitor sees no station", () => {
  // GIVEN no conditions and no record
  // WHEN the first screen is drawn
  const { container } = render(<FindHome districts={DISTRICTS} />);

  // THEN nothing leads to a station, and no label stands over an empty list
  expect(screen.queryByText("최근 본 충전소")).not.toBeInTheDocument();
  expect(container.querySelectorAll('a[href^="/stations/"]')).toHaveLength(0);
});
