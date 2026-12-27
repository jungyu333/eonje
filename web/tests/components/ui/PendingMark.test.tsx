// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";

import { PendingMark } from "@/components/ui/PendingMark";

const link = vi.hoisted(() => ({ pending: false }));

vi.mock("next/link", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useLinkStatus: () => ({ pending: link.pending }),
}));

beforeEach(() => {
  link.pending = false;
});

test("a link that is not waiting has no mark", () => {
  // GIVEN a link nobody has pressed
  // WHEN the mark is drawn
  const { container } = render(<PendingMark />);

  // THEN there is nothing for the styles to find
  expect(container).toBeEmptyDOMElement();
});

test.each([
  ["by default only the link itself waits", {}, "self"],
  ["with the scope list the station list waits", { scope: "list" as const }, "list"],
])("%s", (_case, props, scope) => {
  // GIVEN a link whose next screen has not arrived
  link.pending = true;

  // WHEN the mark is drawn
  const { container } = render(<PendingMark {...props} />);

  // THEN one element that is never seen says what is waiting
  expect(container.childNodes).toHaveLength(1);
  expect(container.firstElementChild).toHaveAttribute("data-pending", scope);
  expect(container.firstElementChild).toHaveAttribute("hidden");
  expect(container).toHaveTextContent("");
});
