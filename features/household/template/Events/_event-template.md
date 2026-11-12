---
type: event
uid: replace-me@household      # `python -m household event add` generates this
title: Event title
start: '2026-01-01 18:00'      # 'YYYY-MM-DD' for all day, 'YYYY-MM-DD HH:MM' local time
end: '2026-01-01 19:00'      # all-day end is EXCLUSIVE (iCalendar style): a one-day event on Nov 20 has end: 2026-11-21, or no end
all_day: false
location: ''
description: ''
rrule: ''                      # RFC 5545 rule text without "RRULE:", e.g. FREQ=WEEKLY;BYDAY=MO
status: confirmed              # confirmed | cancelled
---

Changing the time of a repeating event from the note side doesn't move one-off changes made on phones; make such changes on a phone or in the calendar app.

Notes go here. The body is never synced to the calendar.
