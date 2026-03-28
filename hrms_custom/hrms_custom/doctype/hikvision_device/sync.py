from __future__ import annotations

from datetime import datetime, timedelta

import frappe
from frappe.utils import now_datetime

from .hikvision_client import HikvisionISAPIClient

# HRMS official method for creating Employee Checkin based on Attendance Device ID
# /api/method/hrms.hr.doctype.employee_checkin.employee_checkin.add_log_based_on_employee_field
# Docs: Frappe HR biometric integration page :contentReference[oaicite:7]{index=7}
from hrms.hr.doctype.employee_checkin.employee_checkin import add_log_based_on_employee_field


def _fmt_isapi(dt: datetime) -> str:
    # Hikvision typically accepts "YYYY-MM-DDThh:mm:ss"
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _safe_dt(val) -> datetime | None:
    if not val:
        return None
    if isinstance(val, datetime):
        return val
    # Frappe stores as string sometimes
    return frappe.utils.get_datetime(val)


@frappe.whitelist()
def run_hikvision_sync():
    """
    Manual trigger (you can call from bench console or a button).
    """
    return sync_all_enabled_devices()


def sync_all_enabled_devices():
    settings = frappe.get_all(
        "Hikvision Attendance Settings",
        filters={"is_enabled": 1},
        fields=["name"],
    )
    out = []
    for s in settings:
        out.append(sync_one_device(s["name"]))
    return out


def sync_one_device(settings_name: str):
    st = frappe.get_doc("Hikvision Attendance Settings", settings_name)

    timeout = int(st.timeout_seconds or 15)
    port = int(st.port or 80)

    client = HikvisionISAPIClient(
        ip=st.ip,
        port=port,
        username=st.username,
        password=st.get_password("password"),
        use_https=False,  # flip if you use https
        verify_tls=bool(st.verify_tls),
        timeout=timeout,
    )

    # Cursor strategy:
    # - Always look back N minutes (in case device sent delayed logs)
    # - De-dupe using last_event_time + last_event_key and hashing
    lookback = int(st.sync_window_minutes or 180)

    last_time = _safe_dt(st.last_event_time)
    if last_time:
        start_dt = min(last_time, now_datetime()) - timedelta(minutes=lookback)
    else:
        start_dt = now_datetime() - timedelta(minutes=lookback)

    end_dt = now_datetime() + timedelta(minutes=5)

    start_time = _fmt_isapi(start_dt)
    end_time = _fmt_isapi(end_dt)

    inserted = 0
    scanned = 0
    max_results = 50
    pos = 0

    newest_time = last_time
    newest_key = st.last_event_key or ""

    while True:
        data = client.search_access_events(
            start_time=start_time,
            end_time=end_time,
            search_pos=pos,
            max_results=max_results,
        )

        # Common response shapes vary by firmware.
        # We try to safely access the list.
        evt_block = data.get("AcsEvent", data)
        evt_list = (
            evt_block.get("InfoList", [])
            or evt_block.get("AcsEventInfo", [])
            or evt_block.get("eventList", [])
            or []
        )

        if not evt_list:
            break

        for evt in evt_list:
            scanned += 1

            # Time field varies: "time" is common.
            t_str = evt.get("time") or evt.get("eventTime") or evt.get("attendanceTime")
            if not t_str:
                continue

            # normalize time (strip timezone if any)
            # examples often look like "2024-02-19T08:15:22"
            t_norm = t_str.replace("Z", "")
            ts = frappe.utils.get_datetime(t_norm)

            event_key = client.make_event_key(evt)

            # Skip if we've already processed:
            if last_time and ts < last_time:
                continue
            if last_time and ts == last_time and newest_key and event_key <= newest_key:
                continue

            # Determine employee identifier from device:
            # Most common: employeeNoString; fallback cardNo.
            emp_val = evt.get("employeeNoString") or evt.get("employeeNo") or evt.get("cardNo")
            if not emp_val:
                continue

            # log_type mapping:
            # Many terminals don’t reliably send IN/OUT.
            # If you can detect direction from eventType/minor/verifyMode, map here.
            log_type = "IN"

            # Insert checkin via HRMS helper (recommended by Frappe docs) :contentReference[oaicite:8]{index=8}
            try:
                add_log_based_on_employee_field(
                    employee_field_value=str(emp_val),
                    timestamp=str(ts),
                    device_id=st.device_id_tag or "",
                    log_type=log_type,
                    employee_fieldname="attendance_device_id",
                )
                inserted += 1
            except Exception:
                # Don’t fail full sync on one bad record
                frappe.log_error(
                    title="Hikvision Attendance Sync: Failed insert",
                    message=frappe.get_traceback(),
                )

            # update cursor candidates
            if (newest_time is None) or (ts > newest_time) or (ts == newest_time and event_key > newest_key):
                newest_time = ts
                newest_key = event_key

        # pagination
        pos += len(evt_list)
        if len(evt_list) < max_results:
            break

    # commit cursor update
    if newest_time:
        st.last_event_time = newest_time
        st.last_event_key = newest_key

    st.save(ignore_permissions=True)
    frappe.db.commit()

    return {
        "device": st.device_name or st.name,
        "ip": st.ip,
        "window_start": start_time,
        "window_end": end_time,
        "scanned": scanned,
        "inserted": inserted,
        "cursor_time": str(st.last_event_time) if st.last_event_time else None,
    }