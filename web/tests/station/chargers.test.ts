import { describe, expect, test } from "vitest";

import type { components } from "@/api/schema";
import {
  type ChargerGroup,
  chargerGroups,
  countLabel,
  groupLabel,
  outputLabel,
} from "@/station/chargers";

type Charger = components["schemas"]["Charger"];
type StatusGroup = components["schemas"]["StatusGroup"];

/** One charger; `status` is the group of its last report, or null when there was none. */
function charger(
  speed: Charger["speed"],
  output_kw: number | null,
  status: StatusGroup | null = "available",
): Charger {
  return {
    id: "ME00000101",
    connector: { code: "04", label: "DC콤보" },
    output_kw,
    speed,
    charging_method: null,
    floor: { type: null, number: null },
    status:
      status === null
        ? null
        : { code: "2", label: null, group: status, observed_at: "2026-12-28T12:00:00+09:00" },
  };
}

describe("chargerGroups", () => {
  test("chargers of the same speed and output are one group", () => {
    // GIVEN chargers that share both, and ones that share only one of them, not next to each other
    const chargers = [
      charger("slow", 7),
      charger("fast", 50),
      charger("slow", 7),
      charger("slow", 50),
      charger("slow", 7),
    ];

    // WHEN they are grouped
    // THEN each pair of speed and output has one group with its count
    expect(chargerGroups(chargers)).toStrictEqual([
      { speed: "fast", outputKw: 50, count: 1, abnormal: 0 },
      { speed: "slow", outputKw: 50, count: 1, abnormal: 0 },
      { speed: "slow", outputKw: 7, count: 3, abnormal: 0 },
    ]);
  });

  test("the order is fast, slow, unknown, and the larger output first", () => {
    // GIVEN every kind of charger, in the opposite order
    const chargers = [
      charger(null, null),
      charger(null, 7),
      charger("slow", null),
      charger("slow", 7),
      charger("slow", 11),
      charger("fast", null),
      charger("fast", 50),
      charger("fast", 200),
    ];

    // WHEN they are grouped
    const order = chargerGroups(chargers).map((group) => [group.speed, group.outputKw]);

    // THEN within a speed the unknown output comes last
    expect(order).toStrictEqual([
      ["fast", 200],
      ["fast", 50],
      ["fast", null],
      ["slow", 11],
      ["slow", 7],
      ["slow", null],
      [null, 7],
      [null, null],
    ]);
  });

  test("only the chargers that seem broken count as abnormal", () => {
    // GIVEN one charger of each status group, one without a status, and a broken one of another kind
    const chargers = [
      charger("slow", 7, "available"),
      charger("slow", 7, "occupied"),
      charger("slow", 7, "unknown"),
      charger("slow", 7, null),
      charger("slow", 7, "abnormal"),
      charger("slow", 7, "abnormal"),
      charger("fast", 50, "abnormal"),
    ];

    // WHEN they are grouped
    // THEN a charger nobody has heard of is not called broken, and each group counts its own
    expect(chargerGroups(chargers)).toStrictEqual([
      { speed: "fast", outputKw: 50, count: 1, abnormal: 1 },
      { speed: "slow", outputKw: 7, count: 6, abnormal: 2 },
    ]);
  });

  test("no chargers make no groups", () => {
    // GIVEN an empty list
    // WHEN it is grouped
    // THEN there is nothing to draw
    expect(chargerGroups([])).toStrictEqual([]);
  });
});

describe("groupLabel", () => {
  test.each<[Pick<ChargerGroup, "speed" | "outputKw" | "count">, string]>([
    [{ speed: "slow", outputKw: 7, count: 8 }, "완속 7kW 8대"],
    [{ speed: "fast", outputKw: 100, count: 2 }, "급속 100kW 2대"],
    [{ speed: null, outputKw: 7, count: 2 }, "충전기 7kW 2대"],
    [{ speed: "fast", outputKw: null, count: 2 }, "급속 2대"],
    [{ speed: null, outputKw: null, count: 1 }, "충전기 1대"],
    [{ speed: "slow", outputKw: 3.5, count: 1 }, "완속 3.5kW 1대"],
    [{ speed: "slow", outputKw: 7.04, count: 1 }, "완속 7kW 1대"],
  ])("%o reads as %s", (group, label) => {
    // GIVEN a group, whatever is known about it
    // WHEN its line is made
    // THEN what is not known is left out without a gap, and the output has one decimal at most
    expect(groupLabel({ ...group, abnormal: 0 })).toBe(label);
  });
});

describe("outputLabel", () => {
  test.each<[string, number | null, number | null, string | null]>([
    ["equal ends", 7, 7, "7kW"],
    ["different ends", 50, 200, "50~200kW"],
    ["only the smallest known", 7, null, "7kW"],
    ["only the largest known", null, 200, "200kW"],
    ["nothing known", null, null, null],
    ["ends that are written alike", 7, 7.04, "7kW"],
    ["ends that differ in the written decimal", 7, 7.06, "7~7.1kW"],
  ])("with %s", (_case, min, max, label) => {
    // GIVEN the smallest and the largest output of a station
    // WHEN the label is made
    // THEN a range is written only when there is one
    expect(outputLabel({ min, max })).toBe(label);
  });
});

describe("countLabel", () => {
  test.each([
    [{ total: 39, fast: 2, slow: 37 }, "급속 2대, 완속 37대"],
    [{ total: 2, fast: 2, slow: 0 }, "급속 2대"],
    [{ total: 8, fast: 0, slow: 8 }, "완속 8대"],
    [{ total: 4, fast: 0, slow: 0 }, "충전기 4대"],
    [{ total: 5, fast: 2, slow: 0 }, "급속 2대, 그 밖 3대"],
    [{ total: 10, fast: 2, slow: 5 }, "급속 2대, 완속 5대, 그 밖 3대"],
  ])("%o reads as %s", (count, label) => {
    // GIVEN how many chargers of each speed there are
    // WHEN the count is written
    // THEN no charger is lost: those of unknown speed are the rest, or all there is to say
    expect(countLabel(count)).toBe(label);
  });
});
