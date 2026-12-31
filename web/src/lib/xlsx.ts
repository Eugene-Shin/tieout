/** 엑셀 파일을 만든다. 글과 숫자뿐인 표라 라이브러리 없이 압축하지 않은 zip으로 적는다. */

export type Cell = string | { number: string } | { link: string; text: string };

export interface Sheet {
  name: string;
  widths: number[];
  /** 첫 줄은 머리글이다. */
  rows: Cell[][];
  /** 첫 줄에서 거를 수 있게 하고, 표를 내려도 첫 줄이 보이게 한다. */
  isList?: boolean;
}

const XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
const FORMATS = "http://schemas.openxmlformats.org/";
const MAIN = `${FORMATS}spreadsheetml/2006/main`;
const RELATIONS = `${FORMATS}officeDocument/2006/relationships`;
const PACKAGE = `${FORMATS}package/2006/`;
const TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml";

export const XLSX_TYPE = `${TYPE}.sheet`;

export function xlsx(sheets: Sheet[]): Uint8Array<ArrayBuffer> {
  const each = (write: (sheet: Sheet, number: number) => string) =>
    sheets.map((sheet, index) => write(sheet, index + 1)).join("");
  return zip([
    [
      "[Content_Types].xml",
      `${XML}<Types xmlns="${PACKAGE}content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="${TYPE}.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="${TYPE}.styles+xml"/>${each((_, n) => `<Override PartName="/xl/worksheets/sheet${n}.xml" ContentType="${TYPE}.worksheet+xml"/>`)}</Types>`,
    ],
    [
      "_rels/.rels",
      `${XML}<Relationships xmlns="${PACKAGE}relationships"><Relationship Id="rId1" Type="${RELATIONS}/officeDocument" Target="xl/workbook.xml"/></Relationships>`,
    ],
    [
      "xl/workbook.xml",
      `${XML}<workbook xmlns="${MAIN}" xmlns:r="${RELATIONS}"><sheets>${each((s, n) => `<sheet name="${escape(s.name)}" sheetId="${n}" r:id="rId${n}"/>`)}</sheets></workbook>`,
    ],
    [
      "xl/_rels/workbook.xml.rels",
      `${XML}<Relationships xmlns="${PACKAGE}relationships">${each((_, n) => `<Relationship Id="rId${n}" Type="${RELATIONS}/worksheet" Target="worksheets/sheet${n}.xml"/>`)}<Relationship Id="rId${sheets.length + 1}" Type="${RELATIONS}/styles" Target="styles.xml"/></Relationships>`,
    ],
    [
      "xl/styles.xml",
      `${XML}<styleSheet xmlns="${MAIN}"><numFmts count="2"><numFmt numFmtId="164" formatCode="${bracketed("#,##0")}"/><numFmt numFmtId="165" formatCode="${bracketed("#,##0.0#########")}"/></numFmts><fonts count="3"><font><sz val="11"/><name val="맑은 고딕"/></font><font><b/><sz val="11"/><name val="맑은 고딕"/></font><font><u/><sz val="11"/><name val="맑은 고딕"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="5">${format(0)}${format(1)}${format(0, 164)}${format(2)}${format(0, 165)}</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>`,
    ],
    ...sheets.map((sheet, index): [string, string] => [
      `xl/worksheets/sheet${index + 1}.xml`,
      `${XML}<worksheet xmlns="${MAIN}">${sheet.isList ? FROZEN : ""}<cols>${sheet.widths.map((width, i) => `<col min="${i + 1}" max="${i + 1}" width="${width}" customWidth="1"/>`).join("")}</cols><sheetData>${sheet.rows.map(row).join("")}</sheetData>${sheet.isList ? `<autoFilter ref="A1:${place(sheet.widths.length - 1, sheet.rows.length)}"/>` : ""}</worksheet>`,
    ]),
  ]);
}

const FROZEN = '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>';

/** 값은 음수 그대로 두고 보이는 모양만 괄호로 묶는다. */
const bracketed = (digits: string) => `${digits}_);\\(${digits}\\)`;

/** 긴 글은 칸 안에서 줄을 바꾸고, 줄이 높아져도 맨 위에 맞춘다. */
function format(font: number, number = 0): string {
  return `<xf fontId="${font}" xfId="0" numFmtId="${number}" applyFont="1" applyNumberFormat="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>`;
}

/** 표는 26열을 넘지 않는다. */
const place = (column: number, number: number) => `${String.fromCharCode(65 + column)}${number}`;

function row(cells: Cell[], index: number): string {
  const number = index + 1;
  return `<row r="${number}">${cells
    .map((cell, i) => {
      const at = place(i, number);
      if (typeof cell === "string") return `<c r="${at}" t="inlineStr" s="${index ? 0 : 1}"><is><t xml:space="preserve">${escape(cell)}</t></is></c>`;
      if ("number" in cell) return `<c r="${at}" s="${cell.number.includes(".") ? 4 : 2}"><v>${escape(cell.number)}</v></c>`;
      const [link, text] = [cell.link, cell.text].map((part) => escape(part.replaceAll('"', '""')));
      return `<c r="${at}" t="str" s="3"><f>HYPERLINK("${link}","${text}")</f><v>${escape(cell.text)}</v></c>`;
    })
    .join("")}</row>`;
}

function escape(text: string): string {
  return text
    .replace(/[^\t\n\r\u0020-\uD7FF\uE000-\uFFFD\u{10000}-\u{10FFFF}]/gu, "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

// ── zip ───────────────────────────────────────────────────

const CRC = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});

function crc32(bytes: Uint8Array): number {
  let c = ~0;
  for (const byte of bytes) c = CRC[(c ^ byte) & 255]! ^ (c >>> 8);
  return ~c >>> 0;
}

/** [바이트 수, 값]을 작은 자리부터 적는다. */
function fields(...parts: [2 | 4, number][]): Uint8Array<ArrayBuffer> {
  const bytes = new Uint8Array(parts.reduce((sum, [size]) => sum + size, 0));
  const view = new DataView(bytes.buffer);
  let place = 0;
  for (const [size, value] of parts) {
    if (size === 2) view.setUint16(place, value, true);
    else view.setUint32(place, value, true);
    place += size;
  }
  return bytes;
}

function zip(files: [string, string][]): Uint8Array<ArrayBuffer> {
  const encoder = new TextEncoder();
  const body: Uint8Array[] = [];
  const directory: Uint8Array[] = [];
  const length = (parts: Uint8Array[]) => parts.reduce((sum, part) => sum + part.length, 0);
  for (const [path, text] of files) {
    const name = encoder.encode(path);
    const data = encoder.encode(text);
    // 버전 2.0, UTF-8 이름, 압축 안 함, 1980. 1. 1. 0시
    const common: [2 | 4, number][] = [
      [2, 20], [2, 0x0800], [2, 0], [2, 0], [2, 0x21],
      [4, crc32(data)], [4, data.length], [4, data.length], [2, name.length], [2, 0],
    ];
    directory.push(
      fields([4, 0x02014b50], [2, 20], ...common, [2, 0], [2, 0], [2, 0], [4, 0], [4, length(body)]),
      name,
    );
    body.push(fields([4, 0x04034b50], ...common), name, data);
  }
  const end = fields(
    [4, 0x06054b50], [2, 0], [2, 0], [2, files.length], [2, files.length],
    [4, length(directory)], [4, length(body)], [2, 0],
  );
  const all = [...body, ...directory, end];
  const file = new Uint8Array(length(all));
  let place = 0;
  for (const part of all) {
    file.set(part, place);
    place += part.length;
  }
  return file;
}
