/**
 * 환경 변수는 이 파일에서만 읽는다 (design.md 9장 "웹 골격").
 *
 * 값은 부를 때 읽는다. 모듈을 읽을 때 읽으면 빌드(`next build`)가 값을 요구한다:
 * 이미지는 값 없이 빌드하고 컨테이너가 뜰 때 값을 받는다.
 */

// 개발 PC에서 `make backend-run`이 여는 주소
const DEV_API_BASE_URL = "http://127.0.0.1:8000";

/**
 * backend의 주소. 서버에서만 읽는다: `NEXT_PUBLIC_`이 아니라서 브라우저의 코드에는 값이 없다.
 * 운영에서 값이 없으면 멈춘다. 개발 주소로 조용히 넘어가면 모든 화면이 "연결할 수 없다"가 된다.
 */
export function apiBaseUrl(): string {
  const value = process.env.API_BASE_URL?.trim();
  if (value) {
    // 끝의 /를 뗀다: 주소를 이어 붙일 때 //가 되지 않게 한다
    return value.replace(/\/+$/, "");
  }
  if (process.env.NODE_ENV === "production") {
    throw new Error("API_BASE_URL is not set");
  }
  return DEV_API_BASE_URL;
}
