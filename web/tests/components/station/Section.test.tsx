// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { Section } from "@/components/station/Section";

test("a section with a title has it as a second-level heading above its content", () => {
  // GIVEN a title and something to show
  // WHEN the section is drawn
  render(
    <Section title="기본 정보">
      <p>내용</p>
    </Section>,
  );

  // THEN the heading comes first
  const heading = screen.getByRole("heading", { level: 2, name: "기본 정보" });
  expect(heading.nextElementSibling).toBe(screen.getByText("내용"));
});

test("a section without a title has no heading", () => {
  // GIVEN something to show that speaks for itself
  // WHEN the section is drawn
  render(
    <Section>
      <p>내용</p>
    </Section>,
  );

  // THEN there is no empty heading for a screen reader to stop at
  expect(screen.queryByRole("heading")).not.toBeInTheDocument();
  expect(screen.getByText("내용")).toBeInTheDocument();
});
