import Link from "next/link";

export function Missing({ message }: { message: string }) {
  return (
    <main className="wrap">
      <div className="narrow" style={{ paddingTop: 44 }}>
        <div className="receipt">
          <div className="slot" />
          <div className="tape progress" role="alert">
            <h1>{message}</h1>
            <p />
            <Link href="/" className="primary">
              새 검증
            </Link>
          </div>
        </div>
      </div>
    </main>
  );
}
