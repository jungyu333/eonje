import { constants, createContext, runInContext } from "node:vm";

import { expect, test } from "vitest";

import { parseThemeChoice, THEME_ATTRIBUTE, THEME_SCRIPT, THEME_STORAGE_KEY } from "@/theme/theme";

/** Text that is not a choice of light or dark, "system" included: it is never stored. */
const UNKNOWN_VALUES = ["system", "", "DARK", " dark", "blue"];

/**
 * Runs the script as the browser does before the bundle: nothing but `localStorage` and `document` exists.
 * Returns the attributes it put on <html>.
 */
function attributesAfterScript(openStorage: () => Pick<Storage, "getItem">) {
  const attributes: Record<string, string> = {};
  // An ordinary global object: with a contextified one, vm hides what the getter below throws
  const browser = createContext(constants.DONT_CONTEXTIFY);
  Object.defineProperties(browser, {
    // A getter, because a browser that blocks storage throws on reading `localStorage` itself
    localStorage: { get: openStorage },
    document: {
      value: {
        documentElement: {
          setAttribute(name: string, value: string) {
            attributes[name] = value;
          },
        },
      },
    },
  });
  runInContext(THEME_SCRIPT, browser);
  return attributes;
}

/** A storage that has the value under the theme key and nothing under any other. */
function storageHolding(stored: string | null) {
  return { getItem: (key: string) => (key === THEME_STORAGE_KEY ? stored : null) };
}

test.each(["light", "dark"])("a stored %j is read as that choice", (stored) => {
  // GIVEN a choice the user made before
  // WHEN it is read
  const choice = parseThemeChoice(stored);

  // THEN it is the same choice
  expect(choice).toBe(stored);
});

test("nothing stored is read as following the device", () => {
  // GIVEN a user who never chose
  // WHEN the missing value is read
  const choice = parseThemeChoice(null);

  // THEN the device setting decides
  expect(choice).toBe("system");
});

test.each(UNKNOWN_VALUES)("an unknown stored %j is read as following the device", (stored) => {
  // GIVEN text that is neither light nor dark
  // WHEN it is read
  const choice = parseThemeChoice(stored);

  // THEN the device setting decides
  expect(choice).toBe("system");
});

test.each(["light", "dark"])("the script puts a stored %j on the html element", (stored) => {
  // GIVEN a browser that kept the choice
  const storage = storageHolding(stored);

  // WHEN the script runs before the first paint
  const attributes = attributesAfterScript(() => storage);

  // THEN the attribute the stylesheet looks for has that value
  expect(attributes).toEqual({ [THEME_ATTRIBUTE]: stored });
});

test("the script leaves the html element alone when nothing is stored", () => {
  // GIVEN a browser with no choice
  const storage = storageHolding(null);

  // WHEN the script runs
  const attributes = attributesAfterScript(() => storage);

  // THEN there is no attribute, so the stylesheet follows the device
  expect(attributes).toEqual({});
});

test.each(UNKNOWN_VALUES)(
  "the script leaves the html element alone for an unknown stored %j",
  (stored) => {
    // GIVEN a browser that holds text that is neither light nor dark
    const storage = storageHolding(stored);

    // WHEN the script runs
    const attributes = attributesAfterScript(() => storage);

    // THEN there is no attribute, so the stylesheet follows the device
    expect(attributes).toEqual({});
  },
);

test("the script does not fail when the browser blocks storage", () => {
  // GIVEN a browser that throws as soon as `localStorage` is read
  const blocked = () => {
    throw new DOMException("Access is denied for this document.", "SecurityError");
  };

  // WHEN the script runs
  const attributes = attributesAfterScript(blocked);

  // THEN it ends quietly without an attribute
  expect(attributes).toEqual({});
});

test.each([null, "light", "dark", ...UNKNOWN_VALUES])(
  "the script and parseThemeChoice agree on a stored %j",
  (stored) => {
    // GIVEN the choice the bundle reads from the stored value
    const choice = parseThemeChoice(stored);

    // WHEN the script reads the same value
    const attributes = attributesAfterScript(() => storageHolding(stored));

    // THEN the html element has that choice, or no attribute when the device decides
    expect(attributes).toEqual(choice === "system" ? {} : { [THEME_ATTRIBUTE]: choice });
  },
);
