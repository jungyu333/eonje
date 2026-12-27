"use client";

import Link from "next/link";
import { useId, useState } from "react";

import { PILL } from "@/components/ui/button";
import { PendingMark } from "@/components/ui/PendingMark";
import { type Conditions, findHref, listValues, withCondition } from "@/find/conditions";

import { type Option, OptionList } from "./OptionList";

type Picker = "sigungu_code" | "facility";

/** 펼치는 목록의 이름. 알약과 목록이 함께 쓴다. */
const PICKER_NAME: Record<Picker, string> = { sigungu_code: "지역", facility: "시설" };

/**
 * 필터 줄 (web-design.md 4장 "와이어프레임"): 지역, 급속, 완속, 누구나 쓸 수 있는 곳만, 시설.
 *
 * 필터는 상태가 아니라 다음 주소로 가는 링크다 (design.md 9장 "찾기 화면"). 이 부품이 브라우저에서
 * 도는 까닭은 하나다: 지역과 시설의 목록을 펼치고 접는다. 목록은 줄 아래에 펼쳐진다.
 *
 * 줄을 골라도 그 자리에서 닫지 않는다: 닫으면 누른 링크가 사라져 기다리는 중임을 알릴 수 없다
 * (`ui/pending.ts`). 새 목록이 오면 닫힌다: 펼친 것을 그때의 주소와 함께 기억하고, 주소가 달라지면
 * 닫힌 것으로 본다. 이 부품을 `key`로 새로 그리지 않는다: 방금 누른 필터에서 키보드 초점이 사라진다.
 */
export function FilterBar({
  conditions,
  districts,
  facilities,
}: {
  conditions: Conditions;
  districts: readonly Option[];
  facilities: readonly Option[];
}) {
  // 펼친 목록을 그때의 주소와 함께 기억한다: 주소가 바뀌면(새 목록이 오면) 닫힌 것으로 본다
  const here = findHref(conditions);
  const [opened, setOpened] = useState<{ picker: Picker; href: string } | null>(null);
  // 주소가 달라졌으면 잊는다. 남겨 두면 그 주소로 돌아왔을 때 누르지 않은 목록이 저절로 펼쳐진다
  if (opened !== null && opened.href !== here) {
    setOpened(null);
  }
  const open = opened?.href === here ? opened.picker : null;
  const panelId = useId();
  const options = { sigungu_code: districts, facility: facilities };

  const picker = (key: Picker) => {
    const chosen = listValues(conditions[key]);
    return (
      <button
        type="button"
        aria-expanded={open === key}
        aria-controls={panelId}
        data-on={chosen.length > 0}
        onClick={() => setOpened(open === key ? null : { picker: key, href: here })}
        className={PILL}
      >
        {pickerLabel(PICKER_NAME[key], chosen, options[key])}
      </button>
    );
  };

  const toggle = (key: "speed" | "restricted", value: string, label: string) => {
    const on = conditions[key] === value;
    return (
      <Link
        href={findHref(withCondition(conditions, key, on ? undefined : value))}
        replace
        scroll={false}
        aria-current={on ? "true" : undefined}
        data-on={on}
        className={PILL}
      >
        {label}
        <PendingMark scope="list" />
      </Link>
    );
  };

  return (
    <div>
      <div className="flex flex-wrap gap-2">
        {picker("sigungu_code")}
        {toggle("speed", "fast", "급속")}
        {toggle("speed", "slow", "완속")}
        {toggle("restricted", "false", "누구나 쓸 수 있는 곳만")}
        {picker("facility")}
      </div>
      <div id={panelId} className={open === null ? undefined : "mt-3"}>
        {open !== null && (
          <OptionList
            label={PICKER_NAME[open]}
            options={options[open]}
            selected={listValues(conditions[open])}
            hrefOf={(code, on) =>
              findHref(withCondition(conditions, open, pick(conditions[open], code, on)))
            }
          />
        )}
      </div>
    </div>
  );
}

/**
 * 목록의 줄을 눌렀을 때의 값. 고르지 않은 줄이면 그것 하나가 된다 (화면에서는 하나만 고른다).
 * 고른 줄이면 그것만 뺀다: 여럿이 든 주소에서 하나를 풀었는데 나머지까지 풀리지 않게 한다.
 */
function pick(value: string | undefined, code: string, on: boolean): string | undefined {
  if (!on) {
    return code;
  }
  const rest = listValues(value).filter((item) => item !== code);
  return rest.length > 0 ? rest.join(",") : undefined;
}

/** 알약의 글자. 하나를 골랐으면 그 이름, 여럿이면 수만 적는다 ("지역 2곳"). */
function pickerLabel(name: string, chosen: readonly string[], options: readonly Option[]): string {
  if (chosen.length === 0) {
    return name;
  }
  if (chosen.length === 1) {
    const label = options.find((option) => option.code === chosen[0])?.label;
    if (label) {
      return label;
    }
  }
  return `${name} ${chosen.length}곳`;
}
