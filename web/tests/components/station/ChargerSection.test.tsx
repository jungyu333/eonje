// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { ChargerSection } from "@/components/station/ChargerSection";

import { charger, type Detail, detailWith } from "../../station/detail";

const CHARGERS = [
  charger("01", "fast", 50),
  charger("02", "fast", 50),
  ...Array.from({ length: 37 }, (_, index) => charger(`s${index}`, "slow", 7)),
];

function renderSection(fields: Partial<Detail> = {}): HTMLElement {
  return render(
    <ChargerSection
      detail={detailWith({
        charger_count: { total: 39, fast: 2, slow: 37 },
        chargers: CHARGERS,
        ...fields,
      })}
    />,
  ).container;
}

/** The parts of each line, in the order they are read. */
function lines(): (string | null)[][] {
  return screen.getAllByRole("listitem").map((item) =>
    Array.from(item.querySelectorAll("b, span"))
      .filter((part) => part.childElementCount === 0)
      .map((part) => part.textContent),
  );
}

test("the heading has the number of chargers and each kind has one line", () => {
  // GIVEN 39 chargers of two kinds
  // WHEN the section is drawn
  renderSection();

  // THEN they are counted, not listed one by one
  expect(screen.getByRole("heading", { level: 2, name: "충전기 39대" })).toBeInTheDocument();
  expect(lines()).toEqual([
    ["급속", "50kW", "2대"],
    ["완속", "7kW", "37대"],
  ]);
});

test("the kind is what stands out in a line", () => {
  // GIVEN 39 chargers of two kinds
  // WHEN the section is drawn
  renderSection();

  // THEN only the kind is bold, and no rule is drawn between the lines
  const items = screen.getAllByRole("listitem");
  expect(items.map((item) => item.querySelector("b")?.textContent)).toEqual(["급속", "완속"]);
  for (const item of items) {
    expect(within(item).getByText(/대$/)).not.toHaveClass("font-bold");
    expect(Array.from(item.classList).filter((name) => name.startsWith("border"))).toEqual([]);
  }
});

test("an unknown output is left out, and an unknown speed is a charger", () => {
  // GIVEN a fast charger without an output and one about which nothing is known
  // WHEN the section is drawn
  renderSection({
    charger_count: { total: 2, fast: 1, slow: 0 },
    chargers: [charger("01", "fast", null), charger("02", null, null)],
  });

  // THEN no line has an empty part
  expect(lines()).toEqual([
    ["급속", "1대"],
    ["충전기", "1대"],
  ]);
});

test("the icons of the lines are not read aloud", () => {
  // GIVEN two kinds of chargers, some of them broken
  // WHEN the section is drawn
  const container = renderSection({ abnormal_count: 2 });

  // THEN each of the three lines has one, next to words that say the same
  const icons = Array.from(container.querySelectorAll("svg"));
  expect(icons).toHaveLength(3);
  expect(icons.every((icon) => icon.getAttribute("aria-hidden") === "true")).toBe(true);
});

test("without a broken charger nothing is said about faults", () => {
  // GIVEN chargers that all work
  // WHEN the section is drawn
  const container = renderSection({ abnormal_count: 0 });

  // THEN there is no line for it
  expect(container).not.toHaveTextContent("고장");
});

test.each([
  ["some", 2, "2대는 고장이에요"],
  ["all but one", 38, "38대는 고장이에요"],
  ["all", 39, "모두 고장이에요"],
  ["more than there are", 40, "모두 고장이에요"],
])("with %s of them broken the line says so", (_case, abnormal_count, line) => {
  // GIVEN broken chargers at a station that was used within the period: its conclusion tells the
  // pattern and says nothing about faults
  // WHEN the section is drawn
  const container = renderSection({ abnormal_count, out_of_service: false });

  // THEN one line tells how many
  expect(screen.getByText(line)).toBeInTheDocument();
  expect(container.textContent!.match(/고장/g)).toHaveLength(1);
});

test("a dead station has its chargers and no line about faults", () => {
  // GIVEN a station whose conclusion already says that every charger is broken
  // WHEN the section is drawn
  const container = renderSection({ abnormal_count: 39, out_of_service: true });

  // THEN it is not said again, and the chargers are still counted by kind
  expect(container).not.toHaveTextContent("고장");
  expect(screen.getByRole("heading", { level: 2, name: "충전기 39대" })).toBeInTheDocument();
  expect(lines()).toEqual([
    ["급속", "50kW", "2대"],
    ["완속", "7kW", "37대"],
  ]);
  // Nothing of the line is left behind either: the warning's icon would be a third one
  expect(container.querySelectorAll("svg")).toHaveLength(2);
});

test("a station without chargers has no section", () => {
  // GIVEN a station whose chargers are all gone
  // WHEN the section is drawn
  const container = renderSection({
    charger_count: { total: 0, fast: 0, slow: 0 },
    chargers: [],
  });

  // THEN there is no heading over nothing
  expect(container).toBeEmptyDOMElement();
});
