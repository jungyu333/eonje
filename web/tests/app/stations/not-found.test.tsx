// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";

import StationNotFound from "@/app/stations/[id]/not-found";
import { readRecents, recordVisit } from "@/recents/store";

afterEach(() => {
  window.localStorage.clear();
  window.history.replaceState(null, "", "/");
});

test("the screen of a missing station says so and leads to the find screen", () => {
  // GIVEN an ID the API does not know
  // WHEN its screen is drawn
  const { container } = render(<StationNotFound />);

  // THEN it speaks of a station, not of a screen, and the find screen is the only way out
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("이 충전소를 찾을 수 없어요");
  expect(screen.getByText("없어졌거나 주소가 바뀌었을 수 있어요.")).toBeInTheDocument();
  const link = screen.getByRole("link", { name: "충전소 찾기" });
  expect(link).toHaveAttribute("href", "/");
  expect(Array.from(container.querySelectorAll("a, button"))).toEqual([link]);
  // No data is shown here, so no source either
  expect(screen.queryByText(/^자료:/)).not.toBeInTheDocument();
});

test("a missing station is taken out of the recent ones", () => {
  // GIVEN a visitor who opened a station from the list, and it no longer exists
  const kept = { id: "ME000001", name: "강남구청 주차장", address: null };
  recordVisit(kept);
  recordVisit({ id: "GONE0001", name: "없어진 곳", address: null });
  window.history.replaceState(null, "", "/stations/GONE0001");

  // WHEN its screen is drawn
  render(<StationNotFound />);

  // THEN nobody is led here again
  expect(readRecents()).toStrictEqual([kept]);
});
