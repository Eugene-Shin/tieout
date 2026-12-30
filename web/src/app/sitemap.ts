import type { MetadataRoute } from "next";
import { SITE } from "@/lib/operator";

/** 누구에게나 같은 내용을 보이는 화면. 저장된 검증 결과는 넣지 않는다. */
export default function sitemap(): MetadataRoute.Sitemap {
  return ["", "/example", "/rules", "/external-ai", "/terms", "/privacy"].map((path) => ({ url: SITE + path }));
}
