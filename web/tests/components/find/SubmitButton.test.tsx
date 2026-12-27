// @vitest-environment jsdom
import { act, fireEvent, render, screen } from "@testing-library/react";
import type { FormEvent } from "react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { SubmitButton } from "@/components/find/SubmitButton";

const form = vi.hoisted(() => ({ pending: false }));

vi.mock("react-dom", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useFormStatus: () => ({ pending: form.pending }),
}));

beforeEach(() => {
  form.pending = false;
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

/** Draws the button and returns how to start or end the wait of its form. */
function drawButton(): (pending: boolean) => void {
  const { rerender } = render(<SubmitButton compact={false} />);
  return (pending) => {
    form.pending = pending;
    rerender(<SubmitButton compact={false} />);
  };
}

function button(): HTMLElement {
  return screen.getByRole("button");
}

function icon(): Element {
  const found = button().querySelector("svg");
  if (found === null) throw new Error("the button has no icon");
  return found;
}

function wait(ms: number): void {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

describe("at rest", () => {
  test("the button sends the form and shows no sign of waiting", () => {
    // GIVEN a form nobody has sent
    // WHEN the button is drawn
    drawButton();

    // THEN it can be pressed, and is an icon with a name: the main color is left to another button
    expect(button()).toHaveAttribute("type", "submit");
    expect(button()).toHaveAccessibleName("찾기");
    expect(button()).toHaveTextContent(/^$/);
    expect(icon()).toHaveAttribute("aria-hidden", "true");
    expect(icon()).not.toHaveClass("opacity-pending");
    expect(button()).not.toHaveClass("bg-action");
    expect(button()).not.toHaveAttribute("aria-disabled");
    expect(button()).not.toHaveAttribute("data-pending");
  });

  test.each([
    ["compact", true, "size-6", "size-touch"],
    ["not compact", false, "size-touch", "size-6"],
  ])("a button that is %s has the size of its place", (_case, compact, size, other) => {
    // GIVEN the place the button is for
    // WHEN it is drawn
    render(<SubmitButton compact={compact} />);

    // THEN it has that size only
    expect(button()).toHaveClass(size);
    expect(button()).not.toHaveClass(other);
  });
});

describe("while the form waits", () => {
  test("the list is told at once, and the name stays", () => {
    // GIVEN a button at rest
    const setPending = drawButton();

    // WHEN the form is sent
    setPending(true);

    // THEN the attributes do not wait for the timer, the name and the icon do
    expect(button()).toHaveAttribute("data-pending", "list");
    expect(button()).toHaveAttribute("aria-disabled", "true");
    expect(button()).toHaveAccessibleName("찾기");
    expect(icon()).not.toHaveClass("opacity-pending");
  });

  test("the name changes and the icon is dimmed after 300 ms and not before", () => {
    // GIVEN a form that was just sent
    const setPending = drawButton();
    setPending(true);

    // WHEN one millisecond is missing
    wait(299);

    // THEN nothing has changed yet
    expect(button()).toHaveAccessibleName("찾기");
    expect(icon()).not.toHaveClass("opacity-pending");

    // WHEN it passes
    wait(1);

    // THEN the button says that it is searching, to the ear and to the eye
    expect(button()).toHaveAccessibleName("찾는 중");
    expect(icon()).toHaveClass("opacity-pending");
  });

  test("an answer within 300 ms never changes the name", () => {
    // GIVEN a form that was just sent
    const setPending = drawButton();
    setPending(true);
    wait(299);

    // WHEN the answer comes, and the time goes on
    setPending(false);
    expect(button()).toHaveAccessibleName("찾기");
    wait(1000);

    // THEN the timer of that search did not fire later
    expect(button()).toHaveAccessibleName("찾기");
    expect(icon()).not.toHaveClass("opacity-pending");
  });

  test("the end of a long wait puts everything back", () => {
    // GIVEN a button that says it is searching
    const setPending = drawButton();
    setPending(true);
    wait(300);
    expect(button()).toHaveAccessibleName("찾는 중");

    // WHEN the answer comes
    setPending(false);

    // THEN the button is as it was at first
    expect(button()).toHaveAccessibleName("찾기");
    expect(icon()).not.toHaveClass("opacity-pending");
    expect(button()).not.toHaveAttribute("aria-disabled");
    expect(button()).not.toHaveAttribute("data-pending");
  });

  test.each([
    ["a quick", 200],
    ["a slow", 300],
  ])("a search after %s one waits its own 300 ms", (_case, first) => {
    // GIVEN one search that is over
    const setPending = drawButton();
    setPending(true);
    wait(first);
    setPending(false);

    // WHEN the next one has waited a little less than the limit
    setPending(true);
    expect(button()).toHaveAccessibleName("찾기");
    wait(299);

    // THEN the time of the first one is not counted
    expect(button()).toHaveAccessibleName("찾기");
    wait(1);
    expect(button()).toHaveAccessibleName("찾는 중");
  });
});

describe("pressing the button", () => {
  /** Draws the button in a form and returns what hears of the form being sent. */
  function drawForm() {
    const onSubmit = vi.fn<(event: FormEvent) => void>((event) => event.preventDefault());
    render(
      <form onSubmit={onSubmit}>
        <SubmitButton compact={false} />
      </form>,
    );
    return onSubmit;
  }

  test("at rest it sends the form", () => {
    // GIVEN a form nobody has sent
    const onSubmit = drawForm();

    // WHEN the button is pressed
    const allowed = fireEvent.click(button());

    // THEN the click does what a submit button does
    expect(allowed).toBe(true);
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  test("while waiting it does not send the form again", () => {
    // GIVEN a form that waits for its answer
    form.pending = true;
    const onSubmit = drawForm();

    // WHEN the button is pressed
    const allowed = fireEvent.click(button());

    // THEN the click is stopped before it reaches the form
    expect(allowed).toBe(false);
    expect(onSubmit).not.toHaveBeenCalled();
  });
});
