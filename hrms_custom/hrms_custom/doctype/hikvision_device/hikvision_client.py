import json
import hashlib
import requests
from requests.auth import HTTPDigestAuth


class HikvisionISAPIClient:
    """
    Minimal ISAPI client for Hikvision Access Control terminals using Digest auth.
    """

    def __init__(self, ip, port, username, password, use_https=False, verify_tls=False, timeout=15):
        scheme = "https" if use_https else "http"
        self.base = f"{scheme}://{ip}:{port}".rstrip("/")
        self.auth = HTTPDigestAuth(username, password)
        self.verify_tls = verify_tls
        self.timeout = timeout

    def get_device_info(self):
        # Often available on Hikvision devices
        url = f"{self.base}/ISAPI/System/deviceInfo"
        r = requests.get(url, auth=self.auth, verify=self.verify_tls, timeout=self.timeout)
        r.raise_for_status()
        return r.text  # XML usually

    def search_access_events(self, start_time, end_time, search_pos=0, max_results=50):
        """
        Common endpoint used for access events retrieval:
        POST /ISAPI/AccessControl/AcsEvent?format=json
        (Seen used in multiple Hikvision access-control terminals.)
        :contentReference[oaicite:4]{index=4}
        """
        url = f"{self.base}/ISAPI/AccessControl/AcsEvent?format=json"

        payload = {
            "AcsEventCond": {
                "searchID": "1",
                "searchResultPosition": int(search_pos),
                "maxResults": int(max_results),
                "startTime": start_time,  # "YYYY-MM-DDThh:mm:ss"
                "endTime": end_time,
                # "major": 0,
                # "minor": 0,
                "timeReverseOrder": False
            }
        }

        r = requests.post(
            url,
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
            auth=self.auth,
            verify=self.verify_tls,
            timeout=self.timeout,
        )
        r.raise_for_status()
        return r.json()

    @staticmethod
    def make_event_key(evt: dict) -> str:
        """
        Deterministic key for de-duplication.
        Uses most-common fields found in Hikvision event payloads.
        """
        parts = [
            str(evt.get("time", "")),
            str(evt.get("employeeNoString", evt.get("employeeNo", ""))),
            str(evt.get("cardNo", "")),
            str(evt.get("serialNo", "")),
            str(evt.get("doorNo", "")),
            str(evt.get("eventType", evt.get("minor", ""))),
        ]
        raw = "|".join(parts)
        return hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()