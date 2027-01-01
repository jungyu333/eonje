/**
 * 바뀌는 중의 모양 (web-design.md 7장 "상태 넷"): 누른 뒤 답이 늦으면 앞의 내용을 흐리게 둔 채 기다린다.
 *
 * 화면을 감싸는 `loading.tsx`를 두지 않는다 (design.md 9장 "상세 화면"): 기다리는 자리가 먼저 나가면
 * 없는 충전소의 응답이 `404`가 아니라 `200`이 된다. 그 대신 누른 링크가 스스로 기다리는 중임을 알린다:
 * 링크 안의 `PendingMark`가 `data-pending`을 단 빈 요소를 그리고, 흐려질 쪽은 CSS(`:has`)로 그것을 본다.
 * 브라우저의 상태를 부품 사이로 넘기지 않아도 된다.
 *
 * 답이 빨리 오면 흐려지지 않는다: 흐려지기 전에 `delay-pending`만큼 기다린다. 돌아올 때는 기다리지 않는다.
 * 예외는 하나다: 켜진 필터 알약을 눌러 끌 때 그 알약은 바로 흐려진다 (`ui/button.ts`의 `PILL_BASE`).
 * 누른 것이 눌린 것으로 보여야 하고, 그 알약은 어차피 곧 모양이 바뀐다. 목록은 이 규칙 그대로다.
 */

/** 링크 자신이 흐려진다 (충전소 한 줄, 고를 것의 줄). 그 링크 안에 `PendingMark`가 있어야 한다. */
export const PENDING_SELF =
  "transition-opacity duration-fast ease-out has-[[data-pending]]:opacity-pending has-[[data-pending]]:delay-pending";

/** 목록의 조건을 바꾸는 것(필터, 페이지, 검색)이 기다리는 동안 흐려질 묶음의 바깥에 둔다. */
export const PENDING_GROUP = "group/pending";

/** `PENDING_GROUP` 안에서 흐려지는 쪽: 앞의 목록. */
export const PENDING_LIST =
  "transition-opacity duration-fast ease-out group-has-[[data-pending=list]]/pending:opacity-pending group-has-[[data-pending=list]]/pending:delay-pending";

/**
 * 단추의 글자를 바꾸기 전에 기다리는 시간 ("찾기" → "찾는 중"). 답이 이 안에 오면 바꾸지 않는다 (깜빡임).
 * `tokens.css`의 `--delay-pending`과 같은 값이다: 타이머는 CSS의 값을 읽지 못해 여기에 한 번 더 적는다.
 */
export const PENDING_DELAY_MS = 300;
