# iOS simulator helper

Own source using public XCTest/UIKit APIs, with no Swift packages. Requires full Xcode on macOS and iOS Simulator 17+. Physical phones use the separate signed path below.

From the repository root:

```sh
python3 skills/app-pilot/scripts/setup_ios.py
```

This generates/builds a new project under `~/Documents/app-pilot/_runtime/`, saves its `.xctestrun` configuration and does not contact a simulator. First UI use installs/starts our QA host and test runner; obtain authorization for that helper setup. It never installs the app under test. `APP_PILOT_XCTESTRUN` can override the saved configuration with a build of this helper. Test products must remain writable and in place.

The screenshot session binds one run directory automatically and converts PNG pixels to points. Finish the session to close XCTest. For coordinate taps the current helper returns a limited set of static navigation landmarks from before and after the tap. The host verifies screenshot regions before making a route executable. Rebuild older helpers to enable this support.

## Physical iPhone

After approval, build with `python3 skills/app-pilot/scripts/setup_ios.py --iphone UDID --team TEAM_ID`. Xcode can update the personal provisioning profiles. The physical selection is stored separately per device. First use installs the signed AppPilot host and test runner. If iOS denies launch, verify the profile and entitlements. Only the device owner can approve trust in Settings → General → VPN & Device Management. Rebuild expired profiles. Launch the selected app yourself before testing.

The current physical runner keeps one signed XCTest alive per run, scoped to the initial foreground bundle. Xcode copies numbered requests and PNG replies through a unique directory in the test runner’s private cache. The runner waits up to 210 seconds for the host and removes the directory on normal exit. Requests expire and the host polls only for the matching response. A lost acknowledgement never triggers automatic action replay. Older helper configurations retain the one-shot XCTest attachment path until rebuilt.

## Archived command interface

Pass the same `--run-dir` to reuse one XCTest session across UI commands. Close it using `end-run`; idle sessions expire after five minutes. Commands without a run directory start a bounded one-shot session. Startup can take tens of seconds and may change foreground state. App-scoped commands require an explicit bundle ID and an already running app. UI operations activate that running app when necessary and disclose `activated_requested_app`. Foreground checks observe without activating. Coordinates are screen points, not screenshot pixels.

`ui.screen` uses a scoped identifier lookup when possible and otherwise walks one accessibility snapshot, clipped to the window and known scroll regions. It returns up to 256 elements. Geometry leaves occlusion uncertain. `ui.tree` includes up to 1,000 nodes and flags partial output if detail collection reaches its budget. Host deadlines cover native calls that can stall before returning. Inspection reports collection time separately from the elapsed XCTest invocation. Both outputs can contain sensitive labels and values. Refs fingerprint type/identifier/label/frame. One explicit stale-ref rejection may recover through unique identifier/type; ambiguous identity and runner crashes stop. The runner has no generic keyboard-dismiss API: use observed controls or a safe neutral point. Field fill verifies nonsecure text when submit is false. Text append uses current focus.

Screenshots use simctl PNG capture, or the XCTest renderer for JPEG/clip/scale/max_size. Evidence is written exclusively. Crash reports are limited to host diagnostics containing the selected simulator UUID; missing reports are inconclusive. No private Apple APIs or downloaded device engines are used.

For maintainers, `build_fixture.py --output NEW_PATH.app` builds the no-network UIKit fixture without installing it. Install/launch it explicitly with platform tools only on an authorized disposable simulator. The CLI uses the internal native `journey` operation for `call --then-screen` so the action and its viewport observation share one launch. A partial result or crash requires inspecting state before resuming. Keep live-device results separate from unit fixtures and compile evidence.

Inspection progress is flushed before activation, scoped lookup, snapshot acquisition and local traversal. The Python host enforces per-phase budgets around synchronous Apple calls. Local traversal is iterative and returns truncation after 15s or its node limits. A snapshot call that never returns causes a phase-specific inspection_timeout, not a verified empty hierarchy. These watchdogs apply only to read-only inspections; action failures/crashes are never replayed. Rebuild this helper after updating the source.

Rebuild the helper after updating the persistent runner. It services the XCTest run loop between requests so externally launched apps update their foreground state. App-state errors include the observed state and a pre-action outcome.
