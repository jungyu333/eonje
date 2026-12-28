import type { components } from "@/api/schema";

import { FaultLine } from "./FaultLine";

type Sentence = components["schemas"]["Sentence"];

/**
 * 결론 문장 (web-design.md 4장 "시안", 7장 "데이터 그림의 규칙"). 한 문장이고, 패턴을 말하는 문장은
 * 화면에서 가장 큰 글자다. 문장은 API의 것 그대로다. 말한 때(`highlight`)에 밑줄이 깔린다.
 *
 * 패턴을 말하지 못하는 문장은 다르게 그린다. 기록 없음은 작게 적는다: 큰 글자로 외칠 말이 아니다.
 * 모두 고장은 충전기 구역의 고장 줄과 같은 살구 바탕의 줄이다: 가지 말라는 말이라 작은 글자로
 * 두지 않고, 이 화면에서 한 번만 말한다 (충전기 구역은 죽은 충전소에 그 줄을 그리지 않는다).
 */
export function Conclusion({ sentence }: { sentence: Sentence }) {
  if (sentence.kind === "out_of_service") {
    return <FaultLine>{sentence.text}</FaultLine>;
  }
  return (
    <p
      className={
        sentence.kind === "no_data"
          ? "text-heading leading-tight font-heavy break-keep md:text-title md:tracking-snug"
          : "text-display-sm leading-tight font-heavy tracking-snug break-keep md:text-display md:tracking-tight"
      }
    >
      {marked(sentence)}
    </p>
  );
}

/** 문장을 밑줄 칠 부분의 앞, 그 부분, 뒤로 나눈다. 그 부분이 문장에 없으면 문장 그대로다. */
function marked({ text, highlight }: Sentence) {
  const at = highlight === null || highlight === "" ? -1 : text.indexOf(highlight);
  if (highlight === null || at < 0) {
    return text;
  }
  return (
    <>
      {text.slice(0, at)}
      <span className="bg-underline">{highlight}</span>
      {text.slice(at + highlight.length)}
    </>
  );
}
