/**
 * 하루 띠: 오늘의 0시부터 23시까지를 한 줄로 그린다 (web-design.md 7장 "하루 띠").
 *
 * 짙기는 API가 준 단계(1~5)를 그대로 칠한다. 단계가 없는 칸(`null`)과 띠가 통째로 없는 충전소는
 * 빗금이다: 빈 칸으로 두면 "비어 있음"으로 읽힌다. 비율을 읽어 단계를 다시 정하지 않는다.
 */

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);

/** 단계마다의 바탕. 클래스의 이름을 통째로 적어야 Tailwind가 만든다 (이어 붙인 이름은 찾지 못한다). */
const LEVEL_CLASS: Record<number, string> = {
  1: "bg-ramp-1",
  2: "bg-ramp-2",
  3: "bg-ramp-3",
  4: "bg-ramp-4",
  5: "bg-ramp-5",
};

/** 자료가 모자란 칸. */
const HATCH_CLASS = "bg-hatch";

export function DayStrip({
  levels,
  nowHour,
}: {
  /** 시간마다의 단계 24개. 띠를 그릴 것이 없는 충전소는 `null`이다. */
  levels: readonly (number | null)[] | null;
  /** 지금의 시(0~23). 그 칸에 값이 있으면 테두리를 두른다. */
  nowHour: number;
}) {
  return (
    // 띠는 한마디가 이미 말한 것의 그림이다. 읽어 주는 프로그램에는 감춘다
    <div aria-hidden="true">
      <div className="grid grid-cols-24 gap-heatmap-sm md:gap-heatmap">
        {HOURS.map((hour) => {
          const level = levels?.[hour] ?? null;
          // 모르는 단계(backend가 웹보다 새 버전이다)도 빗금이다: 틀린 짙기를 칠하지 않는다
          const fill = (level === null ? undefined : LEVEL_CLASS[level]) ?? HATCH_CLASS;
          // 값이 없는 칸은 지금이어도 두르지 않는다: 가리킬 값이 없고, 기록 없는 줄마다 네모가 되풀이된다
          const now =
            fill !== HATCH_CLASS && hour === nowHour
              ? " outline-2 -outline-offset-2 outline-now"
              : "";
          return <i key={hour} data-hour={hour} className={`block h-strip ${fill}${now}`} />;
        })}
      </div>
      <div className="mt-1 grid grid-cols-24 text-micro text-tertiary">
        {HOURS.map((hour) => (
          <span key={hour} className="whitespace-nowrap">
            {hour % 6 === 0 ? `${hour}시` : ""}
          </span>
        ))}
      </div>
    </div>
  );
}
