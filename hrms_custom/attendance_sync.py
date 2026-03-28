"""
AttendanceSynchronizer
=======================
Orchestrates pull-from-device → save-to-Hikvision Attendance Log pipeline.

Called by:
  - Scheduler (hooks.py cron)    →  sync_all_active_devices()
  - UI button / api.py           →  AttendanceSynchronizer(device_name).sync_single_device()

Deduplication:
  DB check on (device + employee_no + attendance_time) prevents double inserts.
"""

import frappe
from frappe.utils import now_datetime, get_datetime
from datetime import datetime

from hrms_custom.device_communicator import HikvisionDeviceCommunicator


class AttendanceSynchronizer:

    def __init__(self, device_name=None):
        self.device_name = device_name

    # ── Public entry points ────────────────────────────────────────────────────

    def sync_single_device(self):
        """
        Full sync for one device:
          1. Validate device is Active
          2. Fetch events from device (from last_sync to now)
          3. Insert new Hikvision Attendance Logs
          4. Update device.last_sync
        Returns a result dict for API/UI.
        """
        device = frappe.get_doc("Hikvision Device", self.device_name)

        if device.status != "Active":
            return {
                "success": False,
                "message": f"Device '{device.name}' is not Active."
            }

        try:
            communicator = HikvisionDeviceCommunicator(device)

            # Sync window: last_sync → now (or start of today if never synced)
            if device.last_sync:
                start_time = get_datetime(device.last_sync)
                # Ensure plain datetime (not frappe datetime wrapper)
                start_time = datetime(
                    start_time.year, start_time.month, start_time.day,
                    start_time.hour, start_time.minute, start_time.second
                )
            else:
                start_time = datetime.now().replace(
                    hour=0, minute=0, second=0, microsecond=0
                )

            end_time = datetime.now()

            records = communicator.get_attendance_records(
                start_time=start_time,
                end_time=end_time
            )

            logs_created       = 0
            skipped_duplicates = 0
            errors             = 0

            for record in records:
                result = self._create_attendance_log(device, record)
                if result.get("created"):
                    logs_created += 1
                elif result.get("reason") == "error":
                    errors += 1
                else:
                    skipped_duplicates += 1

            device.db_set("last_sync", now_datetime(), update_modified=False)
            frappe.db.commit()

            return {
                "success":            True,
                "device":             device.name,
                "records_fetched":    len(records),
                "logs_created":       logs_created,
                "skipped_duplicates": skipped_duplicates,
                "errors":             errors,
            }

        except Exception:
            frappe.log_error(frappe.get_traceback(), "Hikvision Attendance Sync Error")
            return {
                "success": False,
                "device":  self.device_name,
                "message": frappe.get_traceback()[-300:],
            }

    # ── Internal ───────────────────────────────────────────────────────────────

    def _create_attendance_log(self, device, record):
        """Insert one event into Hikvision Attendance Log with deduplication."""
        employee_no     = (record.get("employee_no") or "").strip()
        attendance_time = record.get("attendance_time")
        verify_type     = (record.get("verify_type") or "FINGERPRINT").strip().upper()
        status_code     = (record.get("status_code") or "0").strip()
        device_sn       = (record.get("device_sn") or "").strip()
        employee_name   = (record.get("employee_name") or "").strip()

        if not employee_no or not attendance_time:
            return {"created": False, "reason": "missing_data"}

        if verify_type not in ("FINGERPRINT", "FACE", "CARD"):
            verify_type = "FINGERPRINT"

        try:
            att_datetime = get_datetime(attendance_time)
        except Exception:
            return {"created": False, "reason": "invalid_datetime"}

        # Deduplication check
        existing = frappe.db.exists(
            "Hikvision Attendance Log",
            {
                "device":          device.name,
                "employee_no":     employee_no,
                "attendance_time": att_datetime,
            }
        )
        if existing:
            return {"created": False, "reason": "duplicate"}

        try:
            log_doc = frappe.get_doc({
                "doctype":         "Hikvision Attendance Log",
                "device":          device.name,
                "employee_no":     employee_no,
                "employee_name":   employee_name or None,
                "attendance_time": att_datetime,
                "verify_type":     verify_type,
                "status_code":     status_code,
                "device_sn":       device_sn,
                "is_processed":    0,
            })
            log_doc.insert(ignore_permissions=True)
            return {"created": True, "log_name": log_doc.name}

        except Exception:
            frappe.log_error(frappe.get_traceback(), "Hikvision Create Log Error")
            return {"created": False, "reason": "error"}


# ── Scheduler entry point ──────────────────────────────────────────────────────

def sync_all_active_devices():
    """
    Called by Frappe scheduler every 5 minutes (defined in hooks.py).
    Syncs all Active Hikvision devices. One failure does not block others.
    """
    device_names = frappe.get_all(
        "Hikvision Device",
        filters={"status": "Active"},
        pluck="name"
    )

    if not device_names:
        return

    results = []
    for device_name in device_names:
        try:
            syncer = AttendanceSynchronizer(device_name)
            result = syncer.sync_single_device()
            results.append(result)

            if result.get("success"):
                frappe.logger().info(
                    f"Hikvision sync OK — {device_name}: "
                    f"{result['logs_created']} new, "
                    f"{result['skipped_duplicates']} skipped"
                )
            else:
                frappe.logger().warning(
                    f"Hikvision sync FAILED — {device_name}: {result.get('message')}"
                )

        except Exception:
            frappe.log_error(
                frappe.get_traceback(),
                f"Hikvision Scheduler Error — {device_name}"
            )

    return results