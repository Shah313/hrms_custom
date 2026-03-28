"""
api.py — Whitelisted API endpoints for hrms_custom
====================================================
Includes real-time webhook receiver for HikVision device push events.
"""

import json
import frappe
from frappe.utils import now_datetime, get_datetime

from hrms_custom.device_communicator import HikvisionDeviceCommunicator
from hrms_custom.attendance_sync import AttendanceSynchronizer


# ── Real-time webhook receiver ─────────────────────────────────────────────────

@frappe.whitelist(allow_guest=True)
def receive_tap():
    """
    Real-time push receiver for HikVision device events.
    Device sends multipart/form-data POST with field 'event_log' containing JSON.

    Device config URL:
      http://192.168.100.176:8000/api/method/hrms_custom.api.receive_tap
    """
    try:
        event_data = _parse_device_push()
        if not event_data:
            frappe.response["http_status_code"] = 200
            return {"status": "ignored", "reason": "unparseable"}

        ac_event = event_data.get("AccessControllerEvent", {})
        if not ac_event:
            frappe.response["http_status_code"] = 200
            return {"status": "ignored", "reason": "not_access_control"}

        # IMPORTANT: Device push uses different majorEventType than ISAPI poll.
        # ISAPI poll:  majorEventType=5 for access events
        # Device push: majorEventType=2 with subEventType=1024 for access events
        # Most reliable filter = employeeNoString presence (same as polling approach)
        # System events (door open etc.) never have employeeNoString.
        employee_no = str(ac_event.get("employeeNoString") or "").strip()
        if not employee_no:
            # Log the major type for debugging
            major = ac_event.get("majorEventType", 0)
            frappe.response["http_status_code"] = 200
            return {"status": "ignored", "reason": f"no_employee_no (major={major})"}

        # Parse timestamp
        raw_time = event_data.get("dateTime", "")
        if not raw_time or "1970" in raw_time:
            frappe.response["http_status_code"] = 200
            return {"status": "ignored", "reason": "bad_timestamp"}

        attendance_time = raw_time[:19].replace("T", " ")

        # Find device by IP
        device_ip   = event_data.get("ipAddress", "")
        device_name = frappe.db.get_value(
            "Hikvision Device",
            {"ip_address": device_ip, "status": "Active"},
            "name"
        )
        if not device_name:
            frappe.response["http_status_code"] = 200
            return {"status": "ignored", "reason": f"unknown_ip:{device_ip}"}

        # Map verify mode
        verify_mode = ac_event.get("currentVerifyMode", "")
        verify_map  = {
            "fp": "FINGERPRINT", "fingerPrint": "FINGERPRINT",
            "face": "FACE",      "faceAndFp":   "FACE",
            "card": "CARD",      "cardAndFp":   "CARD",
        }
        verify_type = verify_map.get(verify_mode, "FINGERPRINT")

        # Deduplication
        att_datetime = get_datetime(attendance_time)
        existing = frappe.db.exists("Hikvision Attendance Log", {
            "device":          device_name,
            "employee_no":     employee_no,
            "attendance_time": att_datetime,
        })
        if existing:
            frappe.response["http_status_code"] = 200
            return {"status": "duplicate", "existing": existing}

        # Create log — after_insert will create Employee Checkin automatically
        log_doc = frappe.get_doc({
            "doctype":         "Hikvision Attendance Log",
            "device":          device_name,
            "employee_no":     employee_no,
            "employee_name":   (ac_event.get("name") or "").strip() or None,
            "attendance_time": att_datetime,
            "verify_type":     verify_type,
            "status_code":     str(ac_event.get("subEventType", "0")),
            "device_sn":       event_data.get("macAddress", ""),
            "is_processed":    0,
        })
        log_doc.insert(ignore_permissions=True)
        frappe.db.commit()

        frappe.response["http_status_code"] = 200
        return {
            "status":      "created",
            "log_name":    log_doc.name,
            "employee_no": employee_no,
            "time":        attendance_time,
        }

    except Exception:
        frappe.log_error(frappe.get_traceback(), "HikVision Webhook Error")
        frappe.response["http_status_code"] = 200
        return {"status": "error"}


def _parse_device_push():
    """Parse multipart/form-data from device. Field name is 'event_log'."""
    try:
        event_log = frappe.form_dict.get("event_log")
        if event_log:
            return json.loads(event_log)
        # Fallback: raw JSON body
        if frappe.request and frappe.request.data:
            body = frappe.request.data
            if isinstance(body, bytes):
                body = body.decode("utf-8")
            return json.loads(body)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "HikVision Push Parse Error")
    return None




@frappe.whitelist()
def get_all_device_logs(device_name, from_date=None, to_date=None):
    """
    Fetch device logs for a specific date range.
    Called by Get All Logs button on Hikvision Device form.
    from_date / to_date: YYYY-MM-DD strings passed from JS date picker.
    Defaults to today if not provided.
    """
    from datetime import datetime

    device = frappe.get_doc("Hikvision Device", device_name)

    if device.status != "Active":
        return {"success": False, "message": "Device is not Active."}

    try:
        if from_date:
            start_time = datetime.strptime(str(from_date), "%Y-%m-%d").replace(
                hour=0, minute=0, second=0)
        else:
            # No date = All Time — use wide range to get everything on device
            start_time = datetime(2000, 1, 1, 0, 0, 0)

        if to_date:
            end_time = datetime.strptime(str(to_date), "%Y-%m-%d").replace(
                hour=23, minute=59, second=59)
        else:
            # No date = All Time
            end_time = datetime(2099, 12, 31, 23, 59, 59)

        communicator = HikvisionDeviceCommunicator(device)
        records = communicator.get_attendance_records(
            start_time=start_time,
            end_time=end_time
        )

        logs_created       = 0
        skipped_duplicates = 0
        errors             = 0
        syncer = AttendanceSynchronizer(device_name)

        for record in records:
            result = syncer._create_attendance_log(device, record)
            if result.get("created"):
                logs_created += 1
            elif result.get("reason") == "error":
                errors += 1
            else:
                skipped_duplicates += 1

        frappe.db.commit()

        return {
            "success":            True,
            "device":             device.device_name,
            "from_date":          str(from_date or start_time.date()),
            "to_date":            str(to_date or end_time.date()),
            "total_on_device":    len(records),
            "logs_created":       logs_created,
            "skipped_duplicates": skipped_duplicates,
            "errors":             errors,
        }

    except Exception:
        frappe.log_error(frappe.get_traceback(), "Hikvision Get All Logs Error")
        return {
            "success": False,
            "message": frappe.get_traceback()[-300:],
        }

# ── Existing endpoints ─────────────────────────────────────────────────────────

@frappe.whitelist()
def test_device_connection(device_name):
    device       = frappe.get_doc("Hikvision Device", device_name)
    communicator = HikvisionDeviceCommunicator(device)
    return communicator.test_connection()


@frappe.whitelist()
def pull_employees_from_device(device_name):
    device       = frappe.get_doc("Hikvision Device", device_name)
    communicator = HikvisionDeviceCommunicator(device)
    employees    = communicator.get_employees_from_device()
    return {"total": len(employees), "employees": employees}


@frappe.whitelist()
def sync_device_attendance(device_name):
    synchronizer = AttendanceSynchronizer(device_name)
    return synchronizer.sync_single_device()


@frappe.whitelist()
def get_unprocessed_logs(limit=50):
    logs = frappe.get_all(
        "Hikvision Attendance Log",
        filters={"is_processed": 0},
        fields=["name", "device", "employee_no", "employee_name",
                "attendance_time", "verify_type", "error_message"],
        order_by="attendance_time asc",
        limit=int(limit)
    )
    return {"count": len(logs), "logs": logs}


@frappe.whitelist()
def retry_failed_logs():
    from hrms_custom.doctype.hikvision_attendance_log.hikvision_attendance_log import (
        retry_failed_logs as _retry
    )
    return _retry()


@frappe.whitelist()
def get_sync_summary():
    devices = frappe.get_all(
        "Hikvision Device",
        fields=["name", "device_name", "ip_address", "status", "last_sync"]
    )
    unprocessed     = frappe.db.count("Hikvision Attendance Log", {"is_processed": 0})
    processed_today = frappe.db.count(
        "Hikvision Attendance Log",
        {"is_processed": 1, "processed_time": [">=", frappe.utils.today()]}
    )
    return {
        "devices":          devices,
        "unprocessed_logs": unprocessed,
        "processed_today":  processed_today,
    }




