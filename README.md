# ShiftRelay

ShiftRelay is a volunteer scheduling dashboard for community teams that run multiple programs. Coordinators manage shifts, waitlists, and attendance. Volunteers see the same schedule and manage their own sign-ups. The application stores its data in SQLite and runs without external services.

## Try the demo

With Python 3.10 or later, run this command from the project directory:

```bash
python3 app.py --demo
```

Open **http://127.0.0.1:8000**. The terminal displays separate access codes for a sample coordinator and three volunteers. The **Food parcel packing** shift starts with two confirmed volunteers and one person on the waitlist. Sign in as a confirmed volunteer and withdraw your sign-up, then refresh the board as the waitlisted volunteer to see the promotion. The demo deletes its temporary database when it exits.

To keep your workspace data, run `python3 app.py`. Save the coordinator access code shown on the first run. The default database is `data/shiftrelay.sqlite3`. Use `--db` or `--port` to choose a different database or port. This version listens on the local computer only.

## Coordinator workflow

1. Create a program and specify its location.
2. Schedule one shift or repeat it weekly for up to 12 shifts. Enter times in your device’s time zone.
3. Create an individual access code for each volunteer. Codes are shown once.
4. Track open spots, confirmed sign-ups, and waitlists. Adjust capacity or cancel a shift.
5. Record attendance after a shift starts and download the roster as a CSV.

## Volunteer workflow

Filter shifts by program or status. Join an open shift or get on the waitlist when it fills up. When a spot opens, the earliest waitlisted volunteer without a conflicting confirmed shift gets the spot. Use **My shifts** to see your sign-ups and **Download calendar** to export your confirmed shifts. Check **Activity** for changes. This version records updates in the dashboard and does not send email or SMS.

## Research

- [Reddit discussion on spending hours building a weekly volunteer schedule in Excel](https://www.reddit.com/r/volunteer/comments/1yb2qsv/volunteer_coordination_and_scheduling_advice/)
- [Reddit discussion on affordable volunteer scheduling and recordkeeping](https://www.reddit.com/r/nonprofit/comments/1bpdb3k/volunteer_management_and_scheduling_software/)
- [Philippines DSWD call for additional food-packing volunteers on X](https://x.com/dswdserves/status/1955464842959262029)
- [AmeriCorps and U.S. Census Bureau report on formal volunteering](https://americorps.gov/sites/default/files/document/CEV2023_HeadlineReport_11052024_final_508.pdf)
- [JustSignup, an existing service with waitlist functionality](https://justsignup.io/)

The current workflow covers weekly scheduling, cancellations, and overlapping shifts. It leaves schedules with complex task dependencies to the coordinator. Volunteers can see their own attendance and sign-ups.

## Tests

```bash
python3 -m unittest -v
node --check web/ui.js
```

The Python tests use SQLite and call the WSGI application directly. They cover concurrent sign-ups for the last spot, waitlist ordering, conflicts, recurring shifts, role permissions, attendance, and exports.
