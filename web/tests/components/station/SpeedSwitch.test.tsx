// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";

import { SpeedSwitch } from "@/components/station/SpeedSwitch";

const pendingLink = vi.hoisted(() => ({ pending: false }));

vi.mock("next/link", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useLinkStatus: () => ({ pending: pendingLink.pending }),
}));

beforeEach(() => {
  pendingLink.pending = false;
});

function links(): HTMLElement[] {
  return within(screen.getByRole("navigation", { name: "충전기 종류" })).getAllByRole("link");
}

test("the switch is three addresses of the same station", () => {
  // GIVEN a station with both speeds
  // WHEN the switch is drawn
  render(<SpeedSwitch id="ME000001" speed="all" />);

  // THEN the whole station is the address without a query
  expect(links().map((link) => [link.textContent, link.getAttribute("href")])).toEqual([
    ["전체", "/stations/ME000001"],
    ["급속", "/stations/ME000001?speed=fast"],
    ["완속", "/stations/ME000001?speed=slow"],
  ]);
});

test.each([
  ["all", ["true", null, null]],
  ["fast", [null, "true", null]],
  ["slow", [null, null, "true"]],
] as const)("with %s chosen only its link is current", (speed, current) => {
  // GIVEN the speed of the address
  // WHEN the switch is drawn
  render(<SpeedSwitch id="ME000001" speed={speed} />);

  // THEN the others do not have the attribute at all
  expect(links().map((link) => link.getAttribute("aria-current"))).toEqual(current);
});

test("a pressed link says that the conclusion and the picture wait", () => {
  // GIVEN a pressed link whose answer has not arrived
  pendingLink.pending = true;

  // WHEN the switch is drawn
  render(<SpeedSwitch id="ME000001" speed="all" />);

  // THEN the mark is the one the dimmed part looks for
  for (const link of links()) {
    const marks = link.querySelectorAll("[data-pending]");
    expect(marks).toHaveLength(1);
    expect(marks[0]).toHaveAttribute("data-pending", "list");
  }
});
