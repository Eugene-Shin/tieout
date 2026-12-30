import Link from "next/link";
import { EMAIL, OPERATOR, PHONE } from "@/lib/operator";

export function Footer() {
  return (
    <footer className="bottom">
      <div className="wrap">
        <Link href="/notices">공지사항</Link>
        <Link href="/external-ai">외부 AI 연결</Link>
        <Link href="/terms">이용약관</Link>
        <Link href="/privacy">
          <b>개인정보 처리방침</b>
        </Link>
        <span>운영자 {OPERATOR}</span>
        <span>
          문의 <a href={`mailto:${EMAIL}`}>{EMAIL}</a>
          {PHONE && ` ${PHONE}`}
        </span>
      </div>
    </footer>
  );
}
