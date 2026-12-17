import { describe, expect, test } from "vitest";
import {
  formatAge,
  formatBytes,
  formatDate,
  formatDateTime,
  formatDateTimeSeconds,
  formatEur,
  formatNumber,
  formatRelative,
  fromLocalInput,
  toLocalInput,
} from "./format";

describe("formatDateTime", () => {
  test("renders in Europe/Madrid, winter (CET, UTC+1)", () => {
    expect(formatDateTime("2026-11-04T22:30:00Z")).toBe("04/11/2026 23:30");
  });

  test("renders in Europe/Madrid, summer (CEST, UTC+2)", () => {
    expect(formatDateTime("2026-06-04T22:30:00Z")).toBe("05/06/2026 00:30");
  });

  test("handles midnight as 00:00 in winter and summer", () => {
    expect(formatDateTime("2026-01-15T23:00:00Z")).toBe("16/01/2026 00:00");
    expect(formatDateTime("2026-07-15T22:00:00Z")).toBe("16/07/2026 00:00");
  });

  test("handles March and October DST transitions in Europe/Madrid", () => {
    expect(formatDateTime("2026-03-29T00:59:00Z")).toBe("29/03/2026 01:59");
    expect(formatDateTime("2026-03-29T01:00:00Z")).toBe("29/03/2026 03:00");
    expect(formatDateTime("2026-10-25T00:59:00Z")).toBe("25/10/2026 02:59");
    expect(formatDateTime("2026-10-25T01:00:00Z")).toBe("25/10/2026 02:00");
  });
});

describe("formatDateTimeSeconds", () => {
  test("renders seconds in Europe/Madrid in winter, summer and midnight", () => {
    expect(formatDateTimeSeconds("2026-11-04T22:30:45Z")).toBe(
      "04/11/2026 23:30:45",
    );
    expect(formatDateTimeSeconds("2026-06-04T22:30:09Z")).toBe(
      "05/06/2026 00:30:09",
    );
    expect(formatDateTimeSeconds("2026-01-15T23:00:00Z")).toBe(
      "16/01/2026 00:00:00",
    );
  });

  test("handles DST transitions with seconds", () => {
    expect(formatDateTimeSeconds("2026-03-29T00:59:59Z")).toBe(
      "29/03/2026 01:59:59",
    );
    expect(formatDateTimeSeconds("2026-03-29T01:00:01Z")).toBe(
      "29/03/2026 03:00:01",
    );
  });
});

test("formatDate", () => {
  expect(formatDate("2026-11-04T22:30:00Z")).toBe("04/11/2026");
});

describe("formatRelative", () => {
  const now = new Date("2026-11-04T12:00:12Z");

  test("seconds", () => {
    expect(formatRelative("2026-11-04T12:00:00Z", now)).toBe("hace 12 s");
  });

  test("minutes", () => {
    expect(formatRelative("2026-11-04T11:57:12Z", now)).toBe("hace 3 min");
  });

  test("hours", () => {
    expect(formatRelative("2026-11-04T09:00:12Z", now)).toBe("hace 3 h");
  });

  test("days", () => {
    expect(formatRelative("2026-11-01T12:00:12Z", now)).toBe("hace 3 d");
  });

  test("a future date reads as 'en ...', not 'justo ahora'", () => {
    expect(formatRelative("2026-11-07T12:00:12Z", now)).toBe("en 3 d");
    expect(formatRelative("2026-11-04T12:00:42Z", now)).toBe("en 30 s");
  });

  test("now", () => {
    expect(formatRelative(now, now)).toBe("justo ahora");
  });
});

test("formatEur", () => {
  expect(formatEur(12.4)).toBe("12,40 €");
});

test("formatNumber", () => {
  expect(formatNumber(1240)).toBe("1.240");
});

describe("formatBytes", () => {
  test("bytes", () => {
    expect(formatBytes(512)).toBe("512 B");
  });

  test("kilobytes", () => {
    expect(formatBytes(2048)).toBe("2.0 KB");
  });

  test("megabytes", () => {
    expect(formatBytes(5 * 1024 * 1024)).toBe("5.0 MB");
  });
});

describe("datetime-local conversion", () => {
  test("round-trips an instant to the minute", () => {
    const iso = "2026-11-04T22:30:00.000Z";
    expect(fromLocalInput(toLocalInput(iso))).toBe(iso);
  });

  test("formats as yyyy-MM-ddTHH:mm in the browser time zone", () => {
    const iso = new Date(2026, 10, 4, 9, 5).toISOString();
    expect(toLocalInput(iso)).toBe("2026-11-04T09:05");
  });

  test("empty or invalid input gives an empty string", () => {
    expect(toLocalInput("")).toBe("");
    expect(toLocalInput("not a date")).toBe("");
    expect(fromLocalInput("")).toBe("");
    expect(fromLocalInput("not a date")).toBe("");
  });
});

describe("formatAge", () => {
  test("seconds, minutes and hours", () => {
    expect(formatAge(45)).toBe("45 s");
    expect(formatAge(420)).toBe("7 min");
    expect(formatAge(7500)).toBe("2 h 05 min");
    expect(formatAge(-3)).toBe("0 s");
  });
});
