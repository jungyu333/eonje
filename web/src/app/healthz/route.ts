// 컨테이너 헬스체크와 CI의 이미지 확인이 부른다. API를 부르지 않는다.
// 요청마다 답한다: 미리 만든 응답은 1년 캐시되어, 서버가 죽어도 앞단의 캐시가 ok를 돌려줄 수 있다
export const dynamic = "force-dynamic";

export function GET(): Response {
  return Response.json({ status: "ok" });
}
