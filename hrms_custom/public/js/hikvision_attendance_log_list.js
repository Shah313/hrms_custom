frappe.listview_settings['Hikvision Attendance Log'] = {
    add_fields: [
        "is_processed", "employee_no", "employee_name",
        "attendance_time", "verify_type", "error_message",
        "device", "erpnext_employee", "processed_time"
    ],

    get_indicator: function(doc) {
        if (doc.is_processed) {
            return [__("Processed"), "green", "is_processed,=,1"];
        } else if (doc.error_message) {
            return [__("Failed"), "red", "error_message,!=,"];
        } else {
            return [__("Pending"), "orange", "is_processed,=,0"];
        }
    },

    button: {
        show: function(doc) { return !doc.is_processed; },
        get_label: function() { return __('Process Now'); },
        get_description: function(doc) {
            return __('Create Employee Checkin from this log');
        },
        action: function(doc) {
            frappe.call({
                method: "hrms_custom.hrms_custom.doctype.hikvision_attendance_log.hikvision_attendance_log.process_log",
                args: { log_name: doc.name },
                freeze: true,
                freeze_message: __("Processing..."),
                callback: function(r) {
                    frappe.show_alert({ message: __('Processed successfully'), indicator: 'green' });
                    cur_list.refresh();
                }
            });
        }
    },

    onload: function(listview) {

       

        // ── Show Today ─────────────────────────────────────────────────────────
        listview.page.add_inner_button(__("Show Today"), function() {
            let today = frappe.datetime.get_today();
            listview.filter_area.clear();
            listview.filter_area.add([
                [listview.doctype, "attendance_time", ">=", today + " 00:00:00"],
                [listview.doctype, "attendance_time", "<=", today + " 23:59:59"]
            ]);
            listview.refresh();
        });

        // ── Show by Date (date picker — full day range auto applied) ───────────
        listview.page.add_inner_button(__("Filter by Date"), function() {
            let d = new frappe.ui.Dialog({
                title: __("Filter Attendance Logs by Date"),
                fields: [
                    {
                        fieldname: "date",
                        label: __("Select Date"),
                        fieldtype: "Date",
                        default: frappe.datetime.get_today(),
                        reqd: 1
                    }
                ],
                primary_action_label: __("Show"),
                primary_action: function(values) {
                    let selected_date = values.date;
                    // Apply full day range — 00:00:00 to 23:59:59
                    listview.filter_area.clear();
                    listview.filter_area.add([
                        [listview.doctype, "attendance_time", ">=", selected_date + " 00:00:00"],
                        [listview.doctype, "attendance_time", "<=", selected_date + " 23:59:59"]
                    ]);
                    listview.refresh();
                    d.hide();
                }
            });
            d.show();
        });

        

        // ── Retry Failed ───────────────────────────────────────────────────────
        listview.page.add_inner_button(__("Retry Failed"), function() {
            frappe.confirm(__("Re-process all failed logs?"), function() {
                frappe.call({
                    method: "hrms_custom.hrms_custom.doctype.hikvision_attendance_log.hikvision_attendance_log.retry_failed_logs",
                    freeze: true,
                    freeze_message: __("Retrying..."),
                    callback: function(r) {
                        let count = r.message && r.message.retried_logs || 0;
                        frappe.show_alert({
                            message: __("Retried {0} failed logs", [count]),
                            indicator: 'blue'
                        });
                        listview.refresh();
                    }
                });
            });
        });

        // ── Cleanup Old Logs ───────────────────────────────────────────────────
        listview.page.add_inner_button(__("Cleanup Old Logs"), function() {
            frappe.prompt([
                {
                    fieldname: "days",
                    label: __("Delete processed logs older than (days)"),
                    fieldtype: "Int",
                    default: 30,
                    reqd: 1
                }
            ], function(values) {
                frappe.confirm(
                    __("Delete all processed logs older than {0} days? Cannot be undone.", [values.days]),
                    function() {
                        frappe.call({
                            method: "hrms_custom.hrms_custom.doctype.hikvision_attendance_log.hikvision_attendance_log.cleanup_old_logs",
                            args: { days: values.days },
                            freeze: true,
                            callback: function(r) {
                                frappe.show_alert({ message: r.message, indicator: 'green' });
                                listview.refresh();
                            }
                        });
                    }
                );
            }, __("Cleanup Old Logs"), __("Delete"));
        });

        // Default sort: latest first
        listview.sort_by    = "attendance_time";
        listview.sort_order = "desc";
    },

    formatters: {
        verify_type: function(value) {
            let icons = { "FINGERPRINT": "🖐", "FACE": "😊", "CARD": "💳" };
            return (icons[value] || "") + " " + (value || "");
        }
    }
};