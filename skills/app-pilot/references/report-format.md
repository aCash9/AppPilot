# Evidence-backed QA report

Record the run date/time and timezone, platform/OS, app version/build/revision when available, environment, device type, interaction tool and authorized scope. Omit credentials and unique device IDs.

## Coverage

| Journey or variation | Result | Evidence | Limits |
| --- | --- | --- | --- |

Use JSON status values `passed`, `failed`, `blocked`, or `not-run`. Passed means the stated expectation was actually checked, not merely that no error was noticed. Include test data and starting state needed to interpret the result. Link to local evidence using relative paths in the saved report, with timestamps where helpful.

## Each finding

- ID and concise title.
- Impact and severity rationale; include confidence separately.
- Preconditions and minimal numbered reproduction steps.
- Expected behavior and its requirement/source, or clearly marked inference.
- Actual observed behavior, frequency as attempts/outcomes, and evidence.
- Relevant logs or source explanation, with hypotheses distinguished from proven causes.
- Recovery/workaround if observed; do not invent one.

## Completion and gaps

Summarize tested scope, blockers, untested risks and any test data left behind. State whether evidence is redacted. A blocked platform or journey must remain visible even when other checks pass.

## Saved run and generator

Use the absolute paths returned by `start-run --app-name NAME` for `steps.json`, `report.md` and `evidence/`. Screenshot files must be visually inspected. Evidence paths in steps JSON are relative to that JSON file and must already exist. The generator refuses report overwrite and missing evidence.

```json
{"steps":[{"name":"Create note","expected":"One note appears","actual":"One note with the entered title is visible","status":"passed","evidence":["evidence/created.png"]}]}
```

Run `report --steps PATH/steps.json --output PATH/report.md --feature "Notes"`. This offline helper renders the coverage table and supplied context. It does not collect device metadata or infer findings; record observations while testing. Missing context is explicitly marked unrecorded. Unreviewed steps default to `executed`, never passed. A command error is a blocker until app failure is established. Keep private evidence out of Git.

Report local persistence, cloud persistence and cross-device sync separately. Include synthetic-data identifiers and whether cleanup was authorized/completed, blocked or left for the developer.

The steps document can include these optional top-level fields:

```json
{
  "environment": {"app":"com.example.app", "version":"1.0", "build":"17", "simulator":"iPhone / iOS version"},
  "cleanup_authorized": false,
  "findings": ["BUG-1: impact, reproduction, expected/actual, frequency and evidence reference"],
  "limitations": ["Cloud sync not tested"],
  "test_data_left_behind": ["QA-<run>-Coffee: visible in history; deletion not authorized"],
  "steps": []
}
```

The generator renders supplied context without completion placeholders. Empty findings mean none recorded, not proof of no bugs. `cleanup_authorized` defaults false, must be a JSON boolean and never executes deletion. Document visibility now, local relaunch persistence, cloud persistence and cross-device sync as separate coverage rows.

## Developer metrics

Use the same run directory on every device command and pass `--step N` for work associated with observation N in the coverage table (first observation is 1). Leave setup or teardown unassigned. After the last command, run `developer-metrics --run-dir RUN`. To render a later snapshot, use `--output NEW_PATH`. Timings are local to the run. They record operation names, step numbers, completion states and durations, without selectors, entered text, device IDs or screenshots. Missing historical timings remain unmeasured. A force-killed process may leave no completed measurement.
