"""
HikvisionAttendanceLog DocType Controller
==========================================
Converts raw device tap events into ERPNext Employee Checkins.

Flow:
  1. before_insert  → resolve ERPNext employee via Employee Device Mapping
  2. after_insert   → enqueue process_log() as background job
  3. process_log()  → create Employee Checkin (IN/OUT smart detection)
  4. ERPNext Auto Attendance (nightly) → marks Present/Absent from Checkins
"""

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime, get_datetime


class HikvisionAttendanceLog(Document):

    def before_insert(self):
        self._resolve_employee()

    def after_insert(self):
        if not self.is_processed:
            # Process directly inline — more reliable than background queue
            try:
                process_log(self.name)
            except Exception:
                frappe.log_error(frappe.get_traceback(), "Hikvision After Insert Error")

    def _resolve_employee(self):
        if not self.employee_no:
            return

        employee = frappe.db.get_value(
            "Employee Device Mapping",
            {"device_employee_no": self.employee_no},
            "employee"
        )

        if employee:
            self.erpnext_employee = employee
            if not self.employee_name or self.employee_name.startswith("Unknown"):
                name = frappe.db.get_value("Employee", employee, "employee_name")
                if name:
                    self.employee_name = name
        else:
            if not self.employee_name:
                self.employee_name = f"Unknown ({self.employee_no})"

    def mark_processed(self, checkin_name=None):
        self.db_set("is_processed", 1)
        self.db_set("processed_time", now_datetime())
        if checkin_name:
            self.db_set("erpnext_attendance", checkin_name)

    def mark_failed(self, error_msg):
        self.db_set("error_message", str(error_msg)[:500])


# ── Background processor ───────────────────────────────────────────────────────

@frappe.whitelist()
def process_log(log_name):
    """
    Background job: convert one HikvisionAttendanceLog into Employee Checkin.

    IN/OUT smart detection:
      - First checkin of the day  → IN
      - Any subsequent checkin    → OUT  (last tap of day = checkout time)
    """
    log = None
    try:
        log = frappe.get_doc("Hikvision Attendance Log", log_name)

        if log.is_processed:
            return  # already handled

        # ── 1. Resolve employee ────────────────────────────────────────────────
        employee = log.erpnext_employee

        if not employee:
            # Retry lookup — mapping may have been created after log insert
            employee = frappe.db.get_value(
                "Employee Device Mapping",
                {"device_employee_no": log.employee_no},
                "employee"
            )

        if not employee:
            log.mark_failed(
                f"No Employee Device Mapping for device employee no '{log.employee_no}'. "
                f"Create a mapping in Hrms Custom → Employee Device Mapping."
            )
            frappe.db.commit()
            return

        # ── 2. Determine IN or OUT ─────────────────────────────────────────────
        tap_datetime = get_datetime(log.attendance_time)
        tap_date     = tap_datetime.date()
        log_type     = _determine_log_type(employee, tap_date)

        # ── 3. Skip exact duplicate checkins ──────────────────────────────────
        existing_checkin = frappe.db.exists(
            "Employee Checkin",
            {"employee": employee, "time": log.attendance_time}
        )
        if existing_checkin:
            log.mark_processed(existing_checkin)
            frappe.db.commit()
            return

        # ── 4. Create Employee Checkin ─────────────────────────────────────────
        checkin = frappe.get_doc({
            "doctype":  "Employee Checkin",
            "employee": employee,
            "time":     log.attendance_time,
            "log_type": log_type,
        })
        checkin.insert(ignore_permissions=True)

        log.mark_processed(checkin.name)
        frappe.db.commit()

    except Exception:
        frappe.log_error(frappe.get_traceback(), "Hikvision Log Processing Error")
        try:
            if log:
                log.mark_failed(frappe.get_traceback()[-500:])
                frappe.db.commit()
        except Exception:
            pass


def _determine_log_type(employee, tap_date):
    """
    First checkin today → IN
    Any subsequent     → OUT
    """
    existing = frappe.db.sql(
        """
        SELECT name FROM `tabEmployee Checkin`
        WHERE employee = %s AND DATE(time) = %s
        ORDER BY time ASC LIMIT 1
        """,
        (employee, tap_date),
        as_dict=True
    )
    return "IN" if not existing else "OUT"


# ── Whitelisted helpers ────────────────────────────────────────────────────────

@frappe.whitelist()
def retry_failed_logs():
    """Re-queue all unprocessed logs that have an error message."""
    failed_logs = frappe.get_all(
        "Hikvision Attendance Log",
        filters={"is_processed": 0, "error_message": ["!=", ""]},
        pluck="name",
        limit=200
    )

    for log_name in failed_logs:
        frappe.db.set_value(
            "Hikvision Attendance Log", log_name, "error_message", ""
        )
        frappe.db.commit()
        process_log(log_name)

    frappe.db.commit()
    return {"retried_logs": len(failed_logs)}


@frappe.whitelist()
def get_unprocessed_count():
    return frappe.db.count("Hikvision Attendance Log", {"is_processed": 0})


@frappe.whitelist()
def cleanup_old_logs(days=30):
    """Delete processed logs older than X days to keep DB clean."""
    from frappe.utils import add_days, today
    cutoff = add_days(today(), -int(days))
    deleted = frappe.db.delete(
        "Hikvision Attendance Log",
        {
            "is_processed": 1,
            "attendance_time": ["<", cutoff]
        }
    )
    frappe.db.commit()
    return f"Deleted logs older than {days} days (before {cutoff})"