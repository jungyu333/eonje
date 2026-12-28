// The answer of the detail API for the tests of the detail screen. Not a test file.
import type { components } from "@/api/schema";

export type Detail = components["schemas"]["StationDetail"];
type Charger = components["schemas"]["Charger"];
type Conclusion = components["schemas"]["Conclusion"];
type DaySentence = components["schemas"]["DaySentence"];
type Occupancy = components["schemas"]["Occupancy"];
type Sentence = components["schemas"]["Sentence"];

export function sentence(text: string, fields: Partial<Sentence> = {}): Sentence {
  return { kind: "busy", text, highlight: null, ...fields };
}

export function conclusionWith(fields: Partial<Conclusion>): Conclusion {
  return { all: null, weekday: null, weekend: null, ...fields };
}

export function daySentence(dow: number, text: string): DaySentence {
  return { dow, kind: "busy", text, highlight: null };
}

export function occupancyWith(avg_session_seconds: number | null): Occupancy {
  return {
    period: {
      start: "2026-11-30",
      end: "2026-12-27",
      weeks: 4,
      min_observable_weeks: 2,
      computed_at: "2026-12-28T04:07:00+09:00",
    },
    session_count: 110,
    avg_session_seconds,
    cells: [],
  };
}

export function charger(id: string, speed: Charger["speed"], output_kw: number | null): Charger {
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

/** The patterns of a station that has both speeds. */
export const BOTH_SPEEDS: Detail["by_speed"] = {
  fast: {
    charger_count: 2,
    conclusion: conclusionWith({ all: sentence("급속은 낮에 붐벼요") }),
    days: [daySentence(1, "급속의 월요일")],
    occupancy: occupancyWith(2100),
  },
  slow: {
    charger_count: 3,
    conclusion: conclusionWith({ all: sentence("완속은 밤에 붐벼요") }),
    days: [daySentence(1, "완속의 월요일")],
    occupancy: occupancyWith(52082),
  },
};

/**
 * A station with a name and chargers, about which the rest is not known or not special.
 * Each test states only the fields it is about.
 */
export function detailWith(fields: Partial<Detail> = {}): Detail {
  return {
    id: "ME000001",
    name: "강남구청 주차장",
    address: null,
    address_detail: null,
    location: null,
    lat: null,
    lng: null,
    sido_code: null,
    sigungu_code: null,
    facility: { code: null, label: null, detail_code: null },
    operator: { id: null, name: null, phone: null },
    opening_hours: null,
    free_parking: null,
    restricted: null,
    restriction: null,
    restriction_detail: null,
    note: null,
    charger_count: { total: 5, fast: 2, slow: 3 },
    output_kw: { min: 7, max: 100 },
    abnormal_count: 0,
    out_of_service: false,
    chargers: [
      charger("01", "fast", 50),
      charger("02", "fast", 100),
      charger("03", "slow", 7),
      charger("04", "slow", 7),
      charger("05", "slow", 7),
    ],
    now: { dow: 1, hour: 14 },
    conclusion: conclusionWith({ all: sentence("저녁 6시부터 밤 10시까지 붐벼요") }),
    days: [daySentence(1, "전체의 월요일")],
    occupancy: occupancyWith(3600),
    by_speed: { fast: null, slow: null },
    ...fields,
  };
}
