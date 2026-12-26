// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { StateMessage } from "@/components/state/StateMessage";

test("a state message draws its title as the main heading, its description and its children", () => {
  // GIVEN a title, a description and a way out
  // WHEN the message is drawn
  render(
    <StateMessage title="Nothing here" description="The address may have changed.">
      <a href="/somewhere">Go somewhere</a>
    </StateMessage>,
  );

  // THEN each one is on the screen in its own role
  expect(screen.getByRole("heading", { level: 1, name: "Nothing here" })).toBeInTheDocument();
  expect(screen.getByText("The address may have changed.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Go somewhere" })).toHaveAttribute("href", "/somewhere");
});
