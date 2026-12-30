import type { MetadataRoute } from "next";
import { SITE } from "@/lib/operator";

// 검색에 나오지 않을 화면은 화면마다 noindex로 알린다. 여기서 막으면 로봇이 그 표시를 읽지 못한다.
export default function robots(): MetadataRoute.Robots {
  return { rules: { userAgent: "*", allow: "/" }, sitemap: `${SITE}/sitemap.xml` };
}
