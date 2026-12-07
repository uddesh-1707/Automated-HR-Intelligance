import { describe, expect, it } from "vitest";
import { pageTitle } from "./navigation";

const groups = [
  { items: [{ to: "/", label: "Overview" }] },
  { label: "PEOPLE", items: [{ to: "/employees", label: "People" }, { to: "/attendance", label: "Attendance" }] },
];

describe("pageTitle", () => {
  it("names the section for a list page and its detail pages", () => {
    expect(pageTitle("/employees", groups)).toBe("People");
    expect(pageTitle("/employees/42", groups)).toBe("People");
    expect(pageTitle("/attendance/42", groups)).toBe("Attendance");
  });

  it("uses the home item for the root and for unknown paths, and honours extra names", () => {
    expect(pageTitle("/", groups)).toBe("Overview");
    expect(pageTitle("/somewhere-else", groups)).toBe("Overview");
    expect(pageTitle("/google-forms", groups, { "/google-forms": "Application intake" })).toBe("Application intake");
  });

  it("does not match a section by a shared prefix alone", () => {
    expect(pageTitle("/employees-archive", groups)).toBe("Overview");
  });
});
