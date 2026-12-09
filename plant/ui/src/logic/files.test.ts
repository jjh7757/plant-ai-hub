import { describe, expect, it } from "vitest";
import type { Field } from "../api/types";
import { bytesFromBase64, filePickTarget, resultFile, stripDataUrl } from "./files";

const f = (name: string, type: Field["type"] = "text"): Field => ({ name, label: name, type });

describe("파일 고르기·내려받기", () => {
  it("file_name과 내용 칸이 함께 있을 때만 고르기 대상이다", () => {
    expect(filePickTarget([f("file_name"), f("file_data", "textarea")])).toEqual({ nameField: "file_name", dataField: "file_data" });
    expect(filePickTarget([f("file_name"), f("content_b64", "textarea")])).toEqual({ nameField: "file_name", dataField: "content_b64" });
    expect(filePickTarget([f("file_name")])).toBeNull();
    expect(filePickTarget([f("file_data", "textarea")])).toBeNull();
    expect(filePickTarget([f("file_name"), f("file_data", "text")])).toBeNull();
  });
  it("data URL 머리를 뗀다", () => {
    expect(stripDataUrl("data:text/plain;base64,QUJD")).toBe("QUJD");
    expect(stripDataUrl("QUJD")).toBe("QUJD");
  });
  it("응답의 파일은 data_b64와 file_name이 모두 있어야 한다", () => {
    expect(resultFile({ data_b64: "QUJD", file_name: "a.txt" })).toEqual({ name: "a.txt", b64: "QUJD", type: undefined });
    expect(resultFile({ data_b64: "QUJD", file_name: "a.zip", content_type: "application/zip" })?.type).toBe("application/zip");
    expect(resultFile({ data_b64: "QUJD" })).toBeNull();
    expect(resultFile({ file_name: "a" })).toBeNull();
    expect(resultFile(undefined)).toBeNull();
  });
  it("base64를 바이트로 푼다", () => {
    expect(Array.from(bytesFromBase64("QUJD"))).toEqual([65, 66, 67]);
  });
});
