import { describe, expect, test } from "vitest";

import {
  parseRecents,
  type Recent,
  RECENTS_MAX,
  RECENTS_ON_HOME,
  withoutStation,
  withVisit,
} from "@/recents/recents";

function recent(id: string, fields: Partial<Recent> = {}): Recent {
  return { id, name: `이름 ${id}`, address: `주소 ${id}`, ...fields };
}

/** `count` stations: S1, S2, ... */
function stations(count: number): Recent[] {
  return Array.from({ length: count }, (_, index) => recent(`S${index + 1}`));
}

test("twenty stations are kept and five of them are on the first screen", () => {
  // GIVEN the numbers of docs/web-design.md
  // WHEN the constants are read
  // THEN they are the same
  expect(RECENTS_MAX).toBe(20);
  expect(RECENTS_ON_HOME).toBe(5);
});

describe("parseRecents", () => {
  test.each<[string, string | null]>([
    ["nothing", null],
    ["an empty text", ""],
    ["broken JSON", '[{"id":"A"'],
    ["an object", '{"id":"A"}'],
    ["a text", '"A"'],
    ["null", "null"],
    ["an empty list", "[]"],
  ])("%s is no record", (_case, raw) => {
    // GIVEN a stored text that is not a list of stations
    // WHEN it is read
    // THEN the screen goes on as if nothing had been stored
    expect(parseRecents(raw)).toEqual([]);
  });

  test("a stored list is read in its order", () => {
    // GIVEN two stations as this version writes them
    const list = [recent("B"), recent("A")];

    // WHEN they are read back
    // THEN nothing has changed
    expect(parseRecents(JSON.stringify(list))).toStrictEqual(list);
  });

  test("only what is a station is taken", () => {
    // GIVEN a list that somebody else wrote into
    const raw = JSON.stringify([
      null,
      "A",
      7,
      ["A"],
      {},
      { id: 7, name: "숫자" },
      { id: "", name: "빈 글자" },
      { name: "ID 없음" },
      recent("A"),
    ]);

    // WHEN it is read
    // THEN the rest does not take the good one with it
    expect(parseRecents(raw)).toStrictEqual([recent("A")]);
  });

  test("a repeated station is taken once, as it was first", () => {
    // GIVEN one ID with two names; a list drawn with the same key twice breaks
    const raw = JSON.stringify([recent("A", { name: "새 이름" }), recent("B"), recent("A")]);

    // WHEN it is read
    // THEN the newer one is kept
    expect(parseRecents(raw)).toStrictEqual([recent("A", { name: "새 이름" }), recent("B")]);
  });

  test.each([undefined, null, "", 7, {}])("a name or an address of %j is unknown", (value) => {
    // GIVEN a station with something else in place of the texts
    const raw = JSON.stringify([{ id: "A", name: value, address: value }]);

    // WHEN it is read
    // THEN it can still be opened
    expect(parseRecents(raw)).toStrictEqual([{ id: "A", name: null, address: null }]);
  });

  test("fields of another version are left out", () => {
    // GIVEN a station with a field this version does not know
    const raw = JSON.stringify([{ ...recent("A"), seen_at: "2026-12-27" }]);

    // WHEN it is read
    // THEN only the known ones go on
    expect(parseRecents(raw)).toStrictEqual([recent("A")]);
  });

  test("more than twenty are cut after the good ones are counted", () => {
    // GIVEN a longer list that begins with something broken
    const raw = JSON.stringify([null, ...stations(25)]);

    // WHEN it is read
    // THEN the first twenty stations are kept
    expect(parseRecents(raw)).toStrictEqual(stations(20));
  });
});

describe("withVisit", () => {
  test("a new station comes first", () => {
    // GIVEN two stations
    // WHEN a third one is opened
    // THEN the others keep their order behind it
    expect(withVisit([recent("B"), recent("A")], recent("C"))).toStrictEqual([
      recent("C"),
      recent("B"),
      recent("A"),
    ]);
  });

  test("a station that is opened again moves to the front with what is known now", () => {
    // GIVEN a station that was renamed since the last time
    const list = [recent("C"), recent("B"), recent("A")];
    const visit = { id: "B", name: "새 이름", address: null };

    // WHEN it is opened again
    // THEN it is there once
    expect(withVisit(list, visit)).toStrictEqual([visit, recent("C"), recent("A")]);
  });

  test("the twenty-first pushes the oldest out", () => {
    // GIVEN a full list
    // WHEN another station is opened
    const list = withVisit(stations(20), recent("NEW"));

    // THEN the last one is gone
    expect(list).toStrictEqual([recent("NEW"), ...stations(19)]);
  });

  test("opening a listed station again pushes nothing out", () => {
    // GIVEN a full list
    // WHEN its last station is opened again
    const list = withVisit(stations(20), recent("S20"));

    // THEN all twenty are still there
    expect(list).toStrictEqual([recent("S20"), ...stations(19)]);
  });

  test("the given list is not changed", () => {
    // GIVEN the list the screen holds
    const list = [recent("B"), recent("A")];

    // WHEN a listed station is opened
    withVisit(list, recent("A"));

    // THEN the screen can compare the old one with the new one
    expect(list).toStrictEqual([recent("B"), recent("A")]);
  });
});

describe("withoutStation", () => {
  test.each<[string, string, string[]]>([
    ["a listed station", "B", ["C", "A"]],
    ["an unknown station", "X", ["C", "B", "A"]],
    ["an empty ID", "", ["C", "B", "A"]],
  ])("%s", (_case, id, left) => {
    // GIVEN three stations
    const list = [recent("C"), recent("B"), recent("A")];

    // WHEN one is taken out
    // THEN the others stay in their order, and the given list is as it was
    expect(withoutStation(list, id)).toStrictEqual(left.map((item) => recent(item)));
    expect(list).toHaveLength(3);
  });
});
