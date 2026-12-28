// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";

import type { components } from "@/api/schema";
import { StationRow } from "@/components/station/StationRow";
import { PENDING_SELF } from "@/components/ui/pending";

const pendingLink = vi.hoisted(() => ({ pending: false }));

vi.mock("next/link", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useLinkStatus: () => ({ pending: pendingLink.pending }),
}));

type Row = components["schemas"]["StationRow"];

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);

/** A station with a pattern to show; each test states only the fields it is about. */
function stationWith(fields: Partial<Row> = {}): Row {
  return {
    id: "ME000001",
    name: "강남구청 주차장",
    address: "서울 강남구 1",
    lat: 37.5172,
    lng: 127.0473,
    sigungu_code: "11680",
    facility: { code: "A0", label: "공공시설" },
    restricted: null,
    charger_count: { total: 10, fast: 2, slow: 8 },
    abnormal_count: 0,
    out_of_service: false,
    summary: { kind: "free", text: "보통 5대 비어 있어요" },
    occupancy: { today: HOURS.map(() => 0.1), today_levels: HOURS.map(() => 1) },
    ...fields,
  };
}

function cellAt(container: HTMLElement, hour: number): HTMLElement {
  const cell = container.querySelector<HTMLElement>(`i[data-hour="${hour}"]`);
  if (cell === null) throw new Error(`no cell for hour ${hour}`);
  return cell;
}

/** The hours of the strip cells that have the class. */
function hoursWith(container: HTMLElement, className: string): number[] {
  return Array.from(container.querySelectorAll<HTMLElement>("i"))
    .filter((cell) => cell.classList.contains(className))
    .map((cell) => Number(cell.dataset.hour));
}

beforeEach(() => {
  pendingLink.pending = false;
});

describe("link", () => {
  test.each([
    ["ME000001", "/stations/ME000001"],
    ["PL 1/2", "/stations/PL%201%2F2"],
  ])("the row of station %s is one link to %s", (id, href) => {
    // GIVEN a station whose ID may hold characters with a meaning in an address
    // WHEN its row is drawn
    render(<StationRow station={stationWith({ id })} nowHour={14} />);

    // THEN the row has a single link, to the detail page of that station
    expect(screen.getAllByRole("link").map((link) => link.getAttribute("href"))).toEqual([href]);
  });
});

describe("name and sentence", () => {
  test("the name and the sentence of the API are shown as they are", () => {
    // GIVEN a station with a name and a sentence
    const station = stationWith({
      name: "강남구청 주차장",
      summary: { kind: "free", text: "보통 5대 비어 있어요" },
    });

    // WHEN its row is drawn
    render(<StationRow station={station} nowHour={14} />);

    // THEN both are on the screen unchanged
    expect(screen.getByText("강남구청 주차장")).toBeInTheDocument();
    expect(screen.getByText("보통 5대 비어 있어요")).toBeInTheDocument();
  });

  test("a station without a name is called a station without a name", () => {
    // GIVEN a station whose name is not known
    // WHEN its row is drawn
    render(<StationRow station={stationWith({ name: null })} nowHour={14} />);

    // THEN the row still has something to read as a name
    expect(screen.getByText("이름 없는 충전소")).toBeInTheDocument();
  });

  test("the free sentence is bold and not faint", () => {
    // GIVEN a sentence that tells a pattern
    const station = stationWith({ summary: { kind: "free", text: "보통 5대 비어 있어요" } });

    // WHEN the row is drawn
    render(<StationRow station={station} nowHour={14} />);

    // THEN the sentence stands out
    const sentence = screen.getByText("보통 5대 비어 있어요");
    expect(sentence).toHaveClass("font-bold");
    expect(sentence).not.toHaveClass("text-tertiary");
  });

  test.each(["no_data", "out_of_service"] as const)(
    "the %s sentence is faint and not bold",
    (kind) => {
      // GIVEN a sentence that has no pattern to tell
      const station = stationWith({ summary: { kind, text: "알려 줄 패턴이 없어요" } });

      // WHEN the row is drawn
      render(<StationRow station={station} nowHour={14} />);

      // THEN the sentence steps back
      const sentence = screen.getByText("알려 줄 패턴이 없어요");
      expect(sentence).toHaveClass("text-tertiary");
      expect(sentence).not.toHaveClass("font-bold");
    },
  );
});

describe("chargers and address", () => {
  test.each([
    [{ total: 10, fast: 2, slow: 8 }, "급속 2대, 완속 8대"],
    [{ total: 2, fast: 2, slow: 0 }, "급속 2대"],
    [{ total: 8, fast: 0, slow: 8 }, "완속 8대"],
    [{ total: 3, fast: 0, slow: 0 }, "충전기 3대"],
    [{ total: 4, fast: 0, slow: 0 }, "충전기 4대"],
    [{ total: 5, fast: 2, slow: 0 }, "급속 2대, 그 밖 3대"],
    [{ total: 10, fast: 2, slow: 5 }, "급속 2대, 완속 5대, 그 밖 3대"],
    [{ total: 7, fast: 2, slow: 5 }, "급속 2대, 완속 5대"],
    // More fast chargers than chargers: a wrong answer must not turn into a negative count
    [{ total: 1, fast: 2, slow: 0 }, "급속 2대"],
  ])("the charger count %o reads as %s", (charger_count, text) => {
    // GIVEN a station with that many chargers, and no address after the count
    const station = stationWith({ charger_count, address: null });

    // WHEN its row is drawn
    render(<StationRow station={station} nowHour={14} />);

    // THEN the speeds it has are named and the rest is counted, or the total when no speed is known
    expect(screen.getByText(text)).toBeInTheDocument();
  });

  test("the address follows the chargers after a comma", () => {
    // GIVEN a station with an address
    const station = stationWith({
      charger_count: { total: 10, fast: 2, slow: 8 },
      address: "서울 강남구 1",
    });

    // WHEN its row is drawn
    render(<StationRow station={station} nowHour={14} />);

    // THEN the two are read as one line
    expect(screen.getByText("급속 2대, 완속 8대, 서울 강남구 1")).toBeInTheDocument();
  });

  test("without an address the line ends with the chargers and no comma", () => {
    // GIVEN a station whose address is not known
    const station = stationWith({
      charger_count: { total: 10, fast: 2, slow: 8 },
      address: null,
    });

    // WHEN its row is drawn
    render(<StationRow station={station} nowHour={14} />);

    // THEN nothing is left hanging after the count
    expect(screen.getByText(/^급속 2대/).textContent).toBe("급속 2대, 완속 8대");
  });
});

describe("restriction", () => {
  // The name of the station, and the two parts it is drawn in: the last letter goes with the lock
  const NAMES = [
    ["강남구청 주차장", "강남구청 주차", "장"],
    [null, "이름 없는 충전", "소"],
    ["가", "", "가"],
    // The last letter is two code units: half of it would be drawn as a broken letter
    ["주차장🔌", "주차장", "🔌"],
    // Letters of several code points: a lightning bolt with the invisible mark that colours it, a
    // syllable stored as its consonants and vowel, and three people joined into one family
    ["충전\u26A1\uFE0F", "충전", "\u26A1\uFE0F"],
    ["주차장".normalize("NFD"), "주차".normalize("NFD"), "장".normalize("NFD")],
    [
      "쉼터\u{1F468}\u200D\u{1F469}\u200D\u{1F467}",
      "쉼터",
      "\u{1F468}\u200D\u{1F469}\u200D\u{1F467}",
    ],
  ] as const;

  test.each(NAMES)(
    "a restricted station named %s has a lock that stays with its last letter",
    (name, before, last) => {
      // GIVEN a station not everyone may use
      // WHEN its row is drawn
      render(<StationRow station={stationWith({ name, restricted: true })} nowHour={14} />);

      // THEN the lock ends the name, in one piece with the last letter that no line break can split
      const lock = screen.getByRole("img", { name: "이용 제한" });
      const piece = lock.parentElement!;
      expect(piece).toHaveClass("whitespace-nowrap");
      expect(piece.lastChild).toBe(lock);
      expect(piece.textContent).toBe(`${last}\u00A0`);
      const paragraph = lock.closest("p")!;
      expect(paragraph.lastChild).toBe(piece);
      expect(
        Array.from(paragraph.childNodes)
          .slice(0, -1)
          .map((part) => part.textContent)
          .join(""),
      ).toBe(before);
    },
  );

  test.each(NAMES)(
    "the name %s of a restricted station still reads whole",
    (name, before, last) => {
      // GIVEN a restricted station, whose name is drawn in two parts
      const station = stationWith({ name, restricted: true });

      // WHEN its row is drawn
      render(<StationRow station={station} nowHour={14} />);

      // THEN no letter is lost or doubled, and one space keeps the name and the lock apart
      const paragraph = screen.getByRole("img", { name: "이용 제한" }).closest("p")!;
      expect(paragraph.textContent).toBe(`${before}${last}\u00A0`);
    },
  );

  test("the lock tells what it means when the pointer rests on it", () => {
    // GIVEN a restricted station
    // WHEN its row is drawn
    render(<StationRow station={stationWith({ restricted: true })} nowHour={14} />);

    // THEN the hover text is the same as the label
    expect(screen.getByRole("img", { name: "이용 제한" })).toHaveAttribute("title", "이용 제한");
  });

  test("the restriction is a drawing and not words on the screen", () => {
    // GIVEN a restricted station
    // WHEN its row is drawn
    const { container } = render(
      <StationRow station={stationWith({ restricted: true })} nowHour={14} />,
    );

    // THEN no text says it, and the drawing itself is not read next to its label
    expect(container).not.toHaveTextContent("이용 제한");
    const drawings = screen.getByRole("img", { name: "이용 제한" }).querySelectorAll("svg");
    expect(drawings).toHaveLength(1);
    expect(drawings[0]).toHaveAttribute("aria-hidden", "true");
  });

  test("the row of a restricted station is still one link, read with its name and restriction", () => {
    // GIVEN a restricted station
    // WHEN its row is drawn
    render(<StationRow station={stationWith({ restricted: true })} nowHour={14} />);

    // THEN the only link goes to the detail page and its name holds both
    const link = screen.getByRole("link");
    expect(link).toHaveAttribute("href", "/stations/ME000001");
    expect(link).toHaveAccessibleName(expect.stringContaining("강남구청 주차장"));
    expect(link).toHaveAccessibleName(expect.stringContaining("이용 제한"));
  });

  test("the restriction is read as a word of its own after the name", () => {
    // GIVEN a restricted station
    // WHEN its row is drawn
    render(<StationRow station={stationWith({ restricted: true })} nowHour={14} />);

    // THEN something separates the two in the name of the link
    expect(screen.getByRole("link")).toHaveAccessibleName(
      expect.stringMatching(/강남구청 주차장\s+이용 제한/),
    );
  });

  test.each([false, null])(
    "the name of a station whose restricted is %s is one text with nothing after it",
    (restricted) => {
      // GIVEN a station without a lock
      // WHEN its row is drawn
      render(<StationRow station={stationWith({ restricted })} nowHour={14} />);

      // THEN it is not split, and the space of the lock is not left behind
      const paragraph = screen.getByText("강남구청 주차장");
      expect(paragraph.textContent).toBe("강남구청 주차장");
      expect(paragraph.childElementCount).toBe(0);
    },
  );

  test.each([false, null])("a station whose restricted is %s is not marked", (restricted) => {
    // GIVEN a station open to everyone, or one we know nothing about
    // WHEN its row is drawn
    const { container } = render(<StationRow station={stationWith({ restricted })} nowHour={14} />);

    // THEN no restriction is claimed: no lock, and the words are in no text, label or title
    expect(screen.queryByRole("img", { name: "이용 제한" })).not.toBeInTheDocument();
    expect(container.innerHTML).not.toContain("이용 제한");
  });
});

describe("day strip", () => {
  test("the row has a strip of 24 cells unless it is told otherwise", () => {
    // GIVEN a row nobody said anything about the strip for
    // WHEN it is drawn
    const { container } = render(<StationRow station={stationWith()} nowHour={14} />);

    // THEN the whole day is there
    expect(container.querySelectorAll("[data-hour]")).toHaveLength(24);
  });

  test("without the strip neither its cells nor its hours are drawn", () => {
    // GIVEN a list that has no aggregate at all
    // WHEN the row is drawn without the strip
    const { container } = render(<StationRow station={stationWith()} nowHour={14} strip={false} />);

    // THEN no part of it is left
    expect(container.querySelectorAll("[data-hour]")).toHaveLength(0);
    expect(screen.queryByText(/^\d+시$/)).not.toBeInTheDocument();
  });

  test("without the strip the rest of the row stays", () => {
    // GIVEN a station with everything to say
    // WHEN the row is drawn without the strip
    render(<StationRow station={stationWith()} nowHour={14} strip={false} />);

    // THEN the name, the sentence, the chargers and address, and the link are there
    expect(screen.getByText("강남구청 주차장")).toBeInTheDocument();
    expect(screen.getByText("보통 5대 비어 있어요")).toBeInTheDocument();
    expect(screen.getByText("급속 2대, 완속 8대, 서울 강남구 1")).toBeInTheDocument();
    expect(screen.getByRole("link")).toHaveAttribute("href", "/stations/ME000001");
  });

  test("the cells follow the levels of today", () => {
    // GIVEN a day that starts at level 3 and stays at level 1 after it
    const today_levels = HOURS.map((hour) => (hour === 0 ? 3 : 1));
    const station = stationWith({ occupancy: { today: HOURS.map(() => 0.1), today_levels } });

    // WHEN the row is drawn
    const { container } = render(<StationRow station={station} nowHour={14} />);

    // THEN each level is painted in its own hour
    expect(cellAt(container, 0)).toHaveClass("bg-ramp-3");
    expect(hoursWith(container, "bg-ramp-1")).toEqual(HOURS.slice(1));
  });

  test("a station without occupancy has all 24 cells hatched", () => {
    // GIVEN a station with no aggregate
    // WHEN its row is drawn
    const { container } = render(
      <StationRow station={stationWith({ occupancy: null })} nowHour={14} />,
    );

    // THEN the strip is there and says nothing is known
    expect(hoursWith(container, "bg-hatch")).toEqual(HOURS);
  });

  test("a station out of service has all 24 cells hatched even when it has levels", () => {
    // GIVEN a dead station whose aggregate says it was never occupied
    const station = stationWith({
      out_of_service: true,
      occupancy: { today: HOURS.map(() => 0), today_levels: HOURS.map(() => 1) },
    });

    // WHEN its row is drawn
    const { container } = render(<StationRow station={station} nowHour={14} />);

    // THEN it is not painted as a free station
    expect(hoursWith(container, "bg-hatch")).toEqual(HOURS);
  });

  test("the current hour is outlined in the strip", () => {
    // GIVEN the hour of the list response
    // WHEN the row is drawn
    const { container } = render(<StationRow station={stationWith()} nowHour={7} />);

    // THEN the cell of that hour is the outlined one
    expect(hoursWith(container, "outline-now")).toEqual([7]);
  });
});

describe("waiting for the detail page", () => {
  test("the row can be dimmed by its own mark, and has none at rest", () => {
    // GIVEN a row nobody has pressed
    // WHEN it is drawn
    render(<StationRow station={stationWith()} nowHour={14} />);

    // THEN the classes that look for the mark are on the link, and they find nothing
    expect(screen.getByRole("link")).toHaveClass(PENDING_SELF);
    expect(screen.getByRole("link").querySelector("[data-pending]")).toBeNull();
  });

  test("a row that waits marks itself and not the whole list", () => {
    // GIVEN a pressed row whose detail page has not arrived
    pendingLink.pending = true;

    // WHEN it is drawn
    render(<StationRow station={stationWith()} nowHour={14} />);

    // THEN the other rows stay as they are
    const marks = screen.getByRole("link").querySelectorAll("[data-pending]");
    expect(marks).toHaveLength(1);
    expect(marks[0]).toHaveAttribute("data-pending", "self");
  });
});
