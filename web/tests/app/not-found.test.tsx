// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import NotFound from "@/app/not-found";

test("the not-found screen says in its heading that there is no such screen", () => {
  // GIVEN an address that does not exist
  // WHEN its screen is drawn
  render(<NotFound />);

  // THEN the main heading says so
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^찾는 화면이 없어요$/);
});

test("the not-found screen links to the first page", () => {
  // GIVEN an address that does not exist
  // WHEN its screen is drawn
  render(<NotFound />);

  // THEN the way out is a link to /
  expect(screen.getByRole("link", { name: "충전소 찾기" })).toHaveAttribute("href", "/");
});
