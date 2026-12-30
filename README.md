# Suite Usage

A temporary log of how people use Suite Calendar and Mail, kept outside the Suite repo so it
can be removed by uninstalling it.

An `after_request` hook reads each Calendar and Mail API call and writes one **Usage Event**
row: user, app, event, platform (desktop or phone), whether it worked, and a few counts and
flags. It never stores titles, subjects, bodies, notes, addresses, or the names of a
person's own folders and rules.

## Calendar events

| Event | Properties |
| --- | --- |
| `calendar_opened` (full page load) | `view` |
| `calendar_view_shown` (move inside the app) | `view` (month, week, day, agenda, search, profile) |
| `calendar_entered` (the view Calendar opens to) | `view` |
| `calendar_window_loaded` | `months_from_now` |
| `event_created` | `source` (the app its form was open in: calendar, mail, other, unknown), `guests`, `external_guests`, `recurring`, `alerts`, `video`, `has_location`, `all_day`, `draft`, `sends_invites`, `duration` (15m, 30m, 45m, 1h, 90m, 2h, shorter, longer, all_day), `titled`, `has_description`, `privacy`, `free` |
| `quick_create_used` (a choice in the quick-create popover) | `choice` (create, more), `kind` (event, time_off) |
| `event_edited` | `scope` (all, this, following), and the same shape, or `changed`: the names of the fields an edit changed |
| `event_deleted` | `scope`, `count` |
| `event_searched` | `has_text`, `has_filters` |
| `availability_checked` | `people` |
| `invite_answered` | `answer`, `source` (calendar, mail), `one_occurrence` |
| `invite_opened_in_mail`, `invite_added_from_mail` | |
| `calendar_created`, `calendar_edited` (`changed`), `calendar_deleted` | |
| `booking_page_created`, `booking_page_edited` (`changed`), `booking_page_deleted` | |
| `booking_page_viewed`, `booking_code_sent`, `booking_made` | `page` |
| `booking_moved`, `booking_cancelled` (`by`) | |
| `hr_calendar_loaded`, `leave_form_opened` (once per person in 30 minutes) | |
| `leave_applied` | `days` (bucket), `half_day`, `approver_picked` |
| `leave_acted` | `action` (approve, cancel, delete) |
| `frappe_connect_started`, `frappe_disconnected` | |

## Mail events

Mail reloads lists and searches after almost every action, so `mail_list_viewed` counts once
per person per list in 30 minutes, and `mail_searched` once per person per search box in 5
minutes. Only a hash of the key reaches Redis, and it expires with the window.

Mail prefetches conversations with the same call that opens one, so opening is not logged.
Opening an unread conversation marks it read, and that is logged as `conversation_read`:
it counts new mail read, not every look at a conversation. All Inboxes marks it read with
the same call as "mark as read", so a read of exactly the conversation open on the page that
sent it (the request's `Referer`) is logged as `conversation_read` with `all_inboxes`.

| Event | Properties |
| --- | --- |
| `mail_opened` (full page load) | `area` (mailbox, thread, all_inboxes, compose, settings, ...) |
| `mail_page_shown` (move inside the app) | `area` |
| `mail_list_viewed` | `folder` (a standard role, or `folder` for the person's own), `filter`, `tab`, `all_inboxes`, `more` |
| `conversation_read` | `messages`, or `all_inboxes` |
| `mail_searched` | `where` (palette, mailbox), `all_accounts`, `filters` (names only) |
| `mail_sent` | `kind` (new, reply, forward; a sent draft is looked up after the response, and stays `draft` if its queue row is not found), `recipients`, `external`, `cc`, `bcc`, `attachments`, `scheduled`, `undo_send`, `reminder` |
| `mail_acted` | `action` (archive, trash, snooze, star, pin, read, unread, move, ...), `count`, `via` |
| `action_undone`, `list_cleared` (`action`), `unsubscribed`, `reaction_sent` | |
| `reaction_received` | `external` (sent from outside the person's domain) |
| `reply_reminder_set`, `reply_reminder_cancelled`, `scheduled_mail_changed` (`action`) | |
| `senders_screened` | `verdict`, `count` |
| `folder_created`, `folder_edited`, `folder_deleted`, `rule_created`, `rule_edited`, `rule_deleted`, `signature_set` | |
| `import_export_started` | `kind`, `direction`, `format` |
| `attachments_zipped`, `drive_files_attached` (`count`), `attachment_previewed` | |

A reaction makes no request when it arrives, so `reaction_received` is logged when a
conversation holding it is first read, prefetched or opened. It counts once per person, message,
sender and emoji for as long as rows are kept (Redis holds only a hash of those), and may be older
than the row. A reaction sent from another of the person's own addresses counts as received.

Saving a draft is not logged; sending one is.

## Failed calls

Every row keeps `ok` and `status_code`, so a logged action that failed shows as itself with
`ok = 0`. A Mail or Calendar call that fails and is logged as nothing else writes a
`request_failed` row instead, in the app it belongs to, with `method`: the API method's dotted
name, such as `mail.api.mail.get_thread`, never its arguments. A lapsed session (401) is left
out, and the same failure counts once per person in 5 minutes.

## Moves inside the app

Suite changes Calendar views and Mail pages in the browser, without a request. The hook
adds a small script (`suite_usage/pages/seen.js`) to Suite's page for a signed-in person.
It checks the address once a second and reports each new Calendar or Mail address to
`suite_usage.pages.seen`. The row keeps only the view or area, never the address, and a
person counts once per view or area in each 30-minute window. Uninstalling the app removes
the script.

The first view someone lands on after coming into Calendar is logged as `calendar_entered`
instead. Calendar opens to the view the person last used, so this shows the view each
person has settled on.

The same script reports what people do in Calendar's quick-create popover to
`suite_usage.pages.quick_create`: Create (or Enter in the title) is `create`, More options
is `more`. More options makes no request of its own, and Create sends the same request as
the full form, so the server can not tell them apart. The script finds the popover by its
More options icon (`lucide-sliders-horizontal`) and tells time off from an event by the
guests icon (`lucide-users`), which time off hides. If Suite changes that markup, these rows
stop and nothing else breaks. A double click counts once.

Still not seen: the Today button or date picker, abandoned forms and drafts, reading time,
and notification taps.

## Install and remove

```sh
bench get-app <this repo>
bench --site <site> install-app suite_usage
```

Remove with `bench --site <site> uninstall-app suite_usage` and `bench remove-app suite_usage`.

## Settings

In the site config: `suite_usage_disabled: 1` stops logging, and `suite_usage_keep_days`
(default 180) sets how long rows stay before the daily cleanup deletes them.

## Reading the data

Use the Usage Event report view (group by event, user or day) or point Insights at the
`tabUsage Event` table. Weekly active users, for example:

```sql
select yearweek(creation) as week, count(distinct user) as people
from `tabUsage Event`
where user != 'Guest' and ok = 1
group by week order by week
```
