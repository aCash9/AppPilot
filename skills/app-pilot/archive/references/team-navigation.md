# Team navigation

Use the Python AppPilot CLI from the app checkout, or set `--project` to its root. The examples use `ap` for the installed CLI and assume the selected device, installed app and active run are supplied as `--device ID --app APP_ID --run-dir RUN` on each command. Use `--step N` on device operations for developer metrics.

## First developer

Identify stable screen landmarks from app source or live inspection. Use a distinctive starting identifier and a destination identifier that becomes present after the tap. Use identifiers for static UI. Keep values derived from user accounts, list items or form inputs out of the catalog.

```sh
ap tap --learn open-inbox --start-id home-heading --target-id inbox-button --expected-id inbox-heading
ap tap --learn open-filter --start-id inbox-heading --ref CURRENT_FILTER_REF
ap confirm-navigation --receipt CAPTURE_ID --expected-id filter-heading
ap share-route --project APP_CHECKOUT --name inbox-filter --via open-inbox open-filter --alias "filter inbox"
```

The first tap verifies a known destination. The second takes a fresh, complete viewport, resolves the observed ref, taps once, then records identifiers unique to the resulting viewport. Choose a stable destination that matches the intended screen. Confirmation checks the capture, app, device, build and live visibility. An incomplete observation or a changed screen may prevent learning. Continue the QA task from its current state. Existing verified `learn-transition` records can also be composed into routes, including ones using exact static labels.

A journey can cite a team requirement with `--expectation "Filter offers New and Later" --source "docs/inbox.md"` when that source establishes the expectation. Verify the actual behavior independently during QA. Test-specific inputs remain with the current task.

## Ordinary taps

A run-scoped `ui-screen` followed by an ordinary semantic ref tap can capture navigation without extra device inspections. Use the resulting full viewport from `call ui.tap --then-screen` on iOS or the following `ui-screen` on either platform. When the CLI returns a review receipt, classify the action. For reusable navigation, verify the intended destination while it is still visible:

```sh
ap save-observed-tap --receipt RECEIPT --name open-filters --start-identifier filters-button --target-identifier filters-button --expected-text "Pick from date"
ap share-route --project APP_CHECKOUT --name payment-filters --via open-filters
```

Each landmark accepts an identifier or exact static text. Receipts keep selector fingerprints local to the run. Review chooses the static selectors that enter shared files. A coordinate alone, missing source viewport, truncated hierarchy or ambiguous target is insufficient. Never repeat a tap to obtain a receipt. Check the memory totals from `end-run` and developer metrics, including runs that produced no team route.

## Teammate's first run

```sh
ap find-route --project APP_CHECKOUT --goal "inbox filter"
ap recall-route --project APP_CHECKOUT --name inbox-filter
```

Lookup searches route names and aliases within the selected platform and app. Choose a route whose actions fit the user's request. Inspect unfamiliar catalog changes before use. Recall validates every referenced edge before dispatch, checks the installed build and foreground app, and recognizes a unique checkpoint from a complete viewport. The native controller rechecks each tap and its destination. Starting in Inbox skips the first tap. At the destination AppPilot checks visibility directly. A mismatch returns the completed prefix and the reason for stopping. An unknown action outcome requires fresh inspection. Continue with the actual feature assertions after arriving.

## Review and maintenance

The source-controlled directory is `.app-pilot/<platform>/<app-id>/`. Each route file contains its aliases, ordered edge references and optional sourced expectation. Edge files contain reusable start, target and destination selectors and the last learned build/version. Routes can share edge references. Separate platforms can use the same feature name with different selectors. There is no network service or runtime import step.

Review the generated files in the app project before sharing. Only include navigation actions suitable for the team's intended use. A new build can reuse existing edges when the live landmarks still match. To repair a route, learn the changed tap in an authorized run, generate the replacement under a new name and review the changed edge reference. Apply that reference to the affected route files in the same change. Identical exports are idempotent. Conflicting exports preserve the existing route. Never commit run folders, capture receipts, raw screen trees or personal input.
