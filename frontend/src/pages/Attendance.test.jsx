import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import MyAttendancePage from "./MyAttendancePage";
import EmployeeAttendancePage from "./EmployeeAttendancePage";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn(), toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("../components/Toast", () => ({ useToast: () => mocks.toast }));

const blankDay = { date: "2026-12-02", weekday: 2, status: "not_checked_in", is_late: false, check_in_time: null, check_out_time: null, work_minutes: null, holiday_name: null, corrected: false };
const summary = { month: "2026-12", employed_days: 31, working_days: 22, present: 0, half_day: 0, absent: 1, incomplete: 0, late: 0, holidays: 0, weekly_offs: 9, lop_days: 1, paid_days: 30 };
const month = {
  employee: { id: "emp-1", employee_code: "EMP-0001", full_name: "Asha Rao", department_name: "Engineering", designation: "Engineer" },
  summary,
  days: [
    { ...blankDay, date: "2026-12-01", weekday: 1, status: "absent" },
    blankDay
  ]
};
const today = { date: "2026-12-02", server_time: "09:20", is_working_day: true, holiday_name: null, work_start: "09:30", day: blankDay, can_check_in: true, can_check_out: false };

describe("Attendance pages", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-02T04:00:00Z")); // 09:30 IST
  });

  it("lets an employee check in and shows the time", async () => {
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path === "/me/attendance/today") return Promise.resolve(today);
      if (path.startsWith("/me/attendance?")) return Promise.resolve(month);
      if (path === "/me/attendance/check-in" && options?.method === "POST") {
        return Promise.resolve({ ...today, can_check_in: false, can_check_out: true, day: { ...blankDay, status: "checked_in", check_in_time: "09:20" } });
      }
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
    render(<MemoryRouter><MyAttendancePage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Check in" }));
    await waitFor(() => expect(mocks.toast.success).toHaveBeenCalledWith("Checked in at 09:20 IST."));
    expect(await screen.findByRole("button", { name: "Check out" })).toBeInTheDocument();
    expect(screen.getByText("Loss of pay (LOP)")).toBeInTheDocument();
  });

  it("lets HR correct a past day with a reason", async () => {
    mocks.apiRequest.mockImplementation((path, options) => {
      if (options?.method === "PUT") return Promise.resolve(month);
      if (path.startsWith("/attendance/employees/emp-1?")) return Promise.resolve(month);
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
    render(
      <MemoryRouter initialEntries={["/attendance/emp-1?month=2026-12"]}>
        <Routes><Route path="/attendance/:employeeId" element={<EmployeeAttendancePage />} /></Routes>
      </MemoryRouter>
    );
    fireEvent.click(await screen.findByRole("gridcell", { name: /^2026-12-01/ }));
    fireEvent.change(screen.getByLabelText("Check-in (IST)"), { target: { value: "09:00" } });
    fireEvent.change(screen.getByLabelText("Check-out (IST)"), { target: { value: "18:00" } });
    fireEvent.change(screen.getByLabelText(/^Reason/), { target: { value: "Forgot to check in" } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/attendance/employees/emp-1/days/2026-12-01", {
      method: "PUT",
      body: { reason: "Forgot to check in", check_in: "09:00", check_out: "18:00" }
    }));
  });
});
