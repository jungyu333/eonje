// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";

import { type Option, OptionList } from "@/components/find/OptionList";
import { PENDING_SELF } from "@/components/ui/pending";

const pendingLink = vi.hoisted(() => ({ pending: false }));

vi.mock("next/link", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useLinkStatus: () => ({ pending: pendingLink.pending }),
}));

const GANGNAM: Option = { code: "11680", label: "강남구", station_count: 1062 };
const SEOCHO: Option = { code: "11650", label: "서초구", station_count: 5 };
const NAMELESS: Option = { code: "BO", label: null, station_count: 11 };

/** An address that shows both arguments it was made from. */
function hrefOf(code: string, on: boolean): string {
  return `/?code=${code}&on=${on}`;
}

beforeEach(() => {
  pendingLink.pending = false;
});

test("the list has the given name", () => {
  // GIVEN the name of what is chosen here
  // WHEN the list is drawn
  render(<OptionList label="지역" options={[GANGNAM]} selected={[]} hrefOf={hrefOf} />);

  // THEN a screen reader can tell which list it is
  expect(screen.getByRole("list", { name: "지역" })).toBeInTheDocument();
});

test("each row shows the name and the number of stations with a thousands comma", () => {
  // GIVEN one option above a thousand stations and one below
  // WHEN the list is drawn
  render(<OptionList label="지역" options={[GANGNAM, SEOCHO]} selected={[]} hrefOf={hrefOf} />);

  // THEN every row has its own name and count, in the order given
  const [first, second, ...rest] = screen.getAllByRole("listitem");
  expect(within(first!).getByText("강남구")).toBeInTheDocument();
  expect(within(first!).getByText("1,062곳")).toBeInTheDocument();
  expect(within(second!).getByText("서초구")).toBeInTheDocument();
  expect(within(second!).getByText("5곳")).toBeInTheDocument();
  expect(rest).toEqual([]);
});

test("an option without a name has no row", () => {
  // GIVEN a code the API has no name for
  // WHEN the list is drawn
  render(<OptionList label="시설" options={[NAMELESS, SEOCHO]} selected={[]} hrefOf={hrefOf} />);

  // THEN only the named option is there, and the code is not shown instead
  expect(screen.getAllByRole("listitem")).toHaveLength(1);
  expect(screen.getByRole("list")).toHaveTextContent("서초구");
  expect(screen.getByRole("list")).not.toHaveTextContent("BO");
});

test("each row links to the address made from its code and whether it is chosen", () => {
  // GIVEN two options, the second one chosen
  // WHEN the list is drawn
  render(
    <OptionList label="지역" options={[GANGNAM, SEOCHO]} selected={["11650"]} hrefOf={hrefOf} />,
  );

  // THEN the function was told false for the first and true for the second
  expect(screen.getAllByRole("link").map((link) => link.getAttribute("href"))).toEqual([
    "/?code=11680&on=false",
    "/?code=11650&on=true",
  ]);
});

test("only the chosen row is marked as current", () => {
  // GIVEN two options, the second one chosen
  // WHEN the list is drawn
  render(
    <OptionList label="지역" options={[GANGNAM, SEOCHO]} selected={["11650"]} hrefOf={hrefOf} />,
  );

  // THEN the other row does not have the attribute at all
  expect(screen.getByRole("link", { name: /서초구/ })).toHaveAttribute("aria-current", "true");
  expect(screen.getByRole("link", { name: /강남구/ })).not.toHaveAttribute("aria-current");
});

test("without options the list has no rows", () => {
  // GIVEN nothing to choose from
  // WHEN the list is drawn
  render(<OptionList label="지역" options={[]} selected={[]} hrefOf={hrefOf} />);

  // THEN it is empty
  expect(screen.queryAllByRole("listitem")).toEqual([]);
});

test.each([
  ["by default", {}],
  ["with replace={false}", { replace: false }],
])("%s the rows have the same addresses and texts", (_case, props) => {
  // GIVEN a list used as a filter or as a way in; only the history differs, which jsdom cannot show
  // WHEN the list is drawn
  render(
    <OptionList
      label="지역"
      options={[GANGNAM, SEOCHO]}
      selected={[]}
      hrefOf={hrefOf}
      {...props}
    />,
  );

  // THEN nothing on the screen depends on it
  const links = screen.getAllByRole("link");
  expect(links.map((link) => [link.getAttribute("href"), link.textContent])).toEqual([
    ["/?code=11680&on=false", "강남구1,062곳"],
    ["/?code=11650&on=false", "서초구5곳"],
  ]);
});

test.each([
  ["by default", {}, true],
  ["with topLine", { topLine: true }, true],
  ["with topLine={false}", { topLine: false }, false],
])("%s the dark line at the top is there or not", (_case, props, line) => {
  // GIVEN a list under a filter bar, or under a box of its own
  // WHEN the list is drawn
  render(<OptionList label="지역" options={[GANGNAM]} selected={[]} hrefOf={hrefOf} {...props} />);

  // THEN the line does not cut the list from the box
  const classes = Array.from(screen.getByRole("list").classList);
  expect(classes.includes("border-strong")).toBe(line);
  expect(classes.includes("border-t")).toBe(line);
});

test("every row can be dimmed by its own mark", () => {
  // GIVEN two options, one of them chosen
  // WHEN the list is drawn
  render(
    <OptionList label="지역" options={[GANGNAM, SEOCHO]} selected={["11650"]} hrefOf={hrefOf} />,
  );

  // THEN both rows have the classes that look for the mark, and nothing is marked at rest
  const links = screen.getAllByRole("link");
  expect(links).toHaveLength(2);
  for (const link of links) {
    expect(link).toHaveClass(PENDING_SELF);
    expect(link.querySelector("[data-pending]")).toBeNull();
  }
});

test("a row that waits says that the station list waits too", () => {
  // GIVEN a pressed row whose next screen has not arrived
  pendingLink.pending = true;

  // WHEN the list is drawn
  render(<OptionList label="지역" options={[GANGNAM]} selected={[]} hrefOf={hrefOf} />);

  // THEN the mark is in the row
  const marks = screen.getByRole("link").querySelectorAll("[data-pending]");
  expect(marks).toHaveLength(1);
  expect(marks[0]).toHaveAttribute("data-pending", "list");
});
