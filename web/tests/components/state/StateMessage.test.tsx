// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { StateMessage } from "@/components/state/StateMessage";

test("a state message draws its title, its description and its children", () => {
  // GIVEN a title, a description and a way out
  // WHEN the message is drawn
  render(
    <StateMessage title="Nothing here" description="The address may have changed.">
      <a href="/somewhere">Go somewhere</a>
    </StateMessage>,
  );

  // THEN each one is on the screen in its own role
  expect(screen.getByRole("heading", { name: "Nothing here" })).toBeInTheDocument();
  expect(screen.getByText("The address may have changed.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Go somewhere" })).toHaveAttribute("href", "/somewhere");
});

test("the title of a state message leaves the main heading to the screen it is in", () => {
  // GIVEN a screen that has a main heading of its own
  // WHEN the message is drawn in it
  render(
    <>
      <h1>The screen</h1>
      <StateMessage title="Nothing here" description="The address may have changed.">
        <a href="/somewhere">Go somewhere</a>
      </StateMessage>
    </>,
  );

  // THEN the title is one level below it, and there is still a single main heading
  expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent(/^Nothing here$/);
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^The screen$/);
});
