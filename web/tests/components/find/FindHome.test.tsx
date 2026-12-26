// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { FindHome } from "@/components/find/FindHome";
import type { Option } from "@/components/find/OptionList";

const DISTRICTS: Option[] = [
  { code: "11680", label: "강남구", station_count: 1062 },
  { code: "11650", label: "서초구", station_count: 5 },
];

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

test("no station is listed", () => {
  // GIVEN no conditions
  // WHEN the first screen is drawn
  const { container } = render(<FindHome districts={DISTRICTS} />);

  // THEN nothing leads to a station
  expect(container.querySelectorAll('a[href^="/stations/"]')).toHaveLength(0);
});
