import { expect, test } from "vitest";
import { axisTop, countryName, momentText, spanText } from "./admin";

test("시각은 어디서 열어도 한국 시각으로 적는다", () => {
  expect(momentText("2026-12-30T15:05:00Z")).toBe("2026-12-31 00:05");
});

test("눈금의 끝은 가장 큰 수보다 작지 않은 어림수다", () => {
  expect([0, 1, 4, 7, 12, 23, 180, 999, 1230].map(axisTop)).toEqual([4, 4, 4, 8, 20, 40, 200, 1000, 2000]);
});

test("나라는 한국어 이름으로 적는다", () => {
  expect(countryName("KR")).toBe("대한민국");
  expect(countryName("??")).toBe("??");
});

test("걸린 시간은 큰 단위부터 둘까지 적는다", () => {
  expect([40, 60, 300, 4320, 7200].map(spanText)).toEqual(["40초", "1분", "5분", "1시간 12분", "2시간"]);
});
