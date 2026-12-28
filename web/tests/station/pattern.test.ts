import { describe, expect, test } from "vitest";

import type { components } from "@/api/schema";
import {
  type Cell,
  cellAt,
  conclusionFor,
  dowName,
  hasSpeedSwitch,
  heatCells,
  hourName,
  moveByKey,
  moveSlot,
  patternOf,
  periodLabel,
  readSpeed,
  sameSlot,
  type Slot,
  slotIndex,
  slotName,
  stationHref,
  stayText,
} from "@/station/pattern";

type Detail = components["schemas"]["StationDetail"];
type Charger = components["schemas"]["Charger"];
type Conclusion = components["schemas"]["Conclusion"];
type Sentence = components["schemas"]["Sentence"];
type DaySentence = components["schemas"]["DaySentence"];
type Occupancy = components["schemas"]["Occupancy"];
type SpeedPattern = components["schemas"]["SpeedPattern"];

function sentence(text: string): Sentence {
  return { kind: "busy", text, highlight: null };
}

function conclusionWith(fields: Partial<Conclusion>): Conclusion {
  return { all: null, weekday: null, weekend: null, ...fields };
}

function daysSaying(text: string): DaySentence[] {
  return [{ dow: 1, kind: "busy", text, highlight: null }];
}

/** An occupancy that can be told from another one by its number of sessions. */
function occupancyWith(session_count: number): Occupancy {
  return {
    period: {
      start: "2026-11-30",
      end: "2026-12-27",
      weeks: 4,
      min_observable_weeks: 2,
      computed_at: "2026-12-28T04:07:00+09:00",
    },
    session_count,
    avg_session_seconds: 3600,
    cells: [],
  };
}

function charger(id: string, speed: Charger["speed"], output_kw: number | null): Charger {
  return {
    id,
    connector: { code: "04", label: "DC콤보" },
    output_kw,
    speed,
    charging_method: null,
    floor: { type: null, number: null },
    status: null,
  };
}

const FAST: SpeedPattern = {
  charger_count: 3,
  conclusion: conclusionWith({ all: sentence("급속의 결론") }),
  days: daysSaying("급속의 월요일"),
  occupancy: occupancyWith(30),
};
const SLOW: SpeedPattern = {
  charger_count: 8,
  conclusion: conclusionWith({ all: sentence("완속의 결론") }),
  days: daysSaying("완속의 월요일"),
  occupancy: occupancyWith(80),
};

/** A station with both speeds; each test states only the fields it is about. */
function detailWith(fields: Partial<Detail> = {}): Detail {
  return {
    id: "ME000001",
    name: "강남구청 주차장",
    address: "서울 강남구 1",
    address_detail: null,
    location: null,
    lat: 37.5172,
    lng: 127.0473,
    sido_code: "11",
    sigungu_code: "11680",
    facility: { code: "A0", label: "공공시설", detail_code: null },
    operator: { id: "ME", name: "환경부", phone: null },
    opening_hours: null,
    free_parking: null,
    restricted: null,
    restriction: null,
    restriction_detail: null,
    note: null,
    charger_count: { total: 12, fast: 3, slow: 8 },
    output_kw: { min: 7, max: 200 },
    abnormal_count: 0,
    out_of_service: false,
    chargers: [
      charger("01", "fast", 100),
      charger("02", "fast", 50),
      charger("03", "fast", null),
      charger("04", "slow", 7),
      charger("05", "slow", 11),
      charger("06", null, 200),
    ],
    now: { dow: 1, hour: 14 },
    conclusion: conclusionWith({ all: sentence("전체의 결론") }),
    days: daysSaying("전체의 월요일"),
    occupancy: occupancyWith(110),
    by_speed: { fast: FAST, slow: SLOW },
    ...fields,
  };
}

describe("hasSpeedSwitch", () => {
  test.each<[string, Detail["by_speed"], boolean]>([
    ["both speeds", { fast: FAST, slow: SLOW }, true],
    ["fast only", { fast: FAST, slow: null }, false],
    ["slow only", { fast: null, slow: SLOW }, false],
    ["neither speed", { fast: null, slow: null }, false],
  ])("a station with a pattern for %s", (_case, by_speed, expected) => {
    // GIVEN the patterns the API has for each speed
    // WHEN the screen asks whether there is something to choose
    // THEN there is only when both have one
    expect(hasSpeedSwitch(detailWith({ by_speed }))).toBe(expected);
  });

  test("a dead station has nothing to choose, even with both patterns", () => {
    // GIVEN a station whose chargers are all broken
    const detail = detailWith({ out_of_service: true, by_speed: { fast: FAST, slow: SLOW } });

    // WHEN the screen asks whether there is something to choose
    // THEN there is no pattern to show for either speed
    expect(hasSpeedSwitch(detail)).toBe(false);
  });
});

describe("readSpeed", () => {
  test.each<[string, string | string[] | undefined, string]>([
    ["fast", "fast", "fast"],
    ["slow", "slow", "slow"],
    ["not given", undefined, "all"],
    ["empty", "", "all"],
    ["all", "all", "all"],
    ["in capitals", "FAST", "all"],
    ["unknown", "medium", "all"],
    ["with spaces around it", " fast ", "fast"],
    ["given twice", ["fast", "slow"], "slow"],
    ["given twice, the last one unknown", ["fast", "x"], "all"],
    ["an empty list", [], "all"],
  ])("a speed that is %s", (_case, raw, expected) => {
    // GIVEN a station with both speeds
    // WHEN the speed of the address is read
    // THEN anything that cannot be chosen is the whole station
    expect(readSpeed(raw, detailWith())).toBe(expected);
  });

  test.each(["fast", "slow"])("%s is not chosen at a station without the switch", (raw) => {
    // GIVEN a station with a pattern for one speed only
    const detail = detailWith({ by_speed: { fast: FAST, slow: null } });

    // WHEN an address written by hand asks for a speed
    // THEN the whole station is shown, even for the speed it has
    expect(readSpeed(raw, detail)).toBe("all");
  });

  test.each(["fast", "slow"])("%s is not chosen at a dead station", (raw) => {
    // GIVEN a dead station with a pattern for each speed
    const detail = detailWith({ out_of_service: true });

    // WHEN an address from before it died asks for a speed
    // THEN the whole station is shown: there is no switch to go back with
    expect(readSpeed(raw, detail)).toBe("all");
  });
});

describe("stationHref", () => {
  test("the whole station has no query, said or not", () => {
    // GIVEN a station
    // WHEN its address is made for the whole of it
    // THEN there is one address for it
    expect(stationHref("ME000001")).toBe("/stations/ME000001");
    expect(stationHref("ME000001", "all")).toBe("/stations/ME000001");
  });

  test.each(["fast", "slow"] as const)("%s is in the query", (speed) => {
    // GIVEN one speed
    // WHEN the address is made
    // THEN the name is the one the find screen uses
    expect(stationHref("ME000001", speed)).toBe(`/stations/ME000001?speed=${speed}`);
  });

  test("an ID with a space and a slash is encoded", () => {
    // GIVEN an ID with characters that have a meaning in an address
    // WHEN the address is made
    // THEN it is still one part of the path
    expect(stationHref("PL 1/2", "fast")).toBe("/stations/PL%201%2F2?speed=fast");
  });
});

describe("patternOf", () => {
  /** What the screen shows when no speed is chosen. */
  function expectWholeStation(view: ReturnType<typeof patternOf>, detail: Detail): void {
    expect(view).toStrictEqual({
      speed: "all",
      chargerCount: detail.charger_count.total,
      outputKw: detail.output_kw,
      conclusion: detail.conclusion,
      days: detail.days,
      occupancy: detail.occupancy,
    });
  }

  test("all is the station itself", () => {
    // GIVEN a station with both speeds
    const detail = detailWith();

    // WHEN nothing is chosen
    const view = patternOf(detail, "all");

    // THEN every value is the station's, the chargers of unknown speed included
    expectWholeStation(view, detail);
    expect(view.chargerCount).toBe(12);
  });

  test("a station without an aggregate keeps its nulls", () => {
    // GIVEN a station the aggregate knows nothing about
    const detail = detailWith({
      days: null,
      occupancy: null,
      by_speed: { fast: null, slow: null },
    });

    // WHEN nothing is chosen
    const view = patternOf(detail, "all");

    // THEN nothing is made up
    expect(view.days).toBeNull();
    expect(view.occupancy).toBeNull();
  });

  test.each([
    ["fast", FAST, { min: 50, max: 100 }],
    ["slow", SLOW, { min: 7, max: 11 }],
  ] as const)("%s changes every value together", (speed, pattern, outputKw) => {
    // GIVEN chargers of both speeds, one without an output and one of unknown speed with the largest
    // WHEN that speed is chosen
    const view = patternOf(detailWith(), speed);

    // THEN all of it is of that speed, and the outputs are those of its own chargers
    expect(view).toStrictEqual({
      speed,
      chargerCount: pattern.charger_count,
      outputKw,
      conclusion: pattern.conclusion,
      days: pattern.days,
      occupancy: pattern.occupancy,
    });
  });

  test("with a single known output the smallest and the largest are the same", () => {
    // GIVEN one fast charger whose output is known
    const detail = detailWith({
      chargers: [charger("01", "fast", 50), charger("02", "fast", null), charger("03", "slow", 7)],
    });

    // WHEN the fast ones are chosen
    // THEN the unknown one does not count as 0
    expect(patternOf(detail, "fast").outputKw).toStrictEqual({ min: 50, max: 50 });
  });

  test("when no output of that speed is known both ends are null", () => {
    // GIVEN fast chargers without an output, next to a slow one that has it
    const detail = detailWith({
      chargers: [charger("01", "fast", null), charger("02", "slow", 7)],
    });

    // WHEN the fast ones are chosen
    // THEN neither Infinity nor the slow output is shown
    expect(patternOf(detail, "fast").outputKw).toStrictEqual({ min: null, max: null });
  });

  test.each(["fast", "slow"] as const)("without a pattern for %s it is the station", (speed) => {
    // GIVEN a station whose pattern for that speed is missing
    const detail = detailWith({ by_speed: { fast: FAST, slow: SLOW, [speed]: null } });

    // WHEN that speed is chosen
    // THEN the view does not claim to be of that speed
    expectWholeStation(patternOf(detail, speed), detail);
  });
});

describe("patternOf at a dead station", () => {
  test.each(["all", "fast", "slow"] as const)("%s has no pattern to draw", (speed) => {
    // GIVEN a station whose chargers are all broken, with an aggregate that says it was never busy
    const view = patternOf(detailWith({ out_of_service: true }), speed);

    // WHEN it is compared with the same station in service
    const alive = patternOf(detailWith({ out_of_service: false }), speed);

    // THEN only the pattern is gone: the conclusion, the count and the outputs are still true
    expect(alive.days).not.toBeNull();
    expect(alive.occupancy).not.toBeNull();
    expect(view).toStrictEqual({ ...alive, days: null, occupancy: null });
    expect(view.speed).toBe(speed);
  });

  test("without a pattern for the speed it is the station, still without a pattern", () => {
    // GIVEN a dead station with no aggregate for one speed
    const detail = detailWith({ out_of_service: true, by_speed: { fast: null, slow: SLOW } });

    // WHEN that speed is chosen
    // THEN falling back to the station does not bring its pattern back
    expect(patternOf(detail, "fast")).toStrictEqual({
      speed: "all",
      chargerCount: 12,
      outputKw: { min: 7, max: 200 },
      conclusion: detail.conclusion,
      days: null,
      occupancy: null,
    });
  });
});

describe("conclusionFor", () => {
  const ALL = sentence("매일 저녁 6시부터 붐벼요");
  const WEEKDAY = sentence("평일은 저녁에 붐벼요");
  const WEEKEND = sentence("주말은 낮에 붐벼요");
  const DAYS = [1, 2, 3, 4, 5, 6, 7];

  test.each(DAYS)("one sentence for every day is used on day %i", (dow) => {
    // GIVEN a station whose weekdays and weekends are alike
    // WHEN today's sentence is asked for
    // THEN it does not depend on the day
    expect(conclusionFor(conclusionWith({ all: ALL }), dow)).toBe(ALL);
  });

  test.each([
    [1, WEEKDAY],
    [2, WEEKDAY],
    [3, WEEKDAY],
    [4, WEEKDAY],
    [5, WEEKDAY],
    [6, WEEKEND],
    [7, WEEKEND],
  ])("on day %i the sentence is that of its side of the week", (dow, expected) => {
    // GIVEN a station whose weekdays and weekends differ
    // WHEN today's sentence is asked for
    // THEN Saturday is the first day of the weekend
    expect(conclusionFor(conclusionWith({ weekday: WEEKDAY, weekend: WEEKEND }), dow)).toBe(
      expected,
    );
  });

  test.each([
    ["weekday", 3, { weekend: WEEKEND }, WEEKEND],
    ["weekend", 7, { weekday: WEEKDAY }, WEEKDAY],
  ])("without a sentence for the %s the other side speaks", (_case, dow, fields, expected) => {
    // GIVEN a sentence for the other side only
    // WHEN today's sentence is asked for
    // THEN something is said rather than nothing
    expect(conclusionFor(conclusionWith(fields), dow)).toBe(expected);
  });

  test.each([1, 7])("without any sentence there is none on day %i", (dow) => {
    // GIVEN no sentence at all
    // WHEN today's sentence is asked for
    // THEN the screen is told so
    expect(conclusionFor(conclusionWith({}), dow)).toBeNull();
  });
});

describe("cellAt and sameSlot", () => {
  function cell(dow: number, hour: number): Cell {
    return {
      dow,
      hour,
      rate: 0.5,
      level: 3,
      free_text: null,
      insufficient: false,
      observable_weeks: 4,
      session_count: 1,
      avg_session_seconds: null,
    };
  }

  test("the cell of a slot has both its day and its hour", () => {
    // GIVEN cells that share the day or the hour with the slot, before the one that shares both
    const wanted = cell(3, 18);
    const cells = [cell(3, 17), cell(2, 18), wanted, cell(18, 3)];

    // WHEN the slot is looked up
    // THEN neither of the halves is enough
    expect(cellAt(cells, { dow: 3, hour: 18 })).toBe(wanted);
  });

  test("a slot without a cell is undefined", () => {
    // GIVEN cells of other slots, or none
    // WHEN the slot is looked up
    // THEN no other cell is given instead
    expect(cellAt([cell(3, 17)], { dow: 3, hour: 18 })).toBeUndefined();
    expect(cellAt([], { dow: 3, hour: 18 })).toBeUndefined();
  });

  test.each<[string, Slot, boolean]>([
    ["the same day and hour", { dow: 3, hour: 5 }, true],
    ["another hour", { dow: 3, hour: 6 }, false],
    ["another day", { dow: 4, hour: 5 }, false],
    ["the day and the hour swapped", { dow: 5, hour: 3 }, false],
  ])("a slot compared with %s", (_case, other, expected) => {
    // GIVEN Wednesday five o'clock
    // WHEN it is compared
    // THEN both parts count
    expect(sameSlot({ dow: 3, hour: 5 }, other)).toBe(expected);
  });
});

describe("moveSlot", () => {
  test.each<[string, Slot, number, Slot]>([
    ["one hour on", { dow: 3, hour: 12 }, 1, { dow: 3, hour: 13 }],
    ["one hour back", { dow: 3, hour: 12 }, -1, { dow: 3, hour: 11 }],
    ["on over midnight", { dow: 3, hour: 23 }, 1, { dow: 4, hour: 0 }],
    ["back over midnight", { dow: 3, hour: 0 }, -1, { dow: 2, hour: 23 }],
    ["on from the end of the week", { dow: 7, hour: 23 }, 1, { dow: 1, hour: 0 }],
    ["back from the start of the week", { dow: 1, hour: 0 }, -1, { dow: 7, hour: 23 }],
    ["one day on", { dow: 3, hour: 12 }, 24, { dow: 4, hour: 12 }],
    ["one week on", { dow: 3, hour: 12 }, 168, { dow: 3, hour: 12 }],
    ["more than a week back", { dow: 1, hour: 0 }, -169, { dow: 7, hour: 23 }],
    ["nowhere", { dow: 7, hour: 23 }, 0, { dow: 7, hour: 23 }],
  ])("%s", (_case, slot, hours, expected) => {
    // GIVEN a slot of a week that has no end
    // WHEN it is moved
    // THEN the day follows the hour
    expect(moveSlot(slot, hours)).toStrictEqual(expected);
  });

  test("the given slot is not changed", () => {
    // GIVEN the slot the screen holds
    const slot = { dow: 7, hour: 23 };

    // WHEN another one is made from it
    moveSlot(slot, 1);

    // THEN the screen still holds the same
    expect(slot).toStrictEqual({ dow: 7, hour: 23 });
  });
});

describe("moveByKey", () => {
  test.each<[string, Slot, Slot]>([
    ["ArrowLeft", { dow: 3, hour: 12 }, { dow: 3, hour: 11 }],
    ["ArrowLeft", { dow: 1, hour: 0 }, { dow: 7, hour: 23 }],
    ["ArrowRight", { dow: 3, hour: 12 }, { dow: 3, hour: 13 }],
    ["ArrowRight", { dow: 7, hour: 23 }, { dow: 1, hour: 0 }],
    ["ArrowUp", { dow: 3, hour: 12 }, { dow: 2, hour: 12 }],
    ["ArrowUp", { dow: 1, hour: 12 }, { dow: 7, hour: 12 }],
    ["ArrowDown", { dow: 3, hour: 12 }, { dow: 4, hour: 12 }],
    ["ArrowDown", { dow: 7, hour: 12 }, { dow: 1, hour: 12 }],
  ])("%s from %o leads to %o", (key, slot, expected) => {
    // GIVEN a chosen cell
    // WHEN an arrow key is pressed
    // THEN left and right change the hour, up and down the day, and the week goes round
    expect(moveByKey(slot, key)).toStrictEqual(expected);
  });

  test.each(["Enter", "a", ""])("the key %j is not for moving", (key) => {
    // GIVEN a chosen cell
    // WHEN another key is pressed
    // THEN the screen can leave it to the browser
    expect(moveByKey({ dow: 3, hour: 12 }, key)).toBeNull();
  });
});

describe("names", () => {
  test.each([
    [0, "자정"],
    [1, "새벽 1시"],
    [5, "새벽 5시"],
    [6, "아침 6시"],
    [10, "아침 10시"],
    [11, "낮 11시"],
    [12, "낮 12시"],
    [16, "낮 4시"],
    [17, "저녁 5시"],
    [20, "저녁 8시"],
    [21, "밤 9시"],
    [23, "밤 11시"],
  ])("hour %i is called %s", (hour, name) => {
    // GIVEN the first and the last hour of each part of the day
    // WHEN it is named
    // THEN it has the name the sentences of the API use
    expect(hourName(hour)).toBe(name);
  });

  test.each([
    [0, ""],
    [1, "월요일"],
    [2, "화요일"],
    [3, "수요일"],
    [4, "목요일"],
    [5, "금요일"],
    [6, "토요일"],
    [7, "일요일"],
    [8, ""],
  ])("day %i is called %j", (dow, name) => {
    // GIVEN a day of the API, or a number that is none
    // WHEN it is named
    // THEN the week starts on Monday with 1
    expect(dowName(dow)).toBe(name);
  });

  test.each<[Slot, string]>([
    [{ dow: 3, hour: 18 }, "수요일 저녁 6시"],
    [{ dow: 7, hour: 0 }, "일요일 자정"],
  ])("the slot %o is called %s", (slot, name) => {
    // GIVEN a slot
    // WHEN it is named
    // THEN the day comes before the hour
    expect(slotName(slot)).toBe(name);
  });
});

describe("stayText", () => {
  test.each([null, 0, -60])("a stay of %s says nothing", (seconds) => {
    // GIVEN no sessions to measure, or a value that cannot be a stay
    // WHEN the line is made
    // THEN there is no line
    expect(stayText(seconds)).toBeNull();
  });

  test("the whole sentence", () => {
    // GIVEN a stay of two minutes
    // WHEN the line is made
    // THEN it is a sentence, and never says 0 minutes
    expect(stayText(120)).toBe("한번 자리가 차면 보통 10분쯤 뒤에 비어요");
  });

  test.each([
    [2100, "40분쯤"],
    [3299, "50분쯤"],
    [3300, "1시간쯤"],
    [3600, "1시간쯤"],
    [52082, "14시간쯤"],
    [172799, "48시간쯤"],
    [172800, "2일쯤"],
    [400000, "5일쯤"],
  ])("a stay of %i seconds is about %s", (seconds, span) => {
    // GIVEN a stay on one side of a change of unit
    // WHEN the line is made
    // THEN it is rounded in the unit that reads best
    expect(stayText(seconds)).toBe(`한번 자리가 차면 보통 ${span} 뒤에 비어요`);
  });
});

describe("slotIndex", () => {
  test.each<[string, Slot, number]>([
    ["the first hour of Monday", { dow: 1, hour: 0 }, 0],
    ["the last hour of Monday", { dow: 1, hour: 23 }, 23],
    ["the first hour of Tuesday", { dow: 2, hour: 0 }, 24],
    ["the last hour of Sunday", { dow: 7, hour: 23 }, 167],
  ])("%s", (_case, slot, index) => {
    // GIVEN a slot
    // WHEN its place in the week is asked for
    // THEN the days follow each other without a gap
    expect(slotIndex(slot)).toBe(index);
  });
});

describe("heatCells", () => {
  function cell(dow: number, hour: number, level: number | null, free_text: string | null): Cell {
    return {
      dow,
      hour,
      rate: 0.5,
      level,
      free_text,
      insufficient: level === null,
      observable_weeks: 4,
      session_count: 1,
      avg_session_seconds: 3600,
    };
  }

  const MISSING = { level: null, text: null };

  test("each cell lands at its slot, whatever the order of the answer", () => {
    // GIVEN three cells from the end of the week to its start, one of them without enough data
    const cells = [
      cell(7, 23, 5, "모두 차 있어요"),
      cell(2, 0, null, null),
      cell(1, 0, 1, "비어 있어요"),
    ];

    // WHEN the picture is laid out
    const grid = heatCells(cells);

    // THEN only the level and the sentence go to the browser, and every other cell is missing
    expect(grid).toHaveLength(168);
    expect(grid[0]).toStrictEqual({ level: 1, text: "비어 있어요" });
    expect(grid[24]).toStrictEqual(MISSING);
    expect(grid[167]).toStrictEqual({ level: 5, text: "모두 차 있어요" });
    expect(grid.slice(1, 167).every((item) => item.level === null && item.text === null)).toBe(
      true,
    );
  });

  test("without cells there are 168 missing ones", () => {
    // GIVEN an answer without cells
    // WHEN the picture is laid out
    // THEN it has its shape
    expect(heatCells([])).toStrictEqual(Array.from({ length: 168 }, () => MISSING));
  });

  test.each([
    ["day 0", 0, 5],
    ["day 8", 8, 5],
    ["hour 24", 1, 24],
    ["hour -1", 2, -1],
  ])("a cell of %s is dropped", (_case, dow, hour) => {
    // GIVEN a cell outside of the week, which would land on another slot or make the picture longer
    // WHEN the picture is laid out
    const grid = heatCells([cell(dow, hour, 5, "틀린 칸")]);

    // THEN no other cell gets its value
    expect(grid).toStrictEqual(Array.from({ length: 168 }, () => MISSING));
  });
});

describe("periodLabel", () => {
  test.each([
    [{ start: "2026-11-29", end: "2026-12-26" }, "11월 29일 ~ 12월 26일"],
    [{ start: "2026-01-05", end: "2026-02-01" }, "1월 5일 ~ 2월 1일"],
    [{ start: "2026-12-07", end: "2027-01-03" }, "12월 7일 ~ 1월 3일"],
  ])("%o reads as %s", (period, label) => {
    // GIVEN the first and the last day of the aggregate
    // WHEN the label is made
    // THEN the days are those of the answer, whatever the time zone of this machine
    expect(periodLabel(period)).toBe(label);
  });
});
