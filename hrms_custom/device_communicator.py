"""
HikvisionDeviceCommunicator
============================
Handles all HTTP communication with the Hikvision DS-K1T342EFWX terminal.

KEY FACTS proven by live device testing:
  - Auth        : HTTP Digest (Basic auth returns "Invalid Operation")
  - Users       : POST /ISAPI/AccessControl/UserInfo/Search?format=json
  - Events      : POST /ISAPI/AccessControl/AcsEvent?format=json
                    major=5, minor=0 (firmware uses minor=38, not 8)
  - Device info : GET  /ISAPI/System/deviceInfo
  - Timestamps  : Device returns PKT local time — server must also be PKT
                    Run: sudo timedatectl set-timezone Asia/Karachi
  - 1970-01-01  : Device clock was not set — skip these events
  - startTime/endTime in payload causes 400 on this firmware — always omit
"""

import frappe
import requests
from requests.auth import HTTPDigestAuth
from datetime import datetime, timedelta


SUCCESSFUL_TAP_MINOR = 0  # 0 = no minor filter, rely on employeeNoString presence

VERIFY_MODE_MAP = {
    "fp":             "FINGERPRINT",
    "fingerPrint":    "FINGERPRINT",
    "face":           "FACE",
    "faceAndFp":      "FACE",
    "card":           "CARD",
    "cardAndFp":      "CARD",
    "cardOrFaceOrFp": "FINGERPRINT",
}


class HikvisionDeviceCommunicator:

    def __init__(self, device_doc):
        self.device   = device_doc
        port          = device_doc.port or 80
        self.base_url = f"http://{device_doc.ip_address}:{port}"
        self.username = device_doc.username
        self.password = (
            device_doc.get_password("password")
            if device_doc.password else ""
        )
        self.auth    = HTTPDigestAuth(self.username, self.password)
        self.session = requests.Session()

    # ── Internal helpers ───────────────────────────────────────────────────────

    def _get(self, endpoint, timeout=15):
        url      = f"{self.base_url}{endpoint}"
        response = self.session.get(url, auth=self.auth, timeout=timeout)
        response.raise_for_status()
        return response

    def _post(self, endpoint, payload, timeout=20):
        url      = f"{self.base_url}{endpoint}"
        response = self.session.post(
            url,
            json=payload,
            auth=self.auth,
            timeout=timeout,
            headers={"Content-Type": "application/json"}
        )
        response.raise_for_status()
        return response

    # ── Public API ─────────────────────────────────────────────────────────────

    def test_connection(self):
        try:
            response = self._get("/ISAPI/System/deviceInfo", timeout=10)
            info     = self._parse_device_info_xml(response.text)
            return {
                "success":      True,
                "status_code":  response.status_code,
                "message":      "Connection successful",
                "device_model": info.get("model", ""),
                "firmware":     info.get("firmwareVersion", ""),
                "serial":       info.get("serialNumber", ""),
            }
        except requests.exceptions.ConnectionError:
            return {"success": False, "message": f"Cannot reach {self.base_url} — check IP and network"}
        except requests.exceptions.Timeout:
            return {"success": False, "message": "Connection timed out"}
        except requests.exceptions.HTTPError as e:
            return {"success": False, "message": f"HTTP {e.response.status_code}: {e.response.text[:200]}"}
        except Exception as e:
            frappe.log_error(frappe.get_traceback(), "Hikvision Test Connection Error")
            return {"success": False, "message": str(e)}

    def get_employees_from_device(self):
        all_users  = []
        position   = 0
        batch_size = 20

        while True:
            payload = {
                "UserInfoSearchCond": {
                    "searchID":             "1",
                    "searchResultPosition": position,
                    "maxResults":           batch_size
                }
            }
            try:
                response = self._post(
                    "/ISAPI/AccessControl/UserInfo/Search?format=json",
                    payload,
                    timeout=30
                )
                data   = response.json()
                search = data.get("UserInfoSearch", {})
                users  = search.get("UserInfo", [])

                for u in users:
                    employee_no = str(u.get("employeeNo", "")).strip()
                    if not employee_no:
                        continue
                    all_users.append({
                        "employee_no": employee_no,
                        "name":        (u.get("name") or "").strip(),
                        "num_fp":      u.get("numOfFP", 0),
                        "num_face":    u.get("numOfFace", 0),
                        "num_card":    u.get("numOfCard", 0),
                        "user_type":   u.get("userType", "normal"),
                    })

                total     = search.get("totalMatches", 0)
                position += len(users)

                if position >= total or not users:
                    break

            except Exception:
                frappe.log_error(frappe.get_traceback(), "Hikvision Get Employees Error")
                break

        return all_users

    def get_attendance_records(self, start_time=None, end_time=None):
        """
        Pull attendance tap events from device.

        DS-K1T342EFWX firmware V3.3.5: startTime/endTime in payload causes
        400 Bad Request — they are intentionally omitted. All events are
        fetched and filtered by timestamp in Python.

        Requires server timezone = Asia/Karachi to match device timestamps.
        """
        if not start_time:
            start_time = datetime.now() - timedelta(hours=24)
        if not end_time:
            end_time = datetime.now()

        all_records = []
        position    = 0
        batch_size  = 50

        while True:
            payload = {
                "AcsEventCond": {
                    "searchID":             "1",
                    "searchResultPosition": position,
                    "maxResults":           batch_size,
                    "major":                5,
                    "minor":                SUCCESSFUL_TAP_MINOR,
                    # startTime / endTime intentionally omitted
                }
            }

            try:
                response = self._post(
                    "/ISAPI/AccessControl/AcsEvent?format=json",
                    payload,
                    timeout=30
                )
                data   = response.json()
                acs    = data.get("AcsEvent", {})
                events = acs.get("InfoList", [])
                total  = acs.get("totalMatches", 0)

                for event in events:
                    record = self._parse_acs_event(event)
                    if record:
                        try:
                            event_time = datetime.strptime(
                                record["attendance_time"], "%Y-%m-%d %H:%M:%S"
                            )
                            if start_time <= event_time <= end_time:
                                all_records.append(record)
                        except Exception:
                            pass  # skip unparseable timestamps silently

                position += len(events)

                if position >= total or not events:
                    break

                # Smart early exit: if ALL events in this batch are older
                # than start_time, no need to fetch more pages.
                # Device returns events newest-first, so once we see events
                # older than start_time we can stop.
                if events and start_time:
                    oldest_in_batch = events[-1].get("time", "")
                    if oldest_in_batch and "1970" not in oldest_in_batch:
                        try:
                            oldest_clean = oldest_in_batch[:19].replace("T", " ")
                            oldest_dt = datetime.strptime(oldest_clean, "%Y-%m-%d %H:%M:%S")
                            if oldest_dt < start_time:
                                break  # all remaining pages are older — stop
                        except Exception:
                            pass  # can't parse, keep fetching

            except Exception:
                frappe.log_error(
                    frappe.get_traceback(),
                    "Hikvision Get Attendance Records Error"
                )
                break

        return all_records

    # ── Parsers ────────────────────────────────────────────────────────────────

    def _parse_acs_event(self, event):
        employee_no = str(event.get("employeeNoString") or "").strip()
        if not employee_no:
            return None  # system event, not a person tap

        raw_time = event.get("time", "")
        if not raw_time or "1970-01-01" in raw_time:
            return None  # device clock was not set

        attendance_time = self._normalize_datetime(raw_time)
        if not attendance_time:
            return None

        verify_mode = event.get("currentVerifyMode", "")
        verify_type = VERIFY_MODE_MAP.get(verify_mode, "FINGERPRINT")

        return {
            "employee_no":     employee_no,
            "employee_name":   (event.get("name") or "").strip(),
            "attendance_time": attendance_time,
            "verify_type":     verify_type,
            "status_code":     str(event.get("minor", "0")),
            "device_sn":       "",
            "serial_no":       event.get("serialNo", 0),
        }

    def _parse_device_info_xml(self, xml_text):
        import xml.etree.ElementTree as ET
        info = {}
        try:
            root = ET.fromstring(xml_text)
            for child in root:
                tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
                info[tag] = child.text or ""
        except Exception:
            pass
        return info

    def _normalize_datetime(self, dt_str):
        """
        "2026-03-13T03:29:25+05:00"  →  "2026-03-13 03:29:25"
        Takes first 19 chars, replaces T with space, validates.
        Timezone offset stripped — device and server both run PKT.
        """
        if not dt_str:
            return None
        try:
            clean = dt_str[:19].replace("T", " ")
            datetime.strptime(clean, "%Y-%m-%d %H:%M:%S")
            return clean
        except Exception:
            pass
        frappe.log_error(
            f"Could not parse datetime: {dt_str}",
            "Hikvision Datetime Parse Error"
        )
        return None