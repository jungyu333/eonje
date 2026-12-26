/**
 * 단추의 모양 (web-design.md 7장). 누르면 일이 일어나는 것은 <button>, 다른 화면으로 가는 것은 링크다:
 * 둘이 같은 모양이어야 해서 부품이 아니라 클래스의 묶음으로 둔다.
 *
 * 지금은 으뜸 단추 하나다. 버금 단추는 그것을 쓰는 화면과 함께 들어온다.
 */
export const PRIMARY_BUTTON =
  "inline-flex min-h-7 cursor-pointer items-center rounded-pill bg-action px-5 font-bold text-action transition-colors duration-fast ease-out hover:bg-action-hover active:bg-action-active";
