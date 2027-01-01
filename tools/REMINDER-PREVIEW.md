# Deadline reminder preview (fictional review only)

Run either existing offline entry:

    python -I -S -B -X utf8 tools/replay_cli.py reminder-preview
    python -B -X utf8 app.py --offline-replay reminder-preview

Unlike the notice parser or transaction demo, this adapter projects the confirmed
synthetic ledger into a hypothetical reminder/calendar delta. It reads the
existing verified transaction/audit chain rather than re-parsing text or mapping
fuzzy titles. There are no external input options. The CLI uses an in-memory
fictional SQLite ledger and stdout only.

The six demo phases separately show: two independent original additions,
one linked reschedule, zero changes for native redelivery, one explicit
cancellation and one expired deadline, a disputed cursor, and an ambiguous
repeated original. Unknown offset, date-only, class-time-not-deadline and other
unverified notices remain in the review queue, never become new reminders.

- Stable UID binds course/source/room/root notice; SEQUENCE is the verified task
  revision minus one. The same task changes or cancels under the same UID.
- The deadline is normalized to Beijing time and UTC; a fictional explicit
  lead of 60 minutes computes a proposed reminder time. An elapsed lead never
  falls back to sending now. Past deadlines do not create reminders.
- The cursor binds the hypothetical previously reviewed ledger prefix, policy,
  lead and explicit observation timestamp. A competing prefix or changed policy
  blocks; a relevant held identity stops the whole proposed export and cursor
  advance. It is not an external calendar receipt, and must never be treated
  as proof that a previous proposal was delivered.
- The optional data field `icalendar_preview` contains a folded CRLF VTODO
  delta with UTC DUE and stamped UID/SEQUENCE, including a cancellation only
  for a previously reviewed open event. It contains no VALARM or METHOD.
  Calendar import behavior is not verified; a previously elapsed or ambiguous
  cancellation needs calendar reconciliation, not a guessed tombstone.

There is no scheduler, real platform ingestion, import/export file writing,
notification, account access or calendar synchronization. Live deployment needs
confirmed source/cursor provenance, destination-specific idempotency and delivery
receipts, conflict reconciliation, and owner approval. The real course or
calendar database has not been accessed.

    python -B -X utf8 -m unittest -v tests.test_reminder_preview
