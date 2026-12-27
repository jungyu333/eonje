// @vitest-environment jsdom
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { ShareButton, TOAST_MS } from "@/components/station/ShareButton";

const COPIED = "주소를 복사했어요";

/** Gives the browser one of the two ways to share; jsdom has neither. */
function give(name: "share" | "clipboard", value: unknown) {
  Object.defineProperty(navigator, name, { configurable: true, value });
}

function giveClipboard(writeText = vi.fn<(text: string) => Promise<void>>(async () => {})) {
  give("clipboard", { writeText });
  return writeText;
}

function button(): HTMLElement {
  return screen.getByRole("button", { name: "공유" });
}

/** Presses the button and waits for what follows. An error that escapes fails the whole run. */
async function press() {
  await act(async () => {
    fireEvent.click(button());
  });
}

function wait(ms: number) {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  window.history.replaceState(null, "", "/stations/ME000001?speed=fast");
});

afterEach(() => {
  vi.useRealTimers();
  Reflect.deleteProperty(navigator, "share");
  Reflect.deleteProperty(navigator, "clipboard");
  window.history.replaceState(null, "", "/");
});

test("the button is an icon with a name", () => {
  // GIVEN the station screen
  // WHEN the button is drawn
  render(<ShareButton title="강남구청 주차장" />);

  // THEN the name is only to be heard
  expect(button()).toHaveAttribute("type", "button");
  expect(button()).toHaveTextContent(/^$/);
  expect(button().querySelector("svg")).toHaveAttribute("aria-hidden", "true");
});

test("the place of the toast is there before anything is pressed", () => {
  // GIVEN a screen reader, which hears only what changes inside a place it knows
  // WHEN the button is drawn
  render(<ShareButton title="강남구청 주차장" />);

  // THEN the place exists and is empty
  expect(screen.getByRole("status")).toBeEmptyDOMElement();
});

describe("a browser with a share dialog", () => {
  test("gets the name and the address, and the clipboard is left alone", async () => {
    // GIVEN a phone, which can copy too
    const share = vi.fn<(data: ShareData) => Promise<void>>(async () => {});
    give("share", share);
    const writeText = giveClipboard();
    render(<ShareButton title="강남구청 주차장" />);

    // WHEN the button is pressed
    await press();

    // THEN the address is the one on the screen, with the chosen speed
    expect(share.mock.calls).toEqual([[{ title: "강남구청 주차장", url: window.location.href }]]);
    expect(share.mock.calls[0]![0].url).toMatch(/\/stations\/ME000001\?speed=fast$/);
    expect(writeText).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });

  test("a closed dialog is not a failure", async () => {
    // GIVEN a visitor who closes the dialog
    give("share", async () => {
      throw new DOMException("Share canceled", "AbortError");
    });
    const writeText = giveClipboard();
    render(<ShareButton title="강남구청 주차장" />);

    // WHEN the button is pressed
    await press();

    // THEN nothing is copied behind their back and nothing is said
    expect(writeText).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });
});

describe("a browser without a share dialog", () => {
  test("the address is copied, and the toast says so for two seconds", async () => {
    // GIVEN a browser that can only copy
    const writeText = giveClipboard();
    render(<ShareButton title="강남구청 주차장" />);

    // WHEN the button is pressed
    await press();

    // THEN the toast is in the place that is read aloud
    expect(writeText.mock.calls).toEqual([[window.location.href]]);
    expect(screen.getByRole("status")).toHaveTextContent(COPIED);

    // WHEN almost all of its time has passed
    wait(TOAST_MS - 1);

    // THEN it is still there
    expect(TOAST_MS).toBe(2000);
    expect(screen.getByRole("status")).toHaveTextContent(COPIED);

    // WHEN the rest has passed
    wait(1);

    // THEN it is gone and its place stays
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });

  test("a press while the toast is shown gives it its full time again", async () => {
    // GIVEN a toast that is about to go
    const writeText = giveClipboard();
    render(<ShareButton title="강남구청 주차장" />);
    await press();
    wait(1900);

    // WHEN the button is pressed again, and the time of the first press runs out
    await press();
    wait(1900);

    // THEN the second press is answered as long as the first
    expect(writeText).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("status")).toHaveTextContent(COPIED);

    // WHEN the time of the second press runs out
    wait(100);

    // THEN it is gone
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });

  test("the toast comes again for a later press", async () => {
    // GIVEN an address that was copied a while ago
    const writeText = giveClipboard();
    render(<ShareButton title="강남구청 주차장" />);
    await press();
    wait(TOAST_MS);

    // WHEN the button is pressed again
    await press();

    // THEN it is copied and said again
    expect(writeText).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("status")).toHaveTextContent(COPIED);
  });

  test.each<[string, () => void]>([
    [
      "refuses to copy",
      () =>
        giveClipboard(
          vi.fn(async () => {
            throw new DOMException("Write permission denied.", "NotAllowedError");
          }),
        ),
    ],
    // An old browser, or a page that is not served over https
    ["has no clipboard", () => {}],
  ])("one that %s does not say that it copied", async (_case, prepare) => {
    // GIVEN a browser that cannot do either
    prepare();
    render(<ShareButton title="강남구청 주차장" />);

    // WHEN the button is pressed
    await press();

    // THEN nothing false is said
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });
});
