app_name = "suite_usage"
app_title = "Suite Usage"
app_publisher = "Frappe"
app_description = "Temporary log of how people use Suite Calendar and Mail, read from their API calls."
app_email = "developers@frappe.io"
app_license = "agpl-3.0"
required_apps = ["suite"]

after_request = ["suite_usage.capture.after_request"]

scheduler_events = {
    "daily": ["suite_usage.capture.prune"],
}
