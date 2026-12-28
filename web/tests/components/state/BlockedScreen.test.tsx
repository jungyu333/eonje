// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { SearchX } from "lucide-react";
import { expect, test } from "vitest";

import { BlockedScreen } from "@/components/state/BlockedScreen";

function renderScreen(): HTMLElement {
  return render(
    <BlockedScreen icon={SearchX} title="Nothing here" description="The address may have changed.">
      <button type="button">Try again</button>
      <a href="/somewhere">Go somewhere</a>
    </BlockedScreen>,
  ).container;
}

test("a blocked screen reads its title, its description and its ways out in this order", () => {
  // GIVEN a title, a description and two ways out
  // WHEN the screen is drawn
  const container = renderScreen();

  // THEN they follow each other, and nothing else is said
  const parts = Array.from(container.querySelectorAll("h1, p, button, a"));
  expect(parts.map((part) => part.textContent)).toEqual([
    "Nothing here",
    "The address may have changed.",
    "Try again",
    "Go somewhere",
  ]);
  expect(container.textContent).toBe(parts.map((part) => part.textContent).join(""));
});

test("the title of a blocked screen is its only heading and the main one", () => {
  // GIVEN a screen that has nothing but the message
  // WHEN it is drawn
  renderScreen();

  // THEN the title names the whole screen
  expect(screen.getAllByRole("heading")).toHaveLength(1);
  expect(screen.getByRole("heading", { level: 1, name: "Nothing here" })).toBeInTheDocument();
});

test("the icon of a blocked screen is only to be seen", () => {
  // GIVEN a screen with an icon that says the same as its title
  // WHEN it is drawn
  const container = renderScreen();

  // THEN there is one icon, and it is not read aloud
  const icons = container.querySelectorAll("svg");
  expect(icons).toHaveLength(1);
  expect(icons[0]).toHaveAttribute("aria-hidden", "true");
  expect(screen.queryByRole("img")).not.toBeInTheDocument();
});
