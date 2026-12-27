// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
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

test("the heading has the number of chargers and each kind has one line", () => {
  // GIVEN 39 chargers of two kinds
  // WHEN the section is drawn
  renderSection();

  // THEN they are counted, not listed one by one
  expect(screen.getByRole("heading", { level: 2, name: "충전기 39대" })).toBeInTheDocument();
  expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
    "급속 50kW 2대",
    "완속 7kW 37대",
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
  // GIVEN broken chargers
  // WHEN the section is drawn
  const container = renderSection({ abnormal_count });

  // THEN one line tells how many
  expect(screen.getByText(line)).toBeInTheDocument();
  expect(container.textContent!.match(/고장/g)).toHaveLength(1);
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
