// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { StationHead } from "@/components/station/StationHead";
import { patternOf, type Speed } from "@/station/pattern";

import { BOTH_SPEEDS, type Detail, detailWith } from "../../station/detail";

function renderHead(fields: Partial<Detail>, speed: Speed = "all"): HTMLElement {
  const detail = detailWith(fields);
  return render(<StationHead detail={detail} view={patternOf(detail, speed)} />).container;
}

test.each([
  ["강남구청 주차장", "강남구청 주차장"],
  [null, "이름 없는 충전소"],
])("a station named %j has the main heading %s", (name, heading) => {
  // GIVEN a station whose name may not be known
  // WHEN the head is drawn
  renderHead({ name });

  // THEN the screen always has a main heading
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(heading);
});

test("the address and the facts are two lines below the name", () => {
  // GIVEN a station with an address and all of its facts
  // WHEN the head is drawn
  const container = renderHead({
    address: "서울 강남구 1",
    opening_hours: "24시간 이용가능",
    free_parking: true,
  });

  // THEN the facts are read as one line
  expect(Array.from(container.querySelectorAll("p")).map((line) => line.textContent)).toEqual([
    "서울 강남구 1",
    "급속 2대, 완속 3대, 7~100kW, 24시간 이용가능, 주차 무료",
  ]);
});

test("without an address there is no line for it", () => {
  // GIVEN a station whose address is not known
  // WHEN the head is drawn
  const container = renderHead({ address: null });

  // THEN only the facts are left
  expect(Array.from(container.querySelectorAll("p")).map((line) => line.textContent)).toEqual([
    "급속 2대, 완속 3대, 7~100kW",
  ]);
});

test("without an address and without a fact the name stands alone", () => {
  // GIVEN a station without chargers, about which nothing else is known
  // WHEN the head is drawn
  const container = renderHead({
    charger_count: { total: 0, fast: 0, slow: 0 },
    output_kw: { min: null, max: null },
    chargers: [],
  });

  // THEN there is no empty line below it
  expect(container.querySelectorAll("p")).toHaveLength(0);
});

test("the facts are those of the chosen speed", () => {
  // GIVEN a station with both speeds
  // WHEN the head is drawn for the fast chargers
  renderHead({ by_speed: BOTH_SPEEDS }, "fast");

  // THEN the slow ones are not in the line
  expect(screen.getByText("급속 2대, 50~100kW")).toBeInTheDocument();
});

test.each([
  ["vehicles", "버스나 택시 같은 지정 차량만 이용할 수 있어요"],
  ["residents", "거주자만 이용할 수 있어요"],
  ["staff", "직원과 관계자만 이용할 수 있어요"],
  ["outsiders", "외부인은 이용할 수 없어요"],
  ["facility", "시설 사정에 따라 이용이 제한될 수 있어요"],
  ["other", "이용이 제한된 곳이에요"],
  // Not what the API says today: the words are the API's to change, whatever the kind
  ["residents", "여기 사는 분만 쓸 수 있어요"],
] as const)("a restriction of the kind %s is a box that says only: %s", (kind, text) => {
  // GIVEN a station with a restriction, and what its operator wrote about it
  // WHEN the head is drawn
  const container = renderHead({
    restricted: true,
    restriction: { kind, text },
    restriction_detail: "거주자외 출입제한",
  });

  // THEN the box has the sentence as it was received, without a title or a period of our own
  const locks = container.querySelectorAll("svg");
  expect(locks).toHaveLength(1);
  expect(locks[0]).toHaveAttribute("aria-hidden", "true");
  const box = locks[0]!.closest("p")!;
  expect(box.textContent).toBe(text);
  expect(box.querySelector("b, strong, .font-bold")).toBeNull();
});

test.each([
  ["with a restriction", { kind: "residents", text: "거주자만 이용할 수 있어요" } as const],
  ["without a restriction", null],
])("what the operator wrote is not shown %s", (_case, restriction) => {
  // GIVEN a station whose operator wrote about a restriction
  // WHEN the head is drawn
  const container = renderHead({ restriction, restriction_detail: "거주자외 출입제한" });

  // THEN those words are nowhere, not even in a label or a title
  expect(container.innerHTML).not.toContain("출입제한");
});

test.each([true, false, null])(
  "without a restriction there is no box when restricted is %s",
  (restricted) => {
    // GIVEN a station the API has no sentence for
    // WHEN the head is drawn
    const container = renderHead({
      restricted,
      restriction: null,
      restriction_detail: "거주자외 출입제한",
    });

    // THEN only the facts are below the name: the web makes no sentence of its own
    expect(container.querySelector("svg")).toBeNull();
    expect(Array.from(container.querySelectorAll("p")).map((line) => line.textContent)).toEqual([
      "급속 2대, 완속 3대, 7~100kW",
    ]);
  },
);

test("an answer that does not know the restriction yet has no box", () => {
  // GIVEN the answer of a backend from before the field, for a restricted station
  // WHEN the head is drawn
  const container = renderHead({ restricted: true, restriction: undefined });

  // THEN the head is there without a box
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("강남구청 주차장");
  expect(container.querySelector("svg")).toBeNull();
});

test("the name, the address and the facts stay as they are above a restriction", () => {
  // GIVEN a station with a restriction
  // WHEN the head is drawn
  const container = renderHead({
    address: "서울 강남구 1",
    restricted: true,
    restriction: { kind: "residents", text: "거주자만 이용할 수 있어요" },
  });

  // THEN the box comes after them
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("강남구청 주차장");
  expect(Array.from(container.querySelectorAll("p")).map((line) => line.textContent)).toEqual([
    "서울 강남구 1",
    "급속 2대, 완속 3대, 7~100kW",
    "거주자만 이용할 수 있어요",
  ]);
});
