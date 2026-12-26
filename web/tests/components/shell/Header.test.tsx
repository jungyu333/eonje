// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import { usePathname } from "next/navigation";
import { expect, test, vi } from "vitest";

import { Header } from "@/components/shell/Header";

vi.mock("next/navigation", () => ({ usePathname: vi.fn<() => string>() }));

test("the service name in the header leads to the first page", () => {
  // GIVEN a visitor on another page
  vi.mocked(usePathname).mockReturnValue("/my");

  // WHEN the header is drawn
  render(<Header />);

  // THEN the name is a link to /, and the logo adds nothing to what is read out
  expect(screen.getByRole("link", { name: "언제충전" })).toHaveAttribute("href", "/");
});

test("the header menu links to find and my stations", () => {
  // GIVEN a visitor on the first page
  vi.mocked(usePathname).mockReturnValue("/");

  // WHEN the header is drawn
  render(<Header />);

  // THEN the menu has the two links in order
  const links = within(screen.getByRole("navigation", { name: "메뉴" })).getAllByRole("link");
  expect(links.map((link) => [link.textContent, link.getAttribute("href")])).toEqual([
    ["찾기", "/"],
    ["내 충전소", "/my"],
  ]);
});

test.each([
  ["/", "찾기"],
  ["/stations/ME000001", "찾기"],
  ["/my", "내 충전소"],
])("on %s the header marks only %s as the current page", (pathname, label) => {
  // GIVEN a visitor on that address
  vi.mocked(usePathname).mockReturnValue(pathname);

  // WHEN the header is drawn
  render(<Header />);

  // THEN one link in the whole header is current, and it is that menu
  const current = screen.getAllByRole("link", { current: "page" });
  expect(current.map((link) => link.textContent)).toEqual([label]);
});

test("the header marks nothing as current on an address outside the menus", () => {
  // GIVEN a visitor on an address that does not exist
  vi.mocked(usePathname).mockReturnValue("/no-such-page");

  // WHEN the header is drawn
  render(<Header />);

  // THEN no link has the attribute, not even with the value "false"
  for (const link of screen.getAllByRole("link")) {
    expect(link).not.toHaveAttribute("aria-current");
  }
});
