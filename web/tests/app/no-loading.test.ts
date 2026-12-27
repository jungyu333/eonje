import { readdirSync } from "node:fs";
import { basename } from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test } from "vitest";

const APP = fileURLToPath(new URL("../../src/app", import.meta.url));

test("no screen is wrapped by a loading file", () => {
  // GIVEN every file under src/app, at any depth
  const files = readdirSync(APP, { recursive: true, encoding: "utf8" });
  expect(files).toContain("page.tsx");

  // WHEN the ones Next would send before the screen are looked for
  const loading = files.filter((file) => /^loading\.(tsx|ts|jsx|js)$/.test(basename(file)));

  // THEN there is none: a fallback sent first makes the answer 200 even when the screen is not found
  expect(loading).toEqual([]);
});
