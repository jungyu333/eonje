// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { PENDING_GROUP, PENDING_LIST } from "@/components/ui/pending";
import type { SearchParams } from "@/find/conditions";
import { RECENTS_STORAGE_KEY } from "@/recents/store";

import {
  BOTH_SPEEDS,
  conclusionWith,
  type Detail,
  detailWith,
  occupancyWith,
  sentence,
} from "../../station/detail";

const { notFound } = vi.hoisted(() => ({ notFound: vi.fn<() => never>() }));
vi.mock("next/navigation", () => ({
  notFound,
  usePathname: () => "/stations/ME000001",
  useRouter: () => ({ back: () => {} }),
}));

/** The name of the heatmap. The folded sentences below it are a group too, without a name. */
const PICTURE = /^요일과 시간의 그림/;

/** The line the license of the data asks for. */
const SOURCE = "자료: 한국환경공단 전기자동차 충전소 정보";

/** The addresses the page asked the backend for. */
let called: URL[];

/** A backend that gives the same answer to everything. */
function serve(answer: () => Response) {
  vi.stubGlobal("fetch", async (request: Request) => {
    called.push(new URL(request.url));
    return answer();
  });
}

function serveStation(fields: Partial<Detail> = {}) {
  serve(() => Response.json({ code: 200, message: "OK", data: detailWith(fields) }));
}

function serveFailure(status: number, reason: string) {
  serve(() => Response.json({ code: status, message: "Failed.", data: { reason } }, { status }));
}

function serveNothing() {
  vi.stubGlobal("fetch", async () => {
    throw new TypeError("fetch failed");
  });
}

/** What the page gives back for an address: something to draw, or a rejection. */
async function stationPage(searchParams: SearchParams = {}, id = "ME000001") {
  const { default: StationPage } = await import("@/app/stations/[id]/page");
  return StationPage({
    params: Promise.resolve({ id }),
    searchParams: Promise.resolve(searchParams),
  });
}

async function metadata() {
  const { generateMetadata } = await import("@/app/stations/[id]/page");
  return generateMetadata({
    params: Promise.resolve({ id: "ME000001" }),
    searchParams: Promise.resolve({}),
  });
}

beforeEach(() => {
  called = [];
  // The real one also throws, so that nothing after it runs
  notFound.mockReset().mockImplementation(() => {
    throw new Error("not found");
  });
  // Failures are logged on purpose; keep them out of the test output
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.stubEnv("API_BASE_URL", "http://backend.test:8000");
  // The client is built once per module load and keeps the address of that moment
  vi.resetModules();
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  window.localStorage.clear();
});

describe("the call", () => {
  test.each([
    ["ME000001", "/v1/stations/ME000001"],
    ["HM00022%33", "/v1/stations/HM000223"],
    ["A%20B", "/v1/stations/A%20B"],
    ["PL%201%2F2", "/v1/stations/PL%201%2F2"],
    // An encoded percent sign: decoding twice would make another ID of it
    ["A%2541", "/v1/stations/A%2541"],
    // Cannot be decoded: it is sent as the text it is
    ["%E0%A4%A", "/v1/stations/%25E0%25A4%25A"],
  ])("the ID %s of the address is asked for once at %s", async (id, path) => {
    // GIVEN a backend that works, and Next, which hands over a part of the address still encoded
    serveStation();

    // WHEN the page is opened
    await stationPage({ speed: "fast" }, id);

    // THEN the ID is one part of the path, and the speed stays in the web app
    expect(called.map((url) => url.pathname + url.search)).toEqual([path]);
  });
});

describe("a station", () => {
  test("the name, the conclusion, the pattern, the chargers and the info are drawn in order", async () => {
    // GIVEN a station with something to say in every section
    serveStation({ address: "서울 강남구 1", sigungu_code: "11680" });

    // WHEN the page is opened
    const { container } = render(await stationPage());

    // THEN the conclusion comes before what it is based on
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("강남구청 주차장");
    expect(screen.getAllByRole("heading", { level: 2 }).map((item) => item.textContent)).toEqual([
      "요일과 시간",
      "충전기 5대",
      "기본 정보",
    ]);
    const text = container.textContent!;
    expect(text).toContain("저녁 6시부터 밤 10시까지 붐벼요");
    expect(text.indexOf("저녁 6시부터 밤 10시까지 붐벼요")).toBeLessThan(
      text.indexOf("요일과 시간"),
    );
    expect(screen.getByText("전체의 월요일")).toBeInTheDocument();
    expect(notFound).not.toHaveBeenCalled();
  });

  test.each([
    [1, "평일은 저녁에 붐벼요"],
    [2, "평일은 저녁에 붐벼요"],
    [3, "평일은 저녁에 붐벼요"],
    [4, "평일은 저녁에 붐벼요"],
    [5, "평일은 저녁에 붐벼요"],
    [6, "주말은 낮에 붐벼요"],
    [7, "주말은 낮에 붐벼요"],
  ])("on day %i of the answer the conclusion is %s", async (dow, text) => {
    // GIVEN a station whose weekdays and weekends differ
    serveStation({
      now: { dow, hour: 14 },
      conclusion: conclusionWith({
        weekday: sentence("평일은 저녁에 붐벼요"),
        weekend: sentence("주말은 낮에 붐벼요"),
      }),
    });

    // WHEN the page is opened
    const { container } = render(await stationPage());

    // THEN only today's side is said, whatever the clock of this machine says
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(container.textContent!.match(/(평일|주말)은/g)).toHaveLength(1);
  });

  test.each([1, 7])("one sentence for every day is said on day %i", async (dow) => {
    // GIVEN a station whose weekdays and weekends are alike
    serveStation({
      now: { dow, hour: 14 },
      conclusion: conclusionWith({ all: sentence("거의 늘 여유 있어요") }),
    });

    // WHEN the page is opened
    render(await stationPage());

    // THEN it is the conclusion
    expect(screen.getByText("거의 늘 여유 있어요")).toBeInTheDocument();
  });

  test("without a conclusion the rest is still there", async () => {
    // GIVEN an answer that has no sentence at all
    serveStation({ conclusion: conclusionWith({}) });

    // WHEN the page is opened
    render(await stationPage());

    // THEN the screen does not break
    expect(screen.getByRole("heading", { level: 2, name: "충전기 5대" })).toBeInTheDocument();
  });
});

describe("a restricted station", () => {
  test("the screen says once who may use it, and not in the words of the operator", async () => {
    // GIVEN a station with a restriction
    serveStation({
      restricted: true,
      restriction: { kind: "residents", text: "거주자만 이용할 수 있어요" },
      restriction_detail: "거주자외 출입제한",
    });

    // WHEN it is opened
    const { container } = render(await stationPage());

    // THEN the sentence of the API is there, and the text it was made of is not
    expect(screen.getAllByText("거주자만 이용할 수 있어요")).toHaveLength(1);
    expect(container.innerHTML).not.toContain("출입제한");
  });
});

describe("the top row", () => {
  const PLACE = { lat: 37.5172, lng: 127.0413 };

  /** What can be pressed before the name of the station, in order. */
  function topRow(): (string | null)[] {
    const title = screen.getByRole("heading", { level: 1 });
    return Array.from(document.querySelectorAll("a, button"))
      .filter(
        (element) => element.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING,
      )
      .map((element) => element.getAttribute("aria-label") ?? element.textContent);
  }

  test.each<[string, Partial<Detail>]>([
    ["a station", {}],
    ["a dead station", { out_of_service: true }],
  ])(
    "%s with a place has the way back, the directions and the share button",
    async (_case, fields) => {
      // GIVEN a station whose place is known
      serveStation({ ...PLACE, ...fields });

      // WHEN the page is opened
      render(await stationPage());

      // THEN they come before its name
      expect(topRow()).toEqual(["뒤로", "길찾기", "공유"]);
    },
  );

  test("the directions open the map in a tab of its own", async () => {
    // GIVEN a station whose place is known
    serveStation(PLACE);

    // WHEN the page is opened
    render(await stationPage());

    // THEN the map gets the place and no hold on this page
    const link = screen.getByRole("link", { name: "길찾기" });
    expect(link.getAttribute("href")).toMatch(
      /^https:\/\/map\.kakao\.com\/link\/to\/.+,37\.5172,127\.0413$/,
    );
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")!.split(" ")).toContain("noopener");
  });

  test.each<[string, Partial<Detail>]>([
    ["no place", {}],
    ["half a place", { lat: 37.5172, lng: null }],
  ])("a station with %s has no directions, and can still be shared", async (_case, fields) => {
    // GIVEN a station that cannot be put on a map
    serveStation(fields);

    // WHEN the page is opened
    render(await stationPage());

    // THEN nobody is sent to a wrong place
    expect(topRow()).toEqual(["뒤로", "공유"]);
  });
});

describe("the chosen speed", () => {
  test("a station with both speeds shows the fast ones", async () => {
    // GIVEN a station with a pattern for each speed
    serveStation({ by_speed: BOTH_SPEEDS });

    // WHEN it is opened for the fast chargers
    const { container } = render(await stationPage({ speed: "fast" }));

    // THEN the facts, the conclusion, the stay and the days are all theirs
    expect(screen.getByText("급속 2대, 50~100kW")).toBeInTheDocument();
    expect(screen.getByText("급속은 낮에 붐벼요")).toBeInTheDocument();
    expect(screen.getByText("한번 자리가 차면 보통 40분쯤 뒤에 비어요.")).toBeInTheDocument();
    expect(screen.getByText("급속의 월요일")).toBeInTheDocument();
    expect(container).not.toHaveTextContent("저녁 6시부터 밤 10시까지 붐벼요");
    expect(container).not.toHaveTextContent("전체의 월요일");
  });

  test("a station without the switch shows the whole of it", async () => {
    // GIVEN a station with a pattern for the fast chargers only
    serveStation({ by_speed: { fast: BOTH_SPEEDS.fast, slow: null } });

    // WHEN an address written by hand asks for them
    const { container } = render(await stationPage({ speed: "fast" }));

    // THEN there is nothing to choose, and the station speaks for itself
    expect(screen.getByText("급속 2대, 완속 3대, 7~100kW")).toBeInTheDocument();
    expect(screen.getByText("저녁 6시부터 밤 10시까지 붐벼요")).toBeInTheDocument();
    expect(container).not.toHaveTextContent("급속은 낮에 붐벼요");
  });
});

describe("the switch of the speeds", () => {
  test.each<[string, SearchParams, string]>([
    ["no speed", {}, "전체"],
    ["the fast chargers", { speed: "fast" }, "급속"],
    ["the slow chargers", { speed: "slow" }, "완속"],
  ])("an address for %s has it with that one current", async (_case, searchParams, name) => {
    // GIVEN a station with a pattern for each speed
    serveStation({ by_speed: BOTH_SPEEDS });

    // WHEN the page is opened
    render(await stationPage(searchParams));

    // THEN the switch shows what the rest of the screen is about
    const current = within(screen.getByRole("navigation", { name: "충전기 종류" })).getAllByRole(
      "link",
      { current: true },
    );
    expect(current.map((link) => link.textContent)).toEqual([name]);
  });

  test.each<[string, Partial<Detail>]>([
    ["fast chargers only", { by_speed: { fast: BOTH_SPEEDS.fast, slow: null } }],
    ["slow chargers only", { by_speed: { fast: null, slow: BOTH_SPEEDS.slow } }],
    ["no pattern", {}],
    ["both speeds but none that works", { by_speed: BOTH_SPEEDS, out_of_service: true }],
  ])("a station with %s has none", async (_case, fields) => {
    // GIVEN a station with nothing to choose between
    serveStation(fields);

    // WHEN the page is opened for a speed
    render(await stationPage({ speed: "fast" }));

    // THEN there is no switch
    expect(screen.queryByRole("navigation", { name: "충전기 종류" })).not.toBeInTheDocument();
  });

  test("while it waits the conclusion and the picture are dimmed, the switch is not", async () => {
    // GIVEN a station with a pattern for each speed
    serveStation({ by_speed: BOTH_SPEEDS });

    // WHEN the page is opened
    const { container } = render(await stationPage());

    // THEN what the answer will replace is in the dimmed part, and the switch is where it is seen from
    const withAll = (classes: string) =>
      Array.from(container.querySelectorAll<HTMLElement>("*")).filter((element) =>
        classes.split(" ").every((name) => element.classList.contains(name)),
      );
    const [group, ...otherGroups] = withAll(PENDING_GROUP);
    const [dimmed, ...otherDimmed] = withAll(PENDING_LIST);
    expect([otherGroups, otherDimmed]).toEqual([[], []]);
    expect(dimmed).toContainElement(screen.getByText("저녁 6시부터 밤 10시까지 붐벼요"));
    expect(dimmed).toContainElement(screen.getByRole("group", { name: PICTURE }));
    const speeds = screen.getByRole("navigation", { name: "충전기 종류" });
    expect(dimmed).not.toContainElement(speeds);
    expect(group).toContainElement(speeds);
    expect(group).toContainElement(dimmed!);
  });
});

describe("a dead station", () => {
  test("the screen says once that every charger is broken", async () => {
    // GIVEN a dead station, every charger of which is counted as broken
    serveStation({
      out_of_service: true,
      abnormal_count: 5,
      conclusion: conclusionWith({
        all: sentence("지금은 충전기가 모두 고장 상태예요", { kind: "out_of_service" }),
      }),
    });

    // WHEN it is opened
    const { container } = render(await stationPage());

    // THEN the conclusion says it, and the chargers below do not say it again
    expect(screen.getAllByText("지금은 충전기가 모두 고장 상태예요")).toHaveLength(1);
    expect(container).not.toHaveTextContent("고장이에요");
    expect(screen.getByRole("heading", { level: 2, name: "충전기 5대" })).toBeInTheDocument();
  });

  test("an address for one speed shows the whole of it", async () => {
    // GIVEN a dead station with a pattern for each speed
    serveStation({
      out_of_service: true,
      by_speed: BOTH_SPEEDS,
      conclusion: conclusionWith({
        all: sentence("지금은 충전기가 모두 고장 상태예요", { kind: "out_of_service" }),
      }),
    });

    // WHEN it is opened for the fast chargers
    const { container } = render(await stationPage({ speed: "fast" }));

    // THEN the head counts every charger, and the conclusion is that of the station
    expect(screen.getByText("급속 2대, 완속 3대, 7~100kW")).toBeInTheDocument();
    expect(screen.getByText("지금은 충전기가 모두 고장 상태예요")).toBeInTheDocument();
    expect(container).not.toHaveTextContent("급속은 낮에 붐벼요");
  });
});

describe("the pattern section", () => {
  test.each<[string, Partial<Detail>, SearchParams]>([
    ["out of service", { out_of_service: true }, {}],
    [
      "out of service, for one speed",
      { out_of_service: true, by_speed: BOTH_SPEEDS },
      { speed: "fast" },
    ],
    ["without an aggregate", { occupancy: null, days: null }, {}],
  ])("a station %s has none", async (_case, fields, searchParams) => {
    // GIVEN a station whose pattern is missing or would read as free
    serveStation(fields);

    // WHEN the page is opened
    const { container } = render(await stationPage(searchParams));

    // THEN neither the section nor a part of it is there, and the chargers still are
    expect(screen.queryByRole("heading", { name: "요일과 시간" })).not.toBeInTheDocument();
    expect(screen.queryByRole("group")).not.toBeInTheDocument();
    expect(screen.queryByText("기록 부족")).not.toBeInTheDocument();
    expect(container.querySelector("details")).toBeNull();
    expect(container).not.toHaveTextContent("한번 자리가 차면");
    expect(screen.getByRole("heading", { level: 2, name: "충전기 5대" })).toBeInTheDocument();
  });

  test("the picture starts at now and its legend tells the period", async () => {
    // GIVEN a station with one cell that has something to say, at the time of the answer
    const pattern = occupancyWith(3600);
    pattern.cells = [
      {
        dow: 3,
        hour: 18,
        rate: 0.6,
        level: 4,
        free_text: "보통 5대 중 2대가 비어 있어요",
        insufficient: false,
        observable_weeks: 4,
        session_count: 9,
        avg_session_seconds: 3600,
      },
    ];
    serveStation({ now: { dow: 3, hour: 18 }, occupancy: pattern });

    // WHEN the page is opened
    render(await stationPage());

    // THEN both are in the section, and the cell is at its place in the week
    const section = screen.getByRole("heading", { level: 2, name: "요일과 시간" }).parentElement!;
    const picture = within(section).getByRole("group", { name: PICTURE });
    expect(picture.querySelector('[data-slot="3-18"]')).toHaveClass("bg-ramp-4");
    expect(picture.querySelectorAll(".bg-hatch")).toHaveLength(167);
    expect(within(section).getByText("수요일 저녁 6시")).toBeInTheDocument();
    expect(within(section).getByText("보통 5대 중 2대가 비어 있어요")).toBeInTheDocument();
    expect(within(section).getByText("기록 부족")).toBeInTheDocument();
    expect(within(section).getByText("11월 30일 ~ 12월 27일")).toBeInTheDocument();
  });

  test("the info button tells about the picture, and the source once more", async () => {
    // GIVEN a station with a pattern, whose page ends with the source
    serveStation();
    render(await stationPage());
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    expect(screen.getAllByText(SOURCE)).toHaveLength(1);

    // WHEN the button in the legend is pressed
    fireEvent.click(screen.getByRole("button", { name: "이 그림에 대해" }));

    // THEN the note has both, with the weeks of the aggregate
    const note = screen.getByRole("note");
    expect(within(note).getByText(SOURCE)).toBeInTheDocument();
    expect(note).toHaveTextContent(`지난 ${occupancyWith(3600).period.weeks}주 동안`);
    expect(screen.getAllByText(SOURCE)).toHaveLength(2);
  });

  test("the stay is a sentence with a full stop", async () => {
    // GIVEN a station whose sessions last fourteen hours and a half
    serveStation({ occupancy: occupancyWith(52082) });

    // WHEN the page is opened
    render(await stationPage());

    // THEN it is said in hours
    expect(screen.getByText("한번 자리가 차면 보통 14시간쯤 뒤에 비어요.")).toBeInTheDocument();
  });

  test("without sessions nothing is said about the stay", async () => {
    // GIVEN a station that was observed but never occupied
    serveStation({ occupancy: occupancyWith(null) });

    // WHEN the page is opened
    const { container } = render(await stationPage());

    // THEN the section is there without that line, and without a stray full stop
    expect(screen.getByRole("heading", { level: 2, name: "요일과 시간" })).toBeInTheDocument();
    expect(container).not.toHaveTextContent("한번 자리가 차면");
    expect(screen.queryByText(".")).not.toBeInTheDocument();
  });
});

describe("the way on", () => {
  test("a station with an area links to the others in it", async () => {
    // GIVEN a station whose area is known
    serveStation({ sigungu_code: "11680" });

    // WHEN the page is opened
    render(await stationPage());

    // THEN the link is the find screen with that filter
    expect(screen.getByRole("link", { name: "이 동네의 다른 충전소" })).toHaveAttribute(
      "href",
      "/?sigungu_code=11680",
    );
  });

  test("a station without an area has no such link", async () => {
    // GIVEN a station whose area is not known
    serveStation({ sigungu_code: null });

    // WHEN the page is opened
    render(await stationPage());

    // THEN it does not lead to a list of everything
    expect(screen.queryByRole("link", { name: /이 동네/ })).not.toBeInTheDocument();
  });
});

describe("the source of the data", () => {
  test.each<[string, Partial<Detail>, boolean]>([
    ["a station with a pattern", {}, true],
    ["a station without an aggregate", { occupancy: null, days: null }, false],
    ["a dead station", { out_of_service: true }, false],
  ])("%s has it once", async (_case, fields, picture) => {
    // GIVEN a station, with a picture and its info button or without
    serveStation(fields);

    // WHEN the page is opened
    render(await stationPage());

    // THEN the line does not depend on the picture
    expect(screen.queryAllByRole("button", { name: "이 그림에 대해" })).toHaveLength(
      picture ? 1 : 0,
    );
    expect(screen.getAllByText(SOURCE)).toHaveLength(1);
  });

  test.each<[string, string | null]>([
    ["with the link to its area", "11680"],
    ["without that link", null],
  ])("%s it is the last thing on the page", async (_case, sigungu_code) => {
    // GIVEN a station with basic info
    serveStation({ address: "학동로 426", opening_hours: "24시간", sigungu_code });

    // WHEN the page is opened
    render(await stationPage());

    // THEN it follows everything else
    const line = screen.getByText(SOURCE);
    const before = [
      screen.getByRole("heading", { level: 2, name: "기본 정보" }),
      screen.getByText("24시간"),
      ...screen.queryAllByRole("link", { name: "이 동네의 다른 충전소" }),
    ];
    expect(before).toHaveLength(sigungu_code === null ? 2 : 3);
    for (const element of before) {
      expect(element.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    expect(screen.getByRole("article").lastElementChild).toBe(line);
  });
});

describe("the recent stations", () => {
  /** What the browser holds, or null when nothing was written. */
  function stored(): unknown {
    return JSON.parse(window.localStorage.getItem(RECENTS_STORAGE_KEY) ?? "null");
  }

  test.each<[string, Partial<Detail>]>([
    ["a station", {}],
    ["a dead station", { out_of_service: true }],
  ])("%s that was opened is recorded", async (_case, fields) => {
    // GIVEN a station the API knows
    serveStation({ id: "HM000223", name: "강남구청", address: "학동로 426", ...fields });

    // WHEN the page is opened
    render(await stationPage({}, "HM000223"));

    // THEN it can be found again
    expect(stored()).toEqual([{ id: "HM000223", name: "강남구청", address: "학동로 426" }]);
  });

  test.each<[string, () => void]>([
    ["a missing station", () => serveFailure(404, "station_not_found")],
    ["a failing backend", () => serveFailure(500, "server_error")],
  ])("%s is not recorded", async (_case, prepare) => {
    // GIVEN an answer without a station
    prepare();

    // WHEN the page is opened
    await expect(stationPage()).rejects.toThrow();

    // THEN nothing is written
    expect(stored()).toBeNull();
  });
});

describe("failures", () => {
  test("a station the API does not know is not found", async () => {
    // GIVEN a backend that has no such station
    serveFailure(404, "station_not_found");

    // WHEN the page is opened
    // THEN Next is told, and the error screen is not used
    await expect(stationPage()).rejects.toThrow("not found");
    expect(notFound).toHaveBeenCalledTimes(1);
  });

  test.each([
    [500, "server_error"],
    [404, "not_found"],
  ])("a %i for the reason %s is thrown", async (status, reason) => {
    // GIVEN a backend that fails in another way, even with the same status
    serveFailure(status, reason);

    // WHEN the page is opened
    // THEN the error screen gets it: the station may well exist
    await expect(stationPage()).rejects.toMatchObject({ name: "ApiFailure", status, reason });
    expect(notFound).not.toHaveBeenCalled();
  });

  test("a backend that cannot be reached is thrown as unreachable", async () => {
    // GIVEN no connection to the backend
    serveNothing();

    // WHEN the page is opened
    // THEN the failure has no status
    await expect(stationPage()).rejects.toMatchObject({
      name: "ApiFailure",
      status: null,
      reason: "unreachable",
    });
    expect(notFound).not.toHaveBeenCalled();
  });
});

describe("the title", () => {
  test.each([
    ["강남구청 주차장", "강남구청 주차장"],
    [null, "이름 없는 충전소"],
  ])("a station named %j is titled %s", async (name, title) => {
    // GIVEN a station whose name may not be known
    serveStation({ name });

    // WHEN the title is asked for
    // THEN the tab says the same as the main heading
    expect(await metadata()).toStrictEqual({ title });
  });

  test("a station the API does not know is titled as missing", async () => {
    // GIVEN a backend that has no such station
    serveFailure(404, "station_not_found");

    // WHEN the title is asked for
    // THEN it says so, and leaves it to the page to stop
    expect(await metadata()).toStrictEqual({ title: "이 충전소를 찾을 수 없어요" });
    expect(notFound).not.toHaveBeenCalled();
  });

  test.each([
    ["a server error", () => serveFailure(500, "server_error")],
    ["an address that is not there", () => serveFailure(404, "not_found")],
    ["no answer", serveNothing],
  ])("%s leaves the title as it is", async (_case, fail) => {
    // GIVEN a backend that fails
    fail();

    // WHEN the title is asked for
    // THEN nothing is claimed about the station, and nothing is thrown before the page does
    expect(await metadata()).toStrictEqual({});
  });
});
