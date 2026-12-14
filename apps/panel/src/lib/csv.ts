import { downloadBlob } from "./download";

/** A number as plain text («-5», «+34600111222», «1,5e3»): the spreadsheet reads
 * it as a number, never as a formula, so it is left alone. */
const PLAIN_NUMBER = /^[+-]?\d+([.,]\d+)?([eE][+-]?\d+)?$/;

/** Text a spreadsheet would run as a formula (CSV injection): it starts with
 * `=`, `+`, `-`, `@`, a tab or a carriage return. A `'` in front makes it text.
 * Only strings are touched: real numbers (negative ones too) and plain numbers
 * written as text keep their value. A phone «+34 600 11 22 33» (with spaces)
 * does get the `'`: it is not a number and a customer chooses what it says. */
function neutralize(text: string): string {
  return /^[=+\-@\t\r]/.test(text) && !PLAIN_NUMBER.test(text)
    ? `'${text}`
    : text;
}

function cell(value: unknown): string {
  if (value === null || value === undefined) return "";
  return typeof value === "string" ? neutralize(value) : JSON.stringify(value);
}

/** Quotes a field for CSV/TSV when it contains the delimiter, a quote or a newline. */
function quoteIfNeeded(value: string, delimiter: string): string {
  if (
    !value.includes(delimiter) &&
    !value.includes('"') &&
    !/[\r\n]/.test(value)
  )
    return value;
  return `"${value.replace(/"/g, '""')}"`;
}

export function toDelimited(
  columns: string[],
  rows: unknown[][],
  delimiter: "," | "\t",
): string {
  const lines = [columns, ...rows].map((row) =>
    row.map((value) => quoteIfNeeded(cell(value), delimiter)).join(delimiter),
  );
  return lines.join("\r\n");
}

export function downloadCsv(filename: string, content: string): void {
  // The BOM makes Excel read the file as UTF-8 (without it, accents break).
  downloadBlob(
    filename,
    new Blob(["\uFEFF", content], { type: "text/csv;charset=utf-8;" }),
  );
}
