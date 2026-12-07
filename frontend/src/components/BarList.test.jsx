import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import BarList from "./BarList";

const widths = list => [...list.querySelectorAll(".bar-track i")].map(bar => bar.style.width);

describe("BarList", () => {
  it("scales bars to the largest value by default and shows each count", () => {
    render(<BarList label="Per department" items={[{ label: "Engineering", value: 8 }, { label: "Sales", value: 2 }]} />);
    const list = screen.getByRole("list", { name: "Per department" });
    expect(within(list).getByText("Engineering")).toBeInTheDocument();
    expect(within(list).getByText("8")).toBeInTheDocument();
    expect(widths(list)).toEqual(["100%", "25%"]);
  });

  it("scales to a given total and shows the note", () => {
    render(<BarList label="Shares" max={8} items={[{ label: "Waiting for review", value: 2, note: "25% of all" }]} />);
    const list = screen.getByRole("list", { name: "Shares" });
    expect(widths(list)).toEqual(["25%"]);
    expect(within(list).getByText("25% of all")).toBeInTheDocument();
  });

  it("draws empty bars when every value is zero", () => {
    render(<BarList label="Empty" items={[{ label: "A", value: 0 }]} />);
    expect(widths(screen.getByRole("list", { name: "Empty" }))).toEqual(["0%"]);
  });
});
