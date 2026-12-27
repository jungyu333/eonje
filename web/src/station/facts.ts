/**
 * 상세의 머리에 적는 것: 갈 수 있는 곳인가 (web-design.md 4장 "와이어프레임").
 * 종류와 대수, 출력, 이용시간, 주차료, 이용 제한은 언제 갈지보다 먼저 걸러지는 조건이다.
 */
import type { components } from "@/api/schema";

import { countLabel, outputLabel } from "./chargers";
import { type PatternView, SPEED_NAME } from "./pattern";

type Detail = components["schemas"]["StationDetail"];

/** 이용시간을 머리에 적는 길이의 끝: 이보다 짧아야 적는다. 긴 것("주중 08:00~19:00, 주말 ...")은 기본 정보에만 적는다. */
const SHORT_HOURS = 16;

/**
 * 머리의 한 줄에 쉼표로 이어 적는 것들: "급속 2대, 완속 8대", "7~100kW", "24시간 이용가능", "주차 무료".
 * 종류를 골랐으면 그 종류의 대수와 출력이다. 모르는 것은 적지 않는다.
 */
export function facts(detail: Detail, view: PatternView): string[] {
  const hours = detail.opening_hours?.trim() ?? "";
  return [
    // 충전기가 없는 충전소는 대수를 적지 않는다 ("충전기 0대"). 충전기 구역도 없다
    view.chargerCount === 0
      ? ""
      : view.speed === "all"
        ? countLabel(detail.charger_count)
        : `${SPEED_NAME[view.speed]} ${view.chargerCount}대`,
    outputLabel(view.outputKw) ?? "",
    hours.length > 0 && hours.length < SHORT_HOURS ? hours : "",
    detail.free_parking === null ? "" : detail.free_parking ? "주차 무료" : "주차 유료",
  ].filter(Boolean);
}

/**
 * 이용 제한 경고의 굵은 한마디. 제한의 내용이 거주자를 말하면 "거주자 전용"이고 그 밖은 "이용 제한"이다.
 * "입주"만으로는 보지 않는다: "입주사 전용"은 회사 건물이다.
 * 제한이 없거나 모르면 `null`이다.
 */
export function restrictionTitle(detail: Detail): string | null {
  if (detail.restricted !== true) {
    return null;
  }
  return /거주자|입주민|입주자/.test(detail.restriction_detail ?? "") ? "거주자 전용" : "이용 제한";
}

/** 기본 정보의 줄: 이름과 값. 값이 없는 줄은 없다. */
export function infoRows(detail: Detail): [string, string][] {
  const address = [detail.address, detail.address_detail]
    .map((part) => part?.trim() ?? "")
    .filter(Boolean)
    .join(" ");
  const operator = [detail.operator.name, detail.operator.phone]
    .map((part) => part?.trim() ?? "")
    .filter(Boolean)
    .join(" ");
  const rows: [string, string][] = [
    ["주소", address],
    ["위치", detail.location?.trim() ?? ""],
    ["이용시간", detail.opening_hours?.trim() ?? ""],
    // 이름이 화면에 보이지 않으므로(아이콘이 대신한다) 값만으로 읽혀야 한다: "무료"가 아니라 "주차 무료"
    ["주차", detail.free_parking === null ? "" : detail.free_parking ? "주차 무료" : "주차 유료"],
    ["시설", detail.facility.label?.trim() ?? ""],
    ["운영", operator],
  ];
  return rows.filter(([, value]) => value !== "");
}
