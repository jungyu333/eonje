import { describe, expect, test } from "vitest";

import { facts, infoRows, restrictionTitle } from "@/station/facts";
import { patternOf, type Speed } from "@/station/pattern";

import { BOTH_SPEEDS, type Detail, detailWith } from "./detail";

describe("facts", () => {
  function factsOf(fields: Partial<Detail>, speed: Speed = "all"): string[] {
    const detail = detailWith(fields);
    return facts(detail, patternOf(detail, speed));
  }

  test("the chargers, the output, the hours and the parking come in this order", () => {
    // GIVEN a station about which all four are known
    const known = {
      charger_count: { total: 10, fast: 2, slow: 8 },
      output_kw: { min: 7, max: 100 },
      opening_hours: "24시간 이용가능",
      free_parking: true,
    };

    // WHEN its facts are listed
    // THEN what rules a station out first comes first
    expect(factsOf(known)).toStrictEqual([
      "급속 2대, 완속 8대",
      "7~100kW",
      "24시간 이용가능",
      "주차 무료",
    ]);
  });

  test.each<[Speed, string[]]>([
    ["fast", ["급속 2대", "50~100kW"]],
    ["slow", ["완속 3대", "7kW"]],
  ])("for %s the count and the output are of that speed", (speed, expected) => {
    // GIVEN a station with both speeds
    // WHEN one of them is chosen
    // THEN the other one is not counted
    expect(factsOf({ by_speed: BOTH_SPEEDS }, speed)).toStrictEqual(expected);
  });

  test("a station without chargers says nothing about their number", () => {
    // GIVEN a station whose chargers are all gone
    const gone = {
      charger_count: { total: 0, fast: 0, slow: 0 },
      output_kw: { min: null, max: null },
      chargers: [],
      opening_hours: "24시간 이용가능",
      free_parking: true,
    };

    // WHEN its facts are listed
    // THEN "0" is not a fact to go by, and the others stay
    expect(factsOf(gone)).toStrictEqual(["24시간 이용가능", "주차 무료"]);
  });

  test("an unknown output is left out", () => {
    // GIVEN chargers without an output
    // WHEN the facts are listed
    // THEN there is no empty item between the others
    expect(factsOf({ output_kw: { min: null, max: null }, free_parking: false })).toStrictEqual([
      "급속 2대, 완속 3대",
      "주차 유료",
    ]);
  });

  test.each<[string, string | null, string[]]>([
    ["15 characters", "0".repeat(15), ["0".repeat(15)]],
    ["16 characters", "0".repeat(16), []],
    ["15 characters and spaces around them", `  ${"0".repeat(15)}  `, ["0".repeat(15)]],
    ["only spaces", "   ", []],
    ["nothing", null, []],
  ])("opening hours of %s", (_case, opening_hours, expected) => {
    // GIVEN opening hours as the operator wrote them
    // WHEN the facts are listed
    // THEN only short ones are in the line; the long ones are left to the basic info
    expect(factsOf({ opening_hours }).slice(2)).toStrictEqual(expected);
  });

  test.each([
    [true, ["주차 무료"]],
    [false, ["주차 유료"]],
    [null, []],
  ])("free parking %s", (free_parking, expected) => {
    // GIVEN what is known about the parking fee
    // WHEN the facts are listed
    // THEN not known is not the same as paid
    expect(factsOf({ free_parking }).slice(2)).toStrictEqual(expected);
  });
});

describe("restrictionTitle", () => {
  test.each([false, null])("a station whose restricted is %s has none", (restricted) => {
    // GIVEN a station that is open, or about which it is not known, with a leftover text
    // WHEN the title is asked for
    // THEN the text alone does not make a restriction
    expect(
      restrictionTitle(detailWith({ restricted, restriction_detail: "거주자외 출입제한" })),
    ).toBeNull();
  });

  test.each([
    ["거주자외 출입제한", "거주자 전용"],
    ["아파트 입주민만 이용", "거주자 전용"],
    ["입주자 전용", "거주자 전용"],
    ["입주사 전용", "이용 제한"],
    ["입주기업만 이용", "이용 제한"],
    ["버스 전용", "이용 제한"],
    ["", "이용 제한"],
    [null, "이용 제한"],
  ])("a restriction that says %j is called %s", (restriction_detail, title) => {
    // GIVEN a restricted station
    // WHEN the title is asked for
    // THEN residents are named only when the text speaks of them, not of the companies in a building
    expect(restrictionTitle(detailWith({ restricted: true, restriction_detail }))).toBe(title);
  });
});

describe("infoRows", () => {
  test("the spaces around a value are removed", () => {
    // GIVEN values with a space on both sides
    const detail = detailWith({
      address: " 서울 강남구 1 ",
      address_detail: " 지하 2층 ",
      location: " 기둥 12번 ",
      opening_hours: " 24시간 ",
      facility: { code: "A0", label: " 공공시설 ", detail_code: null },
      operator: { id: "ME", name: " 환경부 ", phone: " 1661-9408 " },
    });

    // WHEN the rows are made
    // THEN joined values have one space between them and none outside
    expect(infoRows(detail)).toStrictEqual([
      ["주소", "서울 강남구 1 지하 2층"],
      ["위치", "기둥 12번"],
      ["이용시간", "24시간"],
      ["시설", "공공시설"],
      ["운영", "환경부 1661-9408"],
    ]);
  });

  test("the rows come in a fixed order, with the values as they were received", () => {
    // GIVEN a station about which everything is known
    const detail = detailWith({
      address: "서울 강남구 학동로 426",
      address_detail: "지하 2층",
      location: "B2 기둥 12번",
      opening_hours: "주중 08:00~19:00, 주말 09:00~18:00",
      free_parking: true,
      facility: { code: "A0", label: "공공시설", detail_code: null },
      operator: { id: "ME", name: "환경부", phone: "1661-9408" },
    });

    // WHEN the rows are made
    // THEN long opening hours are here in full
    expect(infoRows(detail)).toStrictEqual([
      ["주소", "서울 강남구 학동로 426 지하 2층"],
      ["위치", "B2 기둥 12번"],
      ["이용시간", "주중 08:00~19:00, 주말 09:00~18:00"],
      ["주차", "주차 무료"],
      ["시설", "공공시설"],
      ["운영", "환경부 1661-9408"],
    ]);
  });

  test.each<[string, Partial<Detail>, [string, string]]>([
    ["an address alone", { address: "서울 강남구 1" }, ["주소", "서울 강남구 1"]],
    ["a detail of the address alone", { address_detail: "지하 2층" }, ["주소", "지하 2층"]],
    [
      "an operator without a phone",
      { operator: { id: "ME", name: "환경부", phone: null } },
      ["운영", "환경부"],
    ],
    [
      "a phone without an operator",
      { operator: { id: null, name: null, phone: "1661-9408" } },
      ["운영", "1661-9408"],
    ],
    ["paid parking", { free_parking: false }, ["주차", "주차 유료"]],
  ])("%s is the only row, without a gap", (_case, fields, row) => {
    // GIVEN a station about which only that is known
    // WHEN the rows are made
    // THEN the missing half leaves no space behind
    expect(infoRows(detailWith(fields))).toStrictEqual([row]);
  });

  test.each(["", "   "])("values that are %j have no rows", (blank) => {
    // GIVEN a station whose free texts were sent without content
    const detail = detailWith({
      address: blank,
      address_detail: blank,
      location: blank,
      opening_hours: blank,
      facility: { code: "A0", label: blank, detail_code: null },
      operator: { id: "ME", name: blank, phone: blank },
    });

    // WHEN the rows are made
    // THEN no name stands without a value
    expect(infoRows(detail)).toStrictEqual([]);
  });

  test("a station about which nothing is known has no rows", () => {
    // GIVEN only nulls
    // WHEN the rows are made
    // THEN there are none
    expect(infoRows(detailWith())).toStrictEqual([]);
  });
});
