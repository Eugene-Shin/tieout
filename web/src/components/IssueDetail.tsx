"use client";

import Link from "next/link";
import { type CSSProperties, useEffect, useState } from "react";
import type { Issue, Result } from "@/lib/result";
import { type CatalogRule, ruleText } from "@/lib/rules";
import { describeIssue, GROUP_NAME, type IssueView, reportName, VERDICT_CLASS } from "@/lib/view";
import { dartUrl } from "@/lib/workbook";
import { Chevron } from "./icons";
import { ReportButton } from "./ReportButton";
import { Tabs } from "./Tabs";

type Tab = "source" | "basis" | "log";

interface Props {
  issue: Issue;
  result: Result;
  rule: CatalogRule | undefined;
  company: string;
  rceptNo: string | null;
  canReport: boolean;
  back: { name: string; href: string };
  hrefOf: (id: number) => string;
}

export function IssueDetail({ issue, result, rule, company, rceptNo, canReport, back, hrefOf }: Props) {
  const [tab, setTab] = useState<Tab>("source");
  const view = describeIssue(issue);
  const place = result.issues.indexOf(issue);
  const count = result.issues.length;
  const near = (step: number) => hrefOf(result.issues[(place + step + count) % count]!.id);
  const isError = issue.verdict === "오류";
  const long = view.steps.some((step) => step.value.length > 14);
  useEffect(() => {
    window.scrollTo(0, 0);
  }, []);

  return (
    <main className="wrap" style={{ paddingTop: 12, paddingBottom: 48 }}>
      <div className="detail-nav">
        <Link href={back.href} className="back">
          <Chevron back />
          {back.name}
        </Link>
        <Link href={near(-1)} replace className="step-button" aria-label="이전 지적사항">
          <Chevron back />
        </Link>
        <span className="num">
          {place + 1}/{count}
        </span>
        <Link href={near(1)} replace className="step-button" aria-label="다음 지적사항">
          <Chevron />
        </Link>
      </div>
      <div className="detail-head">
        <div>
          <span className={VERDICT_CLASS[issue.verdict]}>{issue.verdict}</span>
          <span>{GROUP_NAME[issue.group]}</span>
        </div>
        <h1>{view.name}</h1>
        <p>{view.why}</p>
        <p>{[[company, reportName(result)].filter(Boolean).join(" "), view.where].join(", ")}</p>
      </div>
      <div className="detail">
        <section className="receipt" aria-label="계산">
          <div className="slot" />
          <div className="tape calc">
            {view.steps.map((step, index) => (
              <div
                key={index}
                className={`calc-row calc-${step.kind} ${long ? "calc-long" : ""} ${isError && step.kind === "compared" ? "red" : ""}`}
                style={{ "--row": index } as CSSProperties}
              >
                <span>{step.label}</span>
                <span className="num">{step.value}</span>
                <span className="num sign">{step.sign}</span>
              </div>
            ))}
            {view.expression ? (
              <p className="calc-text">
                {view.expression.split(/(\d{4}-\d\d-\d\d)/).map((part, index) => (index % 2 ? <span key={index}>{part}</span> : part))}
              </p>
            ) : (
              <>
                <div className="difference" style={{ "--digits": view.difference.length } as CSSProperties}>
                  <b>차이</b>
                  <span className={isError ? "num red" : "num"}>{view.difference}</span>
                </div>
                <p className="calc-note">
                  단수차이 ±{view.tolerance} 허용, 금액 단위: {view.unit}
                </p>
              </>
            )}
          </div>
        </section>
        <section className="evidence">
          <Tabs
            tabs={[
              { key: "source", name: "공시 원문" },
              { key: "basis", name: "판정 근거" },
              { key: "log", name: "검증 내역" },
            ]}
            selected={tab}
            onSelect={setTab}
          />
          {tab === "source" && <Documents view={view} rceptNo={rceptNo} />}
          {tab === "basis" && <Basis issue={issue} view={view} rule={rule} />}
          {tab === "log" && (
            <dl className="basis">
              {view.log.flatMap(([name, text]) => [<dt key={name}>{name}</dt>, <dd key={`${name} 내용`}>{text}</dd>])}
            </dl>
          )}
          {canReport && <ReportButton rceptNo={rceptNo} issue={issue} />}
        </section>
      </div>
    </main>
  );
}

function Documents({ view, rceptNo }: { view: IssueView; rceptNo: string | null }) {
  // 모든 표의 열을 가장 긴 금액에 맞춰 위아래 금액이 한 줄로 이어지게 한다.
  const digits = Math.max(...view.documents.flatMap(({ rows }) => rows.flatMap(({ values }) => values.map((value) => value.length))), 0);
  return (
    <>
      {view.documents.map((document) => (
        <div key={document.file} className="document">
          <h2>{document.name}</h2>
          {document.sections && <p>DART 목차: {document.sections}</p>}
          <p>
            {document.file}
            {document.lines && `, ${document.lines}`}
          </p>
          <div className="scroll">
            <table className="lines same-columns" style={{ "--digits": digits } as CSSProperties}>
              <thead>
                <tr>
                  <th scope="col">{view.expression ? "인증" : "계정과목"}</th>
                  {document.columns.map((column) => (
                    <th key={column} scope="col">
                      {column}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {document.rows.map((row) => (
                  <tr key={row.label} className={row.marked ? "marked" : undefined}>
                    <th scope="row">{row.label}</th>
                    {row.values.map((value, index) => (
                      <td key={index} className="num">
                        {value}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
      {rceptNo && (
        <a className="link" href={dartUrl(rceptNo)} target="_blank" rel="noreferrer">
          DART에서 원문 보기
        </a>
      )}
    </>
  );
}

function Basis({ issue, view, rule }: { issue: Issue; view: IssueView; rule: CatalogRule | undefined }) {
  const { cause, matching } = view;
  return (
    <dl className="basis">
      <dt>원인</dt>
      <dd>
        {cause.name ? <b>{cause.name}</b> : <span className="unknown">원인 미확인</span>}
        {cause.estimated && <> <span className="ai-mark">AI 추정</span></>}
        {cause.note && <small>{cause.note}</small>}
      </dd>
      <dt>판정 이유</dt>
      <dd>{view.reason}</dd>
      {matching.text && (
        <>
          <dt>계정 매칭</dt>
          <dd>
            {matching.text}
            {matching.mark && <> <span className="ai-mark">{matching.mark}</span></>}
            {matching.note && <small>{matching.note}</small>}
          </dd>
        </>
      )}
      <dt>규칙</dt>
      <dd>{ruleText(issue.rule).name}</dd>
      {rule && (
        <>
          <dt>등급</dt>
          <dd>{rule.tier}</dd>
          <dt>근거</dt>
          <dd>
            <a href={rule.source.url} target="_blank" rel="noreferrer">
              {rule.source.document}
            </a>{" "}
            {rule.source.clause}
          </dd>
        </>
      )}
    </dl>
  );
}
