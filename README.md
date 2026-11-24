# AppPilot

Let your coding agent use your app to validate features and explore failures. AppPilot bundles an Agent Skill, Python tools and small native helpers for a developer's local Android emulator or iOS simulator. The agent navigates real screens, follows a supplied flow, investigates relevant edge cases and reports observed results with screenshots and scoped diagnostics.

**Private distribution only.** No open-source license has been selected. Keep source and QA evidence private; do not publish publicly until the owner chooses distribution terms. Origin is configured as `git@github.com:aCash9/AppPilot.git`. Read-only access succeeded, but the remote has no refs yet; its GitHub visibility has not been verified.

## Install

Node/npm is needed for the `skills` installer, not for AppPilot's runtime. These commands become usable **after the reviewed skill has been committed and pushed** to the configured repository. Authenticate Git/SSH for read access first; never put credentials in the command.

```sh
# Choose agents interactively
npx skills add aCash9/AppPilot --skill app-pilot

# Or choose specific agents
npx skills add aCash9/AppPilot --skill app-pilot --agent codex claude-code devin

# Every agent supported by the installer, in the current project
npx skills add aCash9/AppPilot --skill app-pilot --agent '*'
```

Add `--global` for user-wide installation or `--copy` instead of the installer's default symlinks. To test the local source before upload, run `npx skills add /absolute/path/to/app-pilot --skill app-pilot` from a separate project. No npm package or marketplace publication is required: the installer fetches the skill folder and its bundled code from Git. See the installer's [commands](https://github.com/vercel-labs/skills/blob/main/docs/commands.md) and [supported agents](https://github.com/vercel-labs/skills/blob/main/docs/agents.md).

The skill uses the portable [Agent Skills format](https://agentskills.io/specification), without agent-specific tool permissions or an MCP/ADK service. Compatible agents need shell execution **on the emulator host**, permission for local SDK tools, and an image viewer. A remote agent cannot access a developer's emulator merely by installing this skill. Agents without skill discovery can read the installed `SKILL.md` directly. Installation compatibility does not establish end-to-end QA behavior in every agent.

## First use

Start an emulator/simulator and install your app build yourself. Ask the agent to use AppPilot with the app ID, feature, basic flow and expected outcome. It asks for a target when multiple are running and asks only for missing requirements. Cleanup defaults to unauthorized.

> Use AppPilot to test Add Payment in `com.example.app` on my booted simulator. Record ₹123.45 with description `QA-run-001-Coffee`; verify it appears once in history. Check empty/zero amount, cancel, and persistence after relaunch. Invalid input should show validation and create nothing. Do not delete the synthetic record. Include screenshots, build, results, blockers and untested areas.

Replace example expectations with your feature's requirements. Visibility on the current screen, local relaunch persistence, cloud persistence and cross-device sync are separate checks.

Run tools from the resolved installed skill directory, or from this repository as below:

```sh
python3 skills/app-pilot/scripts/app_pilot.py doctor
python3 skills/app-pilot/scripts/app_pilot.py devices
python3 skills/app-pilot/scripts/app_pilot.py app-info --device ID --app APP_ID
```

Use the exact device ID from discovery. AppPilot never guesses a target or installs, resets or uninstalls the app under test. Use one agent/session per target to avoid interleaved actions.

## Runtime prerequisites

| Target | Host requirements | Helper setup |
| --- | --- | --- |
| Android emulator, API26+ | macOS or Linux, Python3.9+, Android SDK platform-tools; JDK and installed build-tools/platform for helper builds | Basic tree/tap/PNG/ASCII work through adb. Unicode fill, clipboard and advanced gestures need our helper. |
| iOS Simulator17+ | macOS, Python3.9+, full Xcode and a compatible installed Simulator runtime | UI inspection/input uses our XCTest helper. A cold test session can take tens of seconds. Device commands can share a session through the run directory. |

No third-party Python packages or runtime downloads. Missing SDKs, permissions and dependencies are reported; they are never installed automatically. Build helpers with installed tools:

```sh
python3 skills/app-pilot/scripts/app_pilot.py build-android-helper
python3 skills/app-pilot/scripts/app_pilot.py build-ios-helper
```

Builds contact no device. Android helper installation is a separate authorized `call helper.install --device ID --args-file helper.json` action with `{"path":"ABSOLUTE_BUILT_APK_PATH"}`. Its package identity is checked before installation. First iOS UI use installs/starts our XCTest runner and requires authorization for helper setup. These helpers are separate from your app. Sources are bundled; no external mobile-control engine is installed.

AppPilot stores runs in `~/Documents/app-pilot/<app-name>/runs/<run-id>/` and shared helper builds and device state in `~/Documents/app-pilot/_runtime/`. Use `start-run --app-name "Spendly"` once per QA run and use the returned absolute paths. Reports and evidence persist until you remove them. Explicit runtime overrides remain available for isolated builds and tests (`APP_PILOT_HOME`, `APP_PILOT_STATE_DIR`, `APP_PILOT_XCTESTRUN`).

## Tools and evidence

```sh
python3 skills/app-pilot/scripts/app_pilot.py ui-screen --device ID --app APP_ID --output "$RUN"/screen.json
python3 skills/app-pilot/scripts/app_pilot.py ui-query --device ID --app APP_ID --identifier ELEMENT_ID --timeout 60
python3 skills/app-pilot/scripts/app_pilot.py screenshot --device ID --path "$RUN"/evidence/screen.png
python3 skills/app-pilot/scripts/app_pilot.py report --steps "$RUN"/steps.json --output "$RUN"/report.md --feature "Feature name"
```

Start with `ui-query` for a known identifier or label, or `ui-screen` to inspect the current viewport. Scroll and inspect again as needed. Use `ui-tree` for hierarchy diagnostics and screenshots for visual checks or gaps in accessibility data. Rebuild the iOS helper to use the new viewport command.

On iOS, `ui-screen` and `ui-query` save a simulator screenshot under the active run's `evidence/` directory if their bounded semantic read times out. The result keeps app identity, element visibility and absence unknown; inspect the screenshot as separate visual evidence. `--semantic-budget` sets the warm-session read limit; cold sessions may use up to two thirds of `--timeout` for XCTest startup and inspection. `--timeout` bounds the complete read plus screenshot capture.

Waits and assertions forward selectors to viewport inspection too. `wait-for-element` establishes accessible presence inside the viewport, not unobscured pixel visibility. `assert-not-visible` can confirm only that no matching accessible element was found in a completed viewport inspection with a nonempty source hierarchy; it never proves global app absence. Missing data, truncation and uncertain visibility remain unverified.

On iOS, viewport and diagnostic trees use one immutable snapshot. Diagnostic trees retain off-screen nodes but stop at1,000 results; viewport results stop at256. Traversal has a15s local budget and reports truncation. The host watchdog also bounds synchronous XCTest startup (60s), activation/lookup (20s), snapshot acquisition (30s) and traversal (20s), within the180s command maximum and any shorter wait deadline. A stalled Apple API returns `inspection_timeout` with phase diagnostics, never an empty-tree success or automatic action retry. These limits bound the command; they cannot guarantee Apple's snapshot API completes on every app. Rebuild the iOS helper after updating.

Set RUN to the directory returned by start-run. Replace IDs/paths with actual values. Progress is stderr and final JSON is stdout. Poll a long-running shell session until completion: initial silence is not an empty tree. Successful query `--output` files and screenshots refuse overwrite. Save evidence outside the installed skill, inspect screenshots and redact private data before sharing. Evidence, logs, UI text and cached refs may contain personal information; the toolkit sends no telemetry and adds no network upload, although tested app actions can contact the app's services.

[Tool arguments and troubleshooting](skills/app-pilot/references/tools.md) · [Report schema](skills/app-pilot/references/report-format.md) · [Edge cases](skills/app-pilot/references/edge-cases.md)

Limits: local emulators only; no cloud fleet, physical-device provisioning, streaming or dedicated WebView DOM engine. Accessibility coverage depends on the app. iOS keyboard hide/status are unsupported; use observed controls or safe coordinate fallback. A stale ref can recover once through unique semantic identity; runner crashes never replay actions. iOS install timestamps are unavailable. Reports render recorded context and verdicts; they do not infer feature success. XCTest startup instability remains an observable blocker on some runs.

## Maintain and release

```sh
python3 -m unittest discover -s tests -v
python3 scripts/check_release.py
```

CI runs these dependency-free checks on macOS/Linux with Python3.9/3.13; its first hosted run is pending until upload. `check_release.py` validates this repository's plain-scalar frontmatter, links, source hygiene and a clean copied skill's CLI. It is not a general YAML validator. [verification.json](verification.json) separates unit/packaging checks, prior live fixture results and remaining gaps. No test suite proves an arbitrary new app journey works.

Before distribution: review the source changes, verify the configured GitHub repository is **private**, commit/push the reviewed files, run hosted CI and test installation from the authenticated Git URL. Prefer a reviewed tag/commit for departmental rollout. Do not upload generated keys, helpers, evidence or caches. Git creation/publication remains an owner action requiring authorization.

Layout: `skills/app-pilot/` is the self-contained installable skill; `scripts/` is its entrypoint, `toolkit/app_pilot/` is the Python package, `native/` contains our helper/fixture sources, and `references/` contains agent guidance. Repository-level `tests/`, `scripts/check_release.py` and `.github/` support maintenance and are not required in installed copies.

On iOS, use `call ui.tap --then-screen` (also drag, swipe, fill or text) when the next decision needs the resulting viewport. Supply the usual device and app arguments. The saved helper selection persists across shell invocations. The action and observation share one XCTest launch. Save both with `--output`.

If sandboxed iOS discovery returns a CoreSimulator connection error, request host simulator access for the same read-only discovery command before concluding the simulator is unavailable.

An iOS directional swipe with an implicit origin fits the requested stroke inside the app frame when possible. iOS semantic waits poll selector-scoped viewport observations inside one XCTest launch. Timeout output includes the last available poll summary and phase. Rebuild the iOS helper after updating. Successful iOS fills report milliseconds for field resolution, focus, clearing, typing and verification.

Every QA run delivers a linked `report.md` in its Documents run folder. Captured PNG and JPEG evidence appears inline in the report alongside links to the recorded observations.

### Reuse an iOS session and learn navigation

Pass the directory from `start-run` as `--run-dir "$RUN"` on device commands, or set `APP_PILOT_RUN_DIR` for the current shell. The first native command starts the runner and subsequent calls share it. Close it with `end-run --device ID --run-dir "$RUN"` when the QA run ends. Rebuild the platform helpers before using these features.

Use `learn-transition` for a single navigation tap whose starting state and destination you can verify. Each landmark accepts an exact stable identifier or a static text label.

```sh
python3 skills/app-pilot/scripts/app_pilot.py learn-transition --device ID --app APP_ID --run-dir "$RUN" --name open-search --start-identifier home --target-identifier search-button --expected-identifier search-field
python3 skills/app-pilot/scripts/app_pilot.py list-transitions --device ID --app APP_ID
python3 skills/app-pilot/scripts/app_pilot.py recall-transition --device ID --app APP_ID --run-dir "$RUN" --name open-search
```

AppPilot saves a transition locally after it observes the expected destination. A recall checks the starting landmark and target live, then verifies the destination again. Store stable selectors and static labels only. Treat an unverified result after a tap as a checkpoint for fresh inspection before taking another action.

Transition `elapsed_ms` includes installed-build metadata lookup, navigation verification, and any memory write. Measure CLI invocation through JSON output to include process startup.
