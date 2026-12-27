import type { components } from "@/api/schema";

type Sentence = components["schemas"]["Sentence"];

/**
 * 결론 문장 (web-design.md 4장 "시안", 7장 "데이터 그림의 규칙"). 한 문장이고 화면에서 가장 큰 글자다.
 * 문장은 API의 것 그대로다. 말한 때(`highlight`)에 밑줄이 깔린다.
 *
 * 패턴을 말하지 못하는 문장(기록 없음, 모두 고장)은 작게 적는다: 큰 글자로 외칠 말이 아니다.
 */
export function Conclusion({ sentence }: { sentence: Sentence }) {
  const minor = sentence.kind === "no_data" || sentence.kind === "out_of_service";
  return (
    <p
      className={
        minor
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
