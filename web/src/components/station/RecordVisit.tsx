"use client";

import { useEffect } from "react";

import { recordVisit } from "@/recents/store";

/**
 * 상세가 열렸음을 최근 본 충전소에 적는다 (web-design.md 4장 "흐름"). 그리는 것은 없다.
 * 상세가 `200`일 때만 화면에 놓인다: 없는 충전소와 오류 화면은 적지 않는다.
 */
export function RecordVisit({
  id,
  name,
  address,
}: {
  id: string;
  name: string | null;
  address: string | null;
}) {
  useEffect(() => {
    recordVisit({ id, name, address });
  }, [id, name, address]);
  return null;
}
