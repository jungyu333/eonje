// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { StationInfo } from "@/components/station/StationInfo";

import { detailWith } from "../../station/detail";

/** The rows as pairs of name and value; each value must belong to the name before it. */
function rowsOf(container: HTMLElement): (string | null)[][] {
  return Array.from(container.querySelectorAll("dl > div")).map((row) => {
    expect(Array.from(row.children).map((cell) => cell.tagName)).toEqual(["DT", "DD"]);
    return Array.from(row.children).map((cell) => cell.textContent);
  });
}

test("each known fact is a name with its value", () => {
  // GIVEN a station with an address and a location
  // WHEN the basic info is drawn
  const { container } = render(
    <StationInfo detail={detailWith({ address: "서울 강남구 1", location: "지하 2층" })} />,
  );

  // THEN the rows are there under one heading, and nothing is below them
  expect(screen.getByRole("heading", { level: 2, name: "기본 정보" })).toBeInTheDocument();
  expect(rowsOf(container)).toEqual([
    ["주소", "서울 강남구 1"],
    ["위치", "지하 2층"],
  ]);
  expect(container.querySelector("p")).toBeNull();
});

test("the note is below the rows, without the spaces around it", () => {
  // GIVEN a station with a note of its operator
  // WHEN the basic info is drawn
  const { container } = render(
    <StationInfo detail={detailWith({ address: "서울 강남구 1", note: "  공사 중  " })} />,
  );

  // THEN it follows the list
  const note = container.querySelector("p")!;
  expect(note.textContent).toBe("공사 중");
  expect(container.querySelector("dl")!.nextElementSibling).toBe(note);
});

test("a note alone is enough for the section", () => {
  // GIVEN a station about which only a note is known
  // WHEN the basic info is drawn
  render(<StationInfo detail={detailWith({ note: "공사 중" })} />);

  // THEN it is not lost
  expect(screen.getByRole("heading", { level: 2, name: "기본 정보" })).toBeInTheDocument();
  expect(screen.getByText("공사 중")).toBeInTheDocument();
});

test.each([null, "", "   "])("without rows and with the note %j there is no section", (note) => {
  // GIVEN a station about which nothing is known
  // WHEN the basic info is drawn
  const { container } = render(<StationInfo detail={detailWith({ note })} />);

  // THEN there is no heading over nothing
  expect(container).toBeEmptyDOMElement();
});
