// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import MyPage, { metadata } from "@/app/my/page";
import { recordVisit } from "@/recents/store";

beforeEach(() => {
  // A light device; jsdom has no matchMedia
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

test("a first visitor sees the name of the screen, the theme button and the empty message", () => {
  // GIVEN nothing stored
  // WHEN the screen is drawn
  const { container } = render(<MyPage />);

  // THEN it is a finished screen, and the source of the data is told where data is shown
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("내 충전소");
  expect(metadata.title).toBe("내 충전소");
  expect(screen.getByRole("button", { name: "어둡게 보기" })).toBeInTheDocument();
  expect(
    screen.getByRole("heading", { level: 2, name: "최근 본 충전소가 여기에 모여요" }),
  ).toBeInTheDocument();
  expect(container).not.toHaveTextContent("준비 중입니다.");
  expect(screen.queryByText(/^자료:/)).not.toBeInTheDocument();
});

test("a visitor who comes back finds the stations", () => {
  // GIVEN a station opened before
  recordVisit({ id: "ME000001", name: "강남구청 주차장", address: null });

  // WHEN the screen is drawn
  render(<MyPage />);

  // THEN it can be opened again
  expect(screen.getByRole("link", { name: "강남구청 주차장" })).toHaveAttribute(
    "href",
    "/stations/ME000001",
  );
});
