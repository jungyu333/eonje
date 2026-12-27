// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";

import { RecentRows } from "@/components/my/RecentRows";
import { PENDING_SELF } from "@/components/ui/pending";

const pendingLink = vi.hoisted(() => ({ pending: false }));

vi.mock("next/link", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useLinkStatus: () => ({ pending: pendingLink.pending }),
}));

beforeEach(() => {
  pendingLink.pending = false;
});

test("each station is one link, in the given order", () => {
  // GIVEN stations, one of them with an ID that has a slash
  // WHEN the rows are drawn
  render(
    <RecentRows
      recents={[
        { id: "ME000002", name: "나중", address: null },
        { id: "A/B", name: "먼저", address: null },
      ]}
    />,
  );

  // THEN the slash does not become a part of the path
  expect(
    screen.getAllByRole("link").map((link) => [link.textContent, link.getAttribute("href")]),
  ).toEqual([
    ["나중", "/stations/ME000002"],
    ["먼저", "/stations/A%2FB"],
  ]);
});

test("a row has the name, the address and an icon that is not read aloud", () => {
  // GIVEN a station about which both are known
  // WHEN its row is drawn
  render(
    <RecentRows recents={[{ id: "ME000001", name: "강남구청 주차장", address: "학동로 426" }]} />,
  );

  // THEN the name is what stands out
  const link = screen.getByRole("link");
  expect(within(link).getByText("강남구청 주차장")).toHaveClass("font-bold");
  expect(within(link).getByText("학동로 426")).not.toHaveClass("font-bold");
  expect(link.querySelectorAll("svg")).toHaveLength(1);
  expect(link.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
});

test("what is not known leaves no gap", () => {
  // GIVEN a station without a name and an address
  // WHEN its row is drawn
  render(<RecentRows recents={[{ id: "ME000001", name: null, address: null }]} />);

  // THEN it can still be opened, and there is no empty line
  const name = screen.getByText("이름 없는 충전소");
  expect(screen.getByRole("link")).toHaveAttribute("href", "/stations/ME000001");
  expect(name.nextElementSibling).toBeNull();
});

test("a pressed row is dimmed by its own mark", () => {
  // GIVEN a pressed row whose station has not arrived
  pendingLink.pending = true;

  // WHEN it is drawn
  render(<RecentRows recents={[{ id: "ME000001", name: "강남", address: null }]} />);

  // THEN the row looks for the mark that is in it, and no list is told to wait
  const link = screen.getByRole("link");
  expect(link).toHaveClass(PENDING_SELF);
  const marks = link.querySelectorAll("[data-pending]");
  expect(marks).toHaveLength(1);
  expect(marks[0]).not.toHaveAttribute("data-pending", "list");
});
