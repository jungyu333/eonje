// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import NotFound from "@/app/not-found";

test("the not-found screen says that there is no such screen and why that may be", () => {
  // GIVEN an address that does not exist
  // WHEN its screen is drawn
  render(<NotFound />);

  // THEN the main heading says so, and the line below it guesses at the reason
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^찾는 화면이 없어요$/);
  expect(screen.getByText("주소가 바뀌었거나 잘못 들어왔을 수 있어요.")).toBeInTheDocument();
});

test("the only way out of the not-found screen is a link to the first page", () => {
  // GIVEN an address that does not exist
  // WHEN its screen is drawn
  const { container } = render(<NotFound />);

  // THEN it leads to /, and nothing offers to load again what is not there
  const link = screen.getByRole("link", { name: "충전소 찾기" });
  expect(link).toHaveAttribute("href", "/");
  expect(Array.from(container.querySelectorAll("a, button"))).toEqual([link]);
});
