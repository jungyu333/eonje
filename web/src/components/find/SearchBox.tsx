import Form from "next/form";

import { type Conditions, CONDITION_KEYS } from "@/find/conditions";

/**
 * 검색창 (web-design.md 7장 "그 밖"). 찾기 화면과 PC의 헤더가 같은 부품을 쓰고 같은 주소(`/?q=`)로 간다.
 *
 * `GET` 폼이다: 누르면 입력한 값이 주소의 쿼리가 되고 기록에 쌓인다. 브라우저의 스크립트가 없어도 된다.
 * "찾기" 단추가 있다: 한글은 조합 중에 Enter를 누르므로 Enter만으로 찾게 하면 글자가 잘린다.
 *
 * 입력창에 초점이 오면 알약의 테두리가 짙어진다. 굵은 초점 테두리(3px)는 쓰지 않는다: 글자를 넣는 칸은
 * 마우스로 눌러도 초점 테두리가 나와서, 누를 때마다 검은 띠가 둘러졌다.
 */
export function SearchBox({
  id,
  q,
  keep,
  compact = false,
}: {
  /** 입력창의 id. 한 화면에 검색창이 둘일 수 있다 (헤더와 찾기 화면). */
  id: string;
  /** 지금의 검색어. */
  q?: string;
  /** 검색해도 남길 조건 (찾기 화면의 필터). 헤더의 검색창은 주지 않는다: 걸려 있던 필터를 지운다. */
  keep?: Conditions;
  /**
   * 낮은 모양 (헤더). 헤더의 높이(60px)에 44px짜리 입력창을 넣으면 위아래가 꽉 찬다.
   * 헤더는 넓은 화면에만 있어 손가락으로 누르는 크기(44px)를 지키지 않아도 된다.
   */
  compact?: boolean;
}) {
  return (
    <Form
      action="/"
      role="search"
      className={`flex items-center rounded-pill border border-transparent bg-subtle p-1 transition-colors duration-fast ease-out focus-within:border-strong ${compact ? "pl-4" : "pl-5"}`}
    >
      <label htmlFor={id} className="sr-only">
        충전소 이름이나 주소
      </label>
      {/* key: 주소의 검색어가 바뀌면 입력창을 새로 그린다. 없으면 "조건 지우기" 뒤에도 앞의 글자가 남는다 */}
      <input
        key={q ?? ""}
        id={id}
        name="q"
        type="search"
        defaultValue={q ?? ""}
        placeholder="충전소 이름이나 주소"
        autoComplete="off"
        maxLength={50}
        className={`min-w-0 flex-1 bg-transparent text-body outline-none placeholder:text-tertiary ${compact ? "h-6" : "h-touch"}`}
      />
      {/* 검색하면 첫 페이지다: page는 넣지 않는다 */}
      {keep &&
        CONDITION_KEYS.filter((key) => key !== "q" && key !== "page").map((key) =>
          keep[key] === undefined ? null : (
            <input key={key} type="hidden" name={key} value={keep[key]} />
          ),
        )}
      <button
        type="submit"
        className={`inline-flex cursor-pointer items-center rounded-pill bg-action font-bold text-action transition-colors duration-fast ease-out hover:bg-action-hover active:bg-action-active ${compact ? "min-h-6 px-3 text-caption" : "min-h-touch px-4"}`}
      >
        찾기
      </button>
    </Form>
  );
}
