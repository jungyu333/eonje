// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { Section } from "@/components/station/Section";

test("the title of a section is a heading that is heard and not seen", () => {
  // GIVEN a title and something to show
  // WHEN the section is drawn
  render(
    <Section title="기본 정보">
      <p>내용</p>
    </Section>,
  );

  // THEN a screen reader can jump to it, and it does not compete with the conclusion
  const heading = screen.getByRole("heading", { level: 2, name: "기본 정보" });
  expect(heading).toHaveClass("sr-only");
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
