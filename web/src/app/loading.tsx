/**
 * 불러오는 동안: 내용이 들어올 자리를 옅은 회색으로 잡는다. 도는 표시도 깜빡임도 없다 (web-design.md 7장).
 *
 * 화면마다 제 모양의 자리를 따로 둔다 (그 화면 폴더의 loading.tsx): 들어올 내용과 크기가 같아야 밀리지 않는다.
 * 이것은 제 것이 없는 화면이 쓰는 기본이다: 제목 한 줄과 내용 세 덩어리.
 */
export default function Loading() {
  return (
    <div role="status" aria-label="불러오는 중" className="flex flex-col gap-4">
      <div className="h-6 w-1/2 bg-subtle" />
      <div className="h-7 bg-subtle" />
      <div className="h-7 bg-subtle" />
      <div className="h-7 bg-subtle" />
    </div>
  );
}
