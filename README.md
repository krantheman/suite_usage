# Suite Usage

A temporary log of how people use Suite Calendar, kept outside the Suite repo so it can be
removed by uninstalling it.

An `after_request` hook reads each Calendar API call and writes one **Usage Event** row:
user, event, platform (desktop or phone), whether it worked, and a few counts and flags.
It never stores titles, descriptions, locations, notes or guest addresses.

## Events

| Event | Properties |
| --- | --- |
| `calendar_opened` (full page load) | `view` |
| `calendar_window_loaded` | `months_from_now` |
| `event_created` | `guests`, `external_guests`, `recurring`, `alerts`, `video`, `has_location`, `all_day`, `draft`, `sends_invites` |
| `event_edited` | `scope` (all, this, following), and the same shape, or `changed` field names for one occurrence |
| `event_deleted` | `scope`, `count` |
| `event_searched` | `has_text`, `has_filters` |
| `availability_checked` | `people` |
| `invite_answered` | `answer`, `source` (calendar, mail), `one_occurrence` |
| `invite_opened_in_mail`, `invite_added_from_mail` | |
| `calendar_created`, `calendar_edited` (`changed`), `calendar_deleted` | |
| `booking_page_created`, `booking_page_edited` (`changed`), `booking_page_deleted` | |
| `booking_page_viewed`, `booking_code_sent`, `booking_made` | `page` |
| `booking_moved`, `booking_cancelled` (`by`) | |
| `hr_calendar_loaded`, `leave_applied`, `leave_acted` (`action`) | |

Server-side logging cannot see what never reaches the server: switching views inside the
app, the Today button or date picker, abandoned forms and notification taps.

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
