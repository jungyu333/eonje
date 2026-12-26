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

test("a state message inside a screen draws its title as a second-level heading", () => {
  // GIVEN a screen that has a main heading of its own
  // WHEN the message is drawn as h2
  render(
    <StateMessage as="h2" title="Nothing here" description="The address may have changed.">
      <a href="/somewhere">Go somewhere</a>
    </StateMessage>,
  );

  // THEN only the level of the title changes
  expect(screen.getByRole("heading", { level: 2, name: "Nothing here" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { level: 1 })).not.toBeInTheDocument();
  expect(screen.getByText("The address may have changed.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Go somewhere" })).toHaveAttribute("href", "/somewhere");
});
