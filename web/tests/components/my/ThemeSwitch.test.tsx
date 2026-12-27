// @vitest-environment jsdom
import { act, fireEvent, render, screen } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { afterEach, expect, test, vi } from "vitest";

import { ThemeSwitch } from "@/components/my/ThemeSwitch";
import { parseThemeChoice, THEME_STORAGE_KEY } from "@/theme/theme";

const TO_DARK = "어둡게 보기";
const TO_LIGHT = "밝게 보기";

/** A device that is set to dark or light, and can be changed later. */
function device(dark: boolean) {
  const listeners = new Set<() => void>();
  const query = {
    matches: dark,
    addEventListener: (_type: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_type: string, listener: () => void) => listeners.delete(listener),
  };
  vi.stubGlobal("matchMedia", (text: string) => {
    if (text !== "(prefers-color-scheme: dark)") throw new Error(`unexpected query ${text}`);
    return query;
  });
  return {
    listeners,
    change(next: boolean) {
      query.matches = next;
      act(() => listeners.forEach((listener) => listener()));
    },
  };
}

/** The name of the only button. */
function name(): string | null {
  return screen.getByRole("button").getAttribute("aria-label");
}

function html(): HTMLElement {
  return document.documentElement;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  html().removeAttribute("data-theme");
  window.localStorage.clear();
});

test.each<[string, boolean, string | null, string]>([
  ["a light device", false, null, TO_DARK],
  ["a dark device", true, null, TO_LIGHT],
  ["dark chosen on a light device", false, "dark", TO_LIGHT],
  ["light chosen on a dark device", true, "light", TO_DARK],
  ["an unknown choice on a dark device", true, "blue", TO_LIGHT],
])("with %s the button offers the other one", (_case, dark, chosen, expected) => {
  // GIVEN the setting of the device, and what was chosen here before
  device(dark);
  if (chosen !== null) html().setAttribute("data-theme", chosen);

  // WHEN the button is drawn
  render(<ThemeSwitch />);

  // THEN it is named after what a press does, and can be seen
  expect(name()).toBe(expected);
  expect(screen.getByRole("button")).not.toHaveClass("invisible");
  expect(screen.getByRole("button").querySelector("svg")).toHaveAttribute("aria-hidden", "true");
});

test("each press changes the screen, keeps the choice and turns the button", () => {
  // GIVEN a light device
  device(false);
  render(<ThemeSwitch />);

  // WHEN the button is pressed
  fireEvent.click(screen.getByRole("button", { name: TO_DARK }));

  // THEN the screen is dark, and will be the next time
  expect(html()).toHaveAttribute("data-theme", "dark");
  expect(window.localStorage.getItem("eonje-theme")).toBe("dark");
  expect(parseThemeChoice(window.localStorage.getItem(THEME_STORAGE_KEY))).toBe("dark");
  expect(name()).toBe(TO_LIGHT);

  // WHEN it is pressed again
  fireEvent.click(screen.getByRole("button", { name: TO_LIGHT }));

  // THEN the screen is light by choice, not by the device
  expect(html()).toHaveAttribute("data-theme", "light");
  expect(window.localStorage.getItem("eonje-theme")).toBe("light");
  expect(name()).toBe(TO_DARK);
});

test("a device that changes is followed until something is chosen", () => {
  // GIVEN a light device and no choice
  const { change } = device(false);
  render(<ThemeSwitch />);

  // WHEN the device turns dark in the evening
  change(true);

  // THEN the button follows, as the colors do
  expect(name()).toBe(TO_LIGHT);

  // WHEN light is chosen and the device changes again
  fireEvent.click(screen.getByRole("button"));
  change(false);
  change(true);

  // THEN the choice stays
  expect(name()).toBe(TO_DARK);
});

test("a screen that is left does not listen to the device any more", () => {
  // GIVEN a drawn button
  const { listeners } = device(false);
  const { unmount } = render(<ThemeSwitch />);
  expect(listeners.size).toBe(1);

  // WHEN the screen is left
  unmount();

  // THEN nothing is left behind
  expect(listeners.size).toBe(0);
});

test("a browser that blocks storage still changes this screen", () => {
  // GIVEN a storage that cannot be written
  device(false);
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("Access is denied for this document.", "SecurityError");
  });
  render(<ThemeSwitch />);

  // WHEN the button is pressed; React reports what a handler throws as an error of the window
  const onError = vi.fn();
  window.addEventListener("error", onError);
  fireEvent.click(screen.getByRole("button"));
  window.removeEventListener("error", onError);

  // THEN only the memory is missing
  expect(onError).not.toHaveBeenCalled();
  expect(html()).toHaveAttribute("data-theme", "dark");
  expect(name()).toBe(TO_LIGHT);
});

test("the server keeps the place but shows no icon", () => {
  // GIVEN a server, which knows neither the device nor the choice
  // WHEN it draws the button
  const place = document.createElement("div");
  place.innerHTML = renderToString(<ThemeSwitch />);

  // THEN nothing moves later, and no wrong icon is seen for a moment
  expect(place.querySelectorAll("button")).toHaveLength(1);
  expect(place.querySelector("button")).toHaveClass("invisible", "size-touch");
});

test("there is no third choice", () => {
  // GIVEN a drawn button
  device(false);

  // WHEN the ways to choose are counted
  render(<ThemeSwitch />);

  // THEN it is one button and not a group of them
  expect(screen.getAllByRole("button")).toHaveLength(1);
  expect(screen.queryByRole("group")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "기기 설정" })).not.toBeInTheDocument();
});
