// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { render } from "@testing-library/react";
import { afterEach, beforeEach, expect, test } from "vitest";

import { ForgetStation, stationIdOf } from "@/components/station/ForgetStation";
import { readRecents, recordVisit } from "@/recents/store";

const KEPT = { id: "ME000001", name: "강남구청 주차장", address: null };
const GONE = { id: "GONE0001", name: "없어진 곳", address: null };
const SLASH = { id: "A/B", name: "빗금", address: null };

beforeEach(() => {
  for (const visit of [KEPT, SLASH, GONE]) recordVisit(visit);
});

afterEach(() => {
  window.localStorage.clear();
  window.history.replaceState(null, "", "/");
});

test.each([
  ["/stations/HM000223", "HM000223"],
  ["/stations/HM000223/", "HM000223"],
  ["/stations/A%2FB", "A/B"],
  // Decoded once: this ID has a percent sign of its own
  ["/stations/A%252FB", "A%2FB"],
  // Cannot be decoded: it is taken as the text it is
  ["/stations/%E0%A4%A", "%E0%A4%A"],
  ["/", null],
  ["/my", null],
  ["/stations", null],
  ["/stations/", null],
  ["/stations/a/b", null],
  ["/my/stations/a", null],
])("the station of %s is %s", (pathname, id) => {
  // GIVEN the path of the address bar
  // WHEN the ID is read from it
  // THEN it is the ID the API was asked for, or none
  expect(stationIdOf(pathname)).toBe(id);
});

test.each([
  ["/stations/GONE0001", [SLASH, KEPT]],
  ["/stations/A%2FB", [GONE, KEPT]],
  ["/stations/OTHER", [GONE, SLASH, KEPT]],
  ["/my", [GONE, SLASH, KEPT]],
])("on %s only the station of the address is forgotten", (pathname, left) => {
  // GIVEN three stored stations and the address of the screen
  window.history.replaceState(null, "", pathname);

  // WHEN the screen is opened
  const { container } = render(<ForgetStation />);

  // THEN the others stay, and nothing is drawn
  expect(readRecents()).toStrictEqual(left);
  expect(container).toBeEmptyDOMElement();
});

test("the address is not read through Next", () => {
  // GIVEN the source; its hook inside a not-found screen made the dev server load the page endlessly
  const source = readFileSync(resolve("src/components/station/ForgetStation.tsx"), "utf8");

  // WHEN its imports are looked at
  const imports = Array.from(source.matchAll(/from\s+["']([^"']+)["']/g), (match) => match[1]);

  // THEN that hook cannot come back unnoticed
  expect(imports).toContain("react");
  expect(imports).not.toContain("next/navigation");
});
