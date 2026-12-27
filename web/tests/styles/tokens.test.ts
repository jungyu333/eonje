import { readFileSync } from "node:fs";

import { expect, test } from "vitest";

import { PENDING_DELAY_MS } from "@/components/ui/pending";
import { THEME_ATTRIBUTE } from "@/theme/theme";

const css = readFileSync(new URL("../../src/styles/tokens.css", import.meta.url), "utf8").replace(
  /\/\*[\s\S]*?\*\//g,
  "",
);

/**
 * The declarations of one block of tokens.css, as name -> value. `path` is the headers that lead to it,
 * outermost first. Throws when the block is missing or empty, so that no test passes by comparing nothing.
 */
function declarationsOf(...path: string[]): Record<string, string> {
  let start = 0;
  for (const header of path) {
    const at = css.indexOf(`${header} {`, start);
    if (at === -1) throw new Error(`tokens.css has no block ${path.join(" > ")}`);
    start = at + header.length + 2;
  }
  const lines = css
    .slice(start, css.indexOf("}", start))
    .split(";")
    .map((line) => line.trim())
    .filter((line) => line !== "");
  if (lines.length === 0) throw new Error(`tokens.css has an empty block ${path.join(" > ")}`);
  return Object.fromEntries(
    lines.map((line) => {
      const colon = line.indexOf(":");
      return [line.slice(0, colon).trim(), line.slice(colon + 1).trim()];
    }),
  );
}

const light = () => declarationsOf(":root");
const darkByChoice = () => declarationsOf(`:root[${THEME_ATTRIBUTE}="dark"]`);
const darkByDevice = () =>
  declarationsOf("@media (prefers-color-scheme: dark)", `:root:not([${THEME_ATTRIBUTE}])`);

test("the dark screen is the same whether the user or the device chose it", () => {
  // GIVEN the dark values for a user who chose dark
  const chosen = darkByChoice();

  // WHEN they are compared with the ones for a dark device and no choice
  const followed = darkByDevice();

  // THEN both have the same names with the same values
  expect(followed).toEqual(chosen);
});

test("every dark variable also has a light value", () => {
  // GIVEN the names the light screen defines
  const lightNames = new Set(Object.keys(light()));

  // WHEN the dark names are looked up among them
  const missing = Object.keys(darkByChoice()).filter((name) => !lightNames.has(name));

  // THEN none is missing: a name only the dark screen has would be empty on the light one
  expect(missing).toEqual([]);
});

test("the styles and the timer wait equally long before they show that something waits", () => {
  // GIVEN the delay of the styles
  const delay = light()["--delay-pending"];

  // WHEN it is compared with the one the search button counts by itself
  // THEN the list is dimmed at the moment the word on the button changes
  expect(delay).toBe(`${PENDING_DELAY_MS}ms`);
});

test.each(["--delay-pending", "--opacity-pending"])("%s is defined once", (name) => {
  // GIVEN the whole of tokens.css without its comments
  // WHEN the definitions of the name are counted
  const definitions = css.match(new RegExp(`${name}\\s*:`, "g")) ?? [];

  // THEN the dark screen does not have a value of its own
  expect(definitions).toHaveLength(1);
});
