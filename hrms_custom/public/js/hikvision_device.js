// hrms_custom/public/js/hikvision_device.js
// Wires the two action buttons on the Hikvision Device form.

frappe.ui.form.on("Hikvision Device", {

    // ── "Sync Attendance Now" button ─────────────────────────────────────────
    sync_attendance_now: function (frm) {
        if (frm.is_dirty()) {
            frappe.msgprint(__("Please save the device record first."));
            return;
        }

        frappe.confirm(
            __("Sync attendance records from <b>{0}</b> now?", [frm.doc.device_name]),
            function () {
                frappe.show_progress(__("Syncing..."), 0, 100, __("Connecting to device"));

                frappe.call({
                    method: "hrms_custom.api.sync_device_attendance",
                    args: { device_name: frm.doc.name },
                    freeze: true,
                    freeze_message: __("Fetching attendance records from device..."),
                    callback: function (r) {
                        frappe.hide_progress();
                        if (r.message && r.message.success) {
                            frappe.msgprint({
                                title: __("Sync Complete"),
                                indicator: "green",
                                message: __(
                                    "✅ Records Fetched: <b>{0}</b><br>"
                                    + "✅ New Logs Created: <b>{1}</b><br>"
                                    + "⏭ Duplicates Skipped: <b>{2}</b>",
                                    [
                                        r.message.records_fetched || 0,
                                        r.message.logs_created || 0,
                                        r.message.skipped_duplicates || 0,
                                    ]
                                )
                            });
                            frm.reload_doc();
                        } else {
                            frappe.msgprint({
                                title: __("Sync Failed"),
                                indicator: "red",
                                message: r.message
                                    ? r.message.message || __("Unknown error")
                                    : __("No response from server")
                            });
                        }
                    },
                    error: function () {
                        frappe.hide_progress();
                        frappe.msgprint({
                            title: __("Error"),
                            indicator: "red",
                            message: __("Failed to reach the server. Check Frappe logs.")
                        });
                    }
                });
            }
        );
    },

    // ── "Pull Employees from Device" button ──────────────────────────────────
    pull_employees_from_device: function (frm) {
        if (frm.is_dirty()) {
            frappe.msgprint(__("Please save the device record first."));
            return;
        }

        frappe.confirm(
            __("Pull employee list from <b>{0}</b>?<br><br>"
                + "This will show you all enrolled users on the device "
                + "so you can create Employee Device Mappings.", [frm.doc.device_name]),
            function () {
                frappe.call({
                    method: "hrms_custom.api.pull_employees_from_device",
                    args: { device_name: frm.doc.name },
                    freeze: true,
                    freeze_message: __("Fetching employees from device..."),
                    callback: function (r) {
                        if (!r.message) return;

                        const employees = r.message.employees || [];
                        const total = r.message.total || 0;

                        if (!employees.length) {
                            frappe.msgprint(__("No employees found on device."));
                            return;
                        }

                        // Build a readable HTML table
                        let rows = employees.map(function (e) {
                            return `<tr>
                                <td style="padding:4px 8px;border:1px solid #d1d8dd">${e.employee_no}</td>
                                <td style="padding:4px 8px;border:1px solid #d1d8dd">${e.name || "-"}</td>
                                <td style="padding:4px 8px;border:1px solid #d1d8dd;text-align:center">${e.num_fp || 0}</td>
                                <td style="padding:4px 8px;border:1px solid #d1d8dd;text-align:center">${e.num_face || 0}</td>
                                <td style="padding:4px 8px;border:1px solid #d1d8dd;text-align:center">${e.num_card || 0}</td>
                            </tr>`;
                        }).join("");

                        frappe.msgprint({
                            title: __("Device Employees ({0} found)", [total]),
                            indicator: "blue",
                            message:
                                `<p style="margin-bottom:8px">
                                    Use the <b>Device Employee No</b> column to fill the
                                    <b>Employee Device Mapping</b> DocType.
                                 </p>
                                 <table style="width:100%;border-collapse:collapse;font-size:13px">
                                    <thead>
                                        <tr style="background:#f0f4f8">
                                            <th style="padding:6px 8px;border:1px solid #d1d8dd;text-align:left">Device Employee No</th>
                                            <th style="padding:6px 8px;border:1px solid #d1d8dd;text-align:left">Name on Device</th>
                                            <th style="padding:6px 8px;border:1px solid #d1d8dd;text-align:center">Fingerprints</th>
                                            <th style="padding:6px 8px;border:1px solid #d1d8dd;text-align:center">Faces</th>
                                            <th style="padding:6px 8px;border:1px solid #d1d8dd;text-align:center">Cards</th>
                                        </tr>
                                    </thead>
                                    <tbody>${rows}</tbody>
                                 </table>`
                        });
                    }
                });
            }
        );
    },


    // ── "Get All Logs" button — date range OR all time ───────────────────────
    get_all_logs: function (frm) {
        if (frm.is_dirty()) {
            frappe.msgprint(__("Please save the device record first."));
            return;
        }

        let d = new frappe.ui.Dialog({
            title: __("Get Logs from Device"),
            fields: [
                {
                    fieldname: "fetch_type",
                    label:     __("Fetch Type"),
                    fieldtype: "Select",
                    options:   "Date Range\nAll Time (Everything on Device)",
                    default:   "Date Range",
                    reqd:      1,
                    onchange:  function() {
                        let val = d.get_value("fetch_type");
                        let isDateRange = val === "Date Range";
                        d.set_df_property("from_date", "hidden", !isDateRange);
                        d.set_df_property("to_date",   "hidden", !isDateRange);
                        d.set_df_property("date_info", "hidden", !isDateRange);
                        d.set_df_property("all_info",  "hidden", isDateRange);
                    }
                },
                {
                    fieldname: "from_date",
                    label:     __("From Date"),
                    fieldtype: "Date",
                    default:   frappe.datetime.get_today(),
                    reqd:      0
                },
                {
                    fieldname: "to_date",
                    label:     __("To Date"),
                    fieldtype: "Date",
                    default:   frappe.datetime.get_today(),
                    reqd:      0
                },
                {
                    fieldname: "date_info",
                    fieldtype: "HTML",
                    options:   "<p style='color:#8d99a6;font-size:12px'>"
                               + "💡 Fetches all taps from device for the selected date range.<br>"
                               + "Duplicates already in ERPNext will be skipped automatically."
                               + "</p>"
                },
                {
                    fieldname: "all_info",
                    fieldtype: "HTML",
                    hidden:    1,
                    options:   "<p style='color:#e2835e;font-size:12px'>"
                               + "⚠️ This fetches ALL events ever stored on device memory.<br>"
                               + "Note: Device has limited storage (~500-11000 events).<br>"
                               + "Older events may have been overwritten by newer ones.<br>"
                               + "Duplicates already in ERPNext will be skipped automatically."
                               + "</p>"
                }
            ],
            primary_action_label: __("Fetch Logs"),
            primary_action: function(values) {
                let fetch_type = values.fetch_type;
                let from_date  = null;
                let to_date    = null;

                if (fetch_type === "Date Range") {
                    if (!values.from_date || !values.to_date) {
                        frappe.msgprint(__("Please select both From Date and To Date."));
                        return;
                    }
                    if (values.from_date > values.to_date) {
                        frappe.msgprint(__("From Date cannot be after To Date."));
                        return;
                    }
                    from_date = values.from_date;
                    to_date   = values.to_date;
                }
                // If "All Time" — from_date and to_date stay null
                // Backend will use 2000-01-01 to 2099-12-31

                d.hide();

                let progress_msg = fetch_type === "Date Range"
                    ? __("Fetching logs from {0} to {1}...", [from_date, to_date])
                    : __("Fetching ALL historical logs from device... this may take a moment");

                frappe.show_progress(__("Fetching Logs..."), 0, 100, progress_msg);

                frappe.call({
                    method: "hrms_custom.api.get_all_device_logs",
                    args: {
                        device_name: frm.doc.name,
                        from_date:   from_date,
                        to_date:     to_date
                    },
                    freeze: true,
                    freeze_message: progress_msg,
                    callback: function(r) {
                        frappe.hide_progress();
                        if (r.message && r.message.success) {
                            let msg = r.message;
                            let date_label = fetch_type === "Date Range"
                                ? "📅 <b>" + msg.from_date + "</b> → <b>" + msg.to_date + "</b>"
                                : "📅 <b>All Time (entire device memory)</b>";

                            frappe.msgprint({
                                title: __("Logs Fetched"),
                                indicator: "green",
                                message:
                                    "<p style='margin-bottom:10px'>" + date_label + "</p>"
                                    + "<table style='width:100%;font-size:14px;border-collapse:collapse'>"
                                    + "<tr style='border-bottom:1px solid #eee'>"
                                    + "  <td style='padding:6px 0'>📡 Total records found on device</td>"
                                    + "  <td style='padding:6px 0'><b>" + (msg.total_on_device || 0) + "</b></td>"
                                    + "</tr>"
                                    + "<tr style='border-bottom:1px solid #eee'>"
                                    + "  <td style='padding:6px 0'>✅ New logs created in ERPNext</td>"
                                    + "  <td style='padding:6px 0'><b style='color:green'>"
                                    + (msg.logs_created || 0) + "</b></td>"
                                    + "</tr>"
                                    + "<tr style='border-bottom:1px solid #eee'>"
                                    + "  <td style='padding:6px 0'>⏭ Duplicates skipped</td>"
                                    + "  <td style='padding:6px 0'><b>" + (msg.skipped_duplicates || 0) + "</b></td>"
                                    + "</tr>"
                                    + "<tr>"
                                    + "  <td style='padding:6px 0'>❌ Errors</td>"
                                    + "  <td style='padding:6px 0'><b style='color:red'>"
                                    + (msg.errors || 0) + "</b></td>"
                                    + "</tr>"
                                    + "</table>"
                                    + (msg.logs_created > 0
                                        ? "<br><a href='/app/hikvision-attendance-log'>"
                                          + "→ View new logs in Hikvision Attendance Log</a>"
                                        : "<br><span style='color:#8d99a6'>No new logs — "
                                          + "all records already exist in ERPNext.</span>")
                            });
                            frm.reload_doc();
                        } else {
                            frappe.msgprint({
                                title: __("Failed"),
                                indicator: "red",
                                message: r.message
                                    ? r.message.message || __("Unknown error")
                                    : __("No response from server")
                            });
                        }
                    },
                    error: function() {
                        frappe.hide_progress();
                        frappe.msgprint({
                            title: __("Error"),
                            indicator: "red",
                            message: __("Failed to reach server. Check Frappe logs.")
                        });
                    }
                });
            }
        });
        d.show();
    },

    // ── Test connection on form load (status indicator) ──────────────────────
    refresh: function (frm) {
        if (frm.doc.name && !frm.is_new()) {
            frm.add_custom_button(__("Test Connection"), function () {
                frappe.call({
                    method: "hrms_custom.api.test_device_connection",
                    args: { device_name: frm.doc.name },
                    freeze: true,
                    freeze_message: __("Pinging device..."),
                    callback: function (r) {
                        if (r.message && r.message.success) {
                            frappe.msgprint({
                                title: __("Connection Successful"),
                                indicator: "green",
                                message: __(
                                    "✅ Device reachable<br>"
                                    + "Model: <b>{0}</b><br>"
                                    + "Firmware: <b>{1}</b><br>"
                                    + "Serial: <b>{2}</b>",
                                    [
                                        r.message.device_model || "-",
                                        r.message.firmware || "-",
                                        r.message.serial || "-",
                                    ]
                                )
                            });
                        } else {
                            frappe.msgprint({
                                title: __("Connection Failed"),
                                indicator: "red",
                                message: r.message
                                    ? r.message.message
                                    : __("Could not reach device")
                            });
                        }
                    }
                });
            }, __("Actions"));
        }
    }
});