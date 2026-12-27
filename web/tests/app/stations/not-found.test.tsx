// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import StationNotFound from "@/app/stations/[id]/not-found";

test("the screen of a missing station says so and leads to the find screen", () => {
  // GIVEN an ID the API does not know
  // WHEN its screen is drawn
  render(<StationNotFound />);

  // THEN it speaks of a station, not of a screen, and has a way out
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("이 충전소를 찾을 수 없어요");
  expect(screen.getByRole("link", { name: "충전소 찾기" })).toHaveAttribute("href", "/");
});
