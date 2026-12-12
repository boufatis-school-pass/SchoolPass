# SchoolPass 4.14.0 — Preview

## New
- Guardian contact management linked to each student.
- Guardian communication history for phone calls, in-person meetings, messages and other contact.
- Immutable, dated communication entries with the recording staff member.
- Student register export to formatted Excel XLSX, while retaining UTF-8 CSV export.

## Data safety
- Database schema v10 adds guardian contact and communication-history tables/indexes idempotently.
- Existing student records, operational records and audit history are preserved.
- Guardian communication history is append-only.
- No production release is created by this preview build.

## Retained
The existing student profiles, attendance alerts, search, reports, daily dashboard, print templates, audit trail, import validation and interface customization are retained from the stable baseline.

[build-4.14.0-preview]
