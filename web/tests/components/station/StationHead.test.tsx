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
  ["거주자외 출입제한", "거주자 전용.", "거주자 전용. 거주자외 출입제한"],
  ["버스 전용", "이용 제한.", "이용 제한. 버스 전용"],
  [null, "이용 제한.", "이용 제한."],
])("a restriction that says %j is in a box with a bold title", (detail, title, whole) => {
  // GIVEN a station not everyone may use
  // WHEN the head is drawn
  const container = renderHead({ restricted: true, restriction_detail: detail });

  // THEN the title is bold, the text of the operator follows it, and the lock is only to be seen
  expect(container.querySelectorAll("svg")).toHaveLength(1);
  expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
  const bold = screen.getByText(title);
  expect(bold).toHaveClass("font-bold");
  expect(bold.parentElement!.textContent!.trim()).toBe(whole);
});

test.each([false, null])("a station whose restricted is %s has no box", (restricted) => {
  // GIVEN a station that is open, or about which it is not known
  // WHEN the head is drawn
  const container = renderHead({ restricted, restriction_detail: "거주자외 출입제한" });

  // THEN nobody is sent away
  expect(container.querySelector("svg")).toBeNull();
  expect(container).not.toHaveTextContent("거주자");
  expect(container).not.toHaveTextContent("이용 제한");
});
