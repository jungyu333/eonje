// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import Loading from "@/app/loading";

test("the loading screen is announced as a status named loading", () => {
  // GIVEN a screen whose content has not arrived
  // WHEN its placeholder is drawn
  render(<Loading />);

  // THEN screen readers get a status with a name, since the placeholder has no text
  expect(screen.getByRole("status", { name: "불러오는 중" })).toBeInTheDocument();
});
