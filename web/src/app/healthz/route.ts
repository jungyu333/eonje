// 컨테이너 헬스체크와 CI의 이미지 확인이 부른다. API를 부르지 않는다
export const dynamic = "force-static";

export function GET(): Response {
  return Response.json({ status: "ok" });
}
