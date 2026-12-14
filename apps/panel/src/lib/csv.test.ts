import { expect, test, vi } from "vitest";
import { downloadCsv, toDelimited } from "./csv";

test("quotes fields with commas, quotes or newlines for CSV", () => {
  const csv = toDelimited(
    ["name", "note"],
    [
      ["Ana, S.L.", 'dice "hola"'],
      ["Bea", "línea 1\nlínea 2"],
    ],
    ",",
  );
  expect(csv).toBe(
    'name,note\r\n"Ana, S.L.","dice ""hola"""\r\nBea,"línea 1\nlínea 2"',
  );
});

test("quotes fields with tabs for TSV but leaves plain commas alone", () => {
  const tsv = toDelimited(["a", "b"], [["uno\tdos", "tres, cuatro"]], "\t");
  expect(tsv).toBe('a\tb\r\n"uno\tdos"\ttres, cuatro');
});

test("renders null as empty and stringifies non-string values", () => {
  const csv = toDelimited(["n"], [[null], [42], [true]], ",");
  expect(csv).toBe("n\r\n\r\n42\r\ntrue");
});

test("neutralizes text cells a spreadsheet would run as a formula", () => {
  const csv = toDelimited(
    ["display_name"],
    [["=1+1"], ["@SUM(1;1)"], ["+cmd|x"], ["-2+3"], ["\tx"], ["\rx"], ["Ana"]],
    ",",
  );
  expect(csv.split("\r\n")).toEqual([
    "display_name",
    "'=1+1",
    "'@SUM(1;1)",
    "'+cmd|x",
    "'-2+3",
    "'\tx",
    '"\'\rx"',
    "Ana",
  ]);
});

test("neutralizes with TSV too and in the header", () => {
  expect(toDelimited(["=a"], [["=b"]], "\t")).toBe("'=a\r\n'=b");
});

test("leaves numbers and numbers written as text alone", () => {
  const csv = toDelimited(
    ["n"],
    [[-5], [-1.5], ["-5"], ["+34600111222"], ["-0,5"], ["+34 600 11 22 33"]],
    ",",
  );
  expect(csv.split("\r\n")).toEqual([
    "n",
    "-5",
    "-1.5",
    "-5",
    "+34600111222",
    '"-0,5"',
    "'+34 600 11 22 33",
  ]);
});

test("the downloaded CSV starts with the UTF-8 BOM bytes", async () => {
  let captured: Blob | null = null;
  vi.stubGlobal("URL", {
    createObjectURL: (blob: Blob) => {
      captured = blob;
      return "blob:x";
    },
    revokeObjectURL: () => {},
  });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  downloadCsv("consulta.csv", "nombre\r\nPeluquería López");
  const blob = captured as unknown as Blob;
  // jsdom's Blob has no arrayBuffer(): read the real bytes with a FileReader.
  const bytes = await new Promise<Uint8Array>((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer));
    reader.readAsArrayBuffer(blob);
  });
  expect([...bytes.slice(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
  expect(new TextDecoder().decode(bytes.slice(3))).toBe(
    "nombre\r\nPeluquería López",
  );
  vi.unstubAllGlobals();
});
