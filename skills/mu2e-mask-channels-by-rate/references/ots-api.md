# OTS configuration API notes

Verified 2026-09-29 in `/home/mu2eshift/ots_ops`; recheck topology when changed.
Tracker ConfigurationGUI was `http://mu2e-cfo-01.fnal.gov:3065`, LID 281.
SSH as `mu2eshift` via `mu2e-dl-01` to `mu2e-cfo-01` worked. Do not assume
`ots_trk` is the current area merely because an older task used it.

Requests: POST to `/urn:xdaq-application:lid=281/Request?RequestType=...`.
Read responses are XML with a DATA element. Empty `CookieCode=` worked under
this installation's existing access policy, but writes required the operational
lock to be released. Do not change access policy to reproduce this behavior.
Stop on `Error` elements or non-XML authorization/lock responses.

## Download and map

- `getActiveTableGroups`: obtain Configuration-ActiveGroupName/Key.
- `getSpecificTableGroup?groupName=...&groupKey=...`: read TableGroupMembers
  MemberName/MemberVersion pairs.
- `getSpecificTable?tableName=...&version=...&dataOffset=0&chunkSize=0&rawData=0&allowIllegalColumns=1`:
  read CurrentVersionColumnHeaders/ColumnHeader and CurrentVersionRows/ColCSV.
  Each ColCSV value contains comma-separated **URL-encoded** cells; split first,
  then percent-decode individual cells. XML-decode once. Transpose columns to
  rows, verify equal column lengths. Retain the exact header order.
- Channel-table headers observed: GroupID, ChannelUID, Channel, Enabled,
  ThresholdCal, GainCal, ThresholdHV, GainHV, CommentDescription, Author,
  RecordInsertionTime. Validate instead of assuming indices on a changed schema.
- In ROCInterfaceTable find UID `TrkNN_DTCd_ROCr`. Follow ROCTypeLinkTable and
  ROCTypeLinkUID to the parameter record's SubsystemTrackerParametersUID.
  Follow its LinkToTrackerROCChannelsTable and
  LinkToTrackerROCChannelsTableGroupID to channel rows. Missing, duplicate, or
  unexpectedly shared target groups must be resolved, not guessed.

## CSV and upload

OTS's uploadable CSV is **values only, no header**, one record per newline;
quote all fields, escaping quotes by doubling. Preserve all fields for the
local original/edited files. The browser builds this CSV client-side from the
downloaded table; there was no separate CSV-export HTTP endpoint needed.

The CSV upload workflow parses the CSV, then serializes it for
`saveSpecificTable`. This API does not accept a raw multipart CSV file:

1. Parse the edited CSV back into rows and validate against the download.
2. For upload, omit only server-managed `Author` and `RecordInsertionTime`.
   Keep CommentDescription. Percent-encode each remaining cell individually,
   join cells with raw commas, and append `,;` after every record.
3. POST raw body `CookieCode=&data=` followed by that serialized data. Do not
   form-encode the entire body again: the server extracts the raw POST string.
4. Query arguments:
   `RequestType=saveSpecificTable`, `tableName`, `version=<baseline>`,
   `dataOffset=0`, `chunkSize=0`, `temporary=0`, `sourceTableAsIs=0`,
   `lookForEquivalent=1`, `tableComment=<target/threshold/rate timestamp>`.
   Percent-encode query values with `%20` for spaces, avoiding accidental `+`
   in saved comments on deployments that do not decode plus as space.
5. Check returned savedName and savedVersion, then download that exact version.
   Server-managed audit columns may differ; no other unintended change is allowed.

A different signed-in editor session may retain its old version list after an
API save. If the API can retrieve the exact new version but the UI omits it,
ask the user to use the table page's **Clear Cache**, then **Refresh**. This is
distinct from adopting the version in a group. Do not use Clear Temporary
Versions, which can discard unsaved edits, or create another version just to
work around the display cache.

Historical successful record: active MC2CFOConfig(143) used channel table v10;
latest v11 was InternalPulser, not the baseline. CSV-based save created v12,
verified 15 Enabled changes among 20,736 records. Active group stayed on v10.
These numbers and MN/channel selections are provenance, not future defaults.

Deployed implementation sources:
- `otsdaq-utilities/WebGUI/html/ConfigurationGUI.html`: downloadTableAsCSV,
  uploadTableFromCSV.
- `otsdaq-utilities/otsdaq-utilities/ConfigurationGUI/ConfigurationGUISupervisor.cc`:
  getSpecificTable and saveSpecificTable handlers.
- Prior project example (not required by this skill):
  `operations/read-rates-20260910/config_gui.py`, ConfigurationGUI class.
