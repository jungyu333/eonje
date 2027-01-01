"use client";

import { Check, ChevronDown } from "lucide-react";
import Link from "next/link";
import { type MouseEvent, useEffect, useId, useRef, useState } from "react";

import {
  PILL,
  PILL_PAIR_ITEM,
  PILL_PICKER,
  PILL_PICKER_ICON,
  PILL_ROW_ACTION,
} from "@/components/ui/button";
import { ICON_SMALL } from "@/components/ui/icon";
import { PendingMark } from "@/components/ui/PendingMark";
import {
  type Conditions,
  findHref,
  hasFilters,
  listValues,
  withCondition,
  withoutFilters,
} from "@/find/conditions";

import { type Option, OptionList } from "./OptionList";

type Picker = "sigungu_code" | "facility";

/** 펼치는 목록의 이름. 알약과 목록이 함께 쓴다. */
const PICKER_NAME: Record<Picker, string> = { sigungu_code: "지역", facility: "시설" };

/**
 * 필터 줄 (web-design.md 7장 "필터"): 지역, 시설, 급속·완속, 누구나 쓸 수 있는 곳만.
 *
 * 하는 일마다 모양이 다르다. 지역과 시설은 목록을 펼치고 (화살표), 급속과 완속은 둘 중 하나만 켜지고
 * (붙은 한 덩어리), 누구나 쓸 수 있는 곳만은 켜고 끈다 (체크). 조건이 걸려 있으면 "조건 지우기"가 나온다:
 * 필터만 지우고 검색어는 남긴다.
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

  // 눌러서 사라지는 둘("조건 지우기", "이용이 제한된 곳만")은 초점을 바로 앞의 알약으로 넘긴다.
  // 그대로 두면 초점이 화면의 맨 위로 떨어진다. 링크라서 누른 자리에서 옮길 수 없다: 누른 것을
  // 기억해 두고, 새 조건으로 다시 그려져 그것이 사라진 뒤에 옮긴다
  const openToAll = useRef<HTMLAnchorElement>(null);
  const pressed = useRef<HTMLElement | null>(null);
  const remember = (event: MouseEvent<HTMLElement>) => {
    pressed.current = event.currentTarget;
  };
  useEffect(() => {
    const gone = pressed.current;
    if (gone === null || gone.isConnected) {
      return;
    }
    pressed.current = null;
    // 기다리는 사이에 초점이 다른 곳으로 갔으면 빼앗지 않는다
    if (document.activeElement === document.body) {
      openToAll.current?.focus();
    }
  });

  const picker = (key: Picker) => {
    const chosen = listValues(conditions[key]);
    return (
      <button
        type="button"
        aria-expanded={open === key}
        aria-controls={panelId}
        data-on={chosen.length > 0}
        onClick={() => setOpened(open === key ? null : { picker: key, href: here })}
        className={PILL_PICKER}
      >
        {pickerLabel(PICKER_NAME[key], chosen, options[key])}
        <ChevronDown aria-hidden className={PILL_PICKER_ICON} />
      </button>
    );
  };

  // 급속과 완속은 값 하나를 나눠 쓴다: 다른 쪽을 누르면 바뀌고 고른 쪽을 다시 누르면 풀린다
  const speed = (value: "fast" | "slow", label: string) => {
    const on = conditions.speed === value;
    return (
      <Link
        href={findHref(withCondition(conditions, "speed", on ? undefined : value))}
        replace
        scroll={false}
        aria-current={on ? "true" : undefined}
        data-on={on}
        className={PILL_PAIR_ITEM}
      >
        {label}
        <PendingMark scope="list" />
      </Link>
    );
  };

  const restricted = (value: "false" | "true", label: string) => {
    const on = conditions.restricted === value;
    return (
      <Link
        href={findHref(withCondition(conditions, "restricted", on ? undefined : value))}
        replace
        scroll={false}
        aria-current={on ? "true" : undefined}
        data-on={on}
        // "이용이 제한된 곳만"은 끄면 사라진다: 초점을 "누구나 쓸 수 있는 곳만"이 받는다
        ref={value === "false" ? openToAll : undefined}
        onClick={value === "true" ? remember : undefined}
        className={PILL}
      >
        {on && <Check aria-hidden className={ICON_SMALL} />}
        {label}
        <PendingMark scope="list" />
      </Link>
    );
  };

  return (
    <div>
      {/* 좁은 화면은 두 줄이다: 펼치는 것 둘, 그 아래 고르는 것들. "조건 지우기"는 첫 줄의 끝에 보인다.
          넓은 화면은 한 줄이다. 키보드의 순서는 어느 쪽이든 적힌 순서다: "조건 지우기"가 맨 끝이다.
          줄 사이의 16px은 누르는 자리(44px)끼리 8px을 남긴다 */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-4">
        <div className="flex gap-2">
          {picker("sigungu_code")}
          {picker("facility")}
        </div>
        <div className="order-2 flex basis-full flex-wrap gap-x-2 gap-y-4 md:order-none md:basis-auto">
          <div role="group" aria-label="충전 속도" className="flex">
            {speed("fast", "급속")}
            {speed("slow", "완속")}
          </div>
          {restricted("false", "누구나 쓸 수 있는 곳만")}
          {/* 화면의 링크로는 생기지 않는 값이다 (손으로 적은 주소). 걸린 조건이 보이지 않으면 풀 길도 없다 */}
          {conditions.restricted === "true" && restricted("true", "이용이 제한된 곳만")}
        </div>
        {hasFilters(conditions) && (
          <Link
            href={findHref(withoutFilters(conditions))}
            replace
            scroll={false}
            onClick={remember}
            className={`${PILL_ROW_ACTION} order-1 ml-auto md:order-none`}
          >
            조건 지우기
            <PendingMark scope="list" />
          </Link>
        )}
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
