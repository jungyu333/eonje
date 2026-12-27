import type { ReactNode } from "react";

/**
 * 상세의 한 구역 (web-design.md 4장 "시안"): 위의 가는 선이 구역을 가른다.
 *
 * 제목은 화면에 보이지 않는다. 구역마다 굵은 제목이 있으면 결론 문장보다 제목들이 먼저 읽혔고,
 * 구역의 내용(그림, 충전기의 줄, 이름이 붙은 정보)이 무엇인지는 제목 없이도 보인다.
 * 읽어 주는 프로그램에는 남긴다: 제목으로 건너뛰며 듣는 사람에게는 이것이 목차다.
 * 제목이 없는 구역도 있다 (맨 아래의 "이 동네의 다른 충전소").
 */
export function Section({ title, children }: { title?: ReactNode; children: ReactNode }) {
  return (
    <section className="mt-4 border-t pt-4 md:mt-5 md:pt-5">
      {title !== undefined && <h2 className="sr-only">{title}</h2>}
      {children}
    </section>
  );
}
