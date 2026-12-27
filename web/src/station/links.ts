/**
 * 상세에서 밖으로 나가는 주소.
 */

/**
 * 길찾기: 카카오맵의 웹 주소 하나로 넘긴다 (web-design.md 4장 "시안"). 키가 필요 없고, 앱이 있으면 앱으로
 * 없으면 웹으로 열린다. 형식은 `/link/to/이름,위도,경도`다 (카카오 지도 Web API 가이드의 "길찾기 바로가기").
 *
 * 좌표가 없으면 `null`이다: 주소로 넘기면 엉뚱한 곳으로 갈 수 있어 단추를 감춘다.
 * 이름의 쉼표와 빗금은 뺀다: 쉼표는 이 주소에서 값을 가르는 글자이고 빗금은 경로를 가른다.
 */
export function directionsHref(station: {
  name: string | null;
  lat: number | null;
  lng: number | null;
}): string | null {
  if (station.lat === null || station.lng === null) {
    return null;
  }
  const name = (station.name ?? "").replace(/[,/]/g, " ").replace(/\s+/g, " ").trim() || "충전소";
  return `https://map.kakao.com/link/to/${encodeURIComponent(name)},${station.lat},${station.lng}`;
}
