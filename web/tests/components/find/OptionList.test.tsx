// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { type Option, OptionList } from "@/components/find/OptionList";

const GANGNAM: Option = { code: "11680", label: "강남구", station_count: 1062 };
const SEOCHO: Option = { code: "11650", label: "서초구", station_count: 5 };
const NAMELESS: Option = { code: "BO", label: null, station_count: 11 };

/** An address that shows both arguments it was made from. */
function hrefOf(code: string, on: boolean): string {
  return `/?code=${code}&on=${on}`;
}

/** jsdom cannot open another page; stop the click after the component has seen it. */
function stopNavigation(event: Event): void {
  event.preventDefault();
}

beforeEach(() => {
  window.addEventListener("click", stopNavigation);
});

afterEach(() => {
  window.removeEventListener("click", stopNavigation);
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

test("pressing a row calls onPick once", () => {
  // GIVEN a list that tells when a row is pressed
  const onPick = vi.fn<() => void>();
  render(
    <OptionList label="지역" options={[GANGNAM]} selected={[]} hrefOf={hrefOf} onPick={onPick} />,
  );

  // WHEN the row is pressed
  fireEvent.click(screen.getByRole("link"));

  // THEN the screen hears of it
  expect(onPick).toHaveBeenCalledTimes(1);
});

test("pressing a row without onPick raises no error", () => {
  // GIVEN a list nobody listens to; React reports an error in a click handler to the window
  const onError = vi.fn<(event: ErrorEvent) => void>();
  window.addEventListener("error", onError);
  render(<OptionList label="지역" options={[GANGNAM]} selected={[]} hrefOf={hrefOf} />);

  // WHEN the row is pressed
  fireEvent.click(screen.getByRole("link"));
  window.removeEventListener("error", onError);

  // THEN nothing was reported
  expect(onError).not.toHaveBeenCalled();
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
