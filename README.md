# AppPilot

AppPilot gives your coding agent tools to test a developer-installed app on a local Android emulator or iOS simulator. The agent follows your feature flow, verifies the outcome on the device, and delivers a report with screenshots.

[Quick start](#quick-start) · [Architecture](#architecture) · [Navigation memory](#navigation-memory) · [CI and release](#ci-and-release)

## Architecture

```mermaid
flowchart LR
    Dev["Developer<br/>Feature, target, expected outcome"] --> Agent["Coding agent<br/>Plans steps and evaluates results"]
    Skill["AppPilot skill<br/>QA and reporting instructions"] --> Agent
    Agent -->|"Inspect, act, wait, capture"| CLI["Local Python CLI"]
    CLI --> Android["Android emulator<br/>ADB and native helper"]
    CLI --> iOS["iOS simulator<br/>XCTest and simctl"]
    CLI -->|"Observations"| Agent
    CLI <-->|"Learn and recall navigation"| Memory["Local verified taps and team route catalog"]
    Agent --> Evidence["Run evidence<br/>Observations and screenshots"]
    Evidence --> Report["QA report"]
```

The agent selects the requested target, verifies the installed build, opens a run, and follows the authorized journey. For each check it records the expected and observed result. The report renders those observations. Visibility on the current screen, persistence after relaunch, and cloud sync are separate checks.

## Quick start

**Private distribution only.** The owner must verify repository visibility and approve publication. For local development, run the installer from a separate project. After the reviewed skill is available in the private Git repository, install it using authenticated Git access.

```sh
npx skills add /absolute/path/to/app-pilot --skill app-pilot
npx skills add aCash9/AppPilot --skill app-pilot
```

Node/npm is used by the installer. At runtime, the agent needs local shell access to the emulator host, SDK access, and an image viewer. AppPilot bundles its Python toolkit and native helper sources. [Supported agents and installer options](https://github.com/vercel-labs/skills/blob/main/docs/commands.md)

| Target | Runtime and helper setup |
| --- | --- |
| Android emulator, API 26+ | macOS or Linux, Python 3.9+, and Android platform-tools. Build the optional helper with `build-android-helper` using an installed JDK and SDK. Authorize helper installation for device-side transitions, Unicode input, and advanced gestures. |
| iOS simulator, iOS 17+ | macOS, Python 3.9+, full Xcode, and an installed simulator runtime. Build with `build-ios-helper` and authorize XCTest helper setup on first use. |

Boot the target and install your app build, then give the agent the app ID and acceptance criteria.

> Use AppPilot to test search in `com.example.catalog` on the booted emulator. Open Search, enter “desk lamp,” and verify that the results screen displays the query and at least one matching product. Include the app build, the result, and a screenshot.

The agent uses `devices`, `app-info`, and `start-run` to establish the run. Use the exact device ID and one agent per target. AppPilot reports missing setup and keeps installation of the app under test in the developer’s hands. [Skill workflow](skills/app-pilot/SKILL.md) · [Helper setup and command reference](skills/app-pilot/references/tools.md)

### Screen reads and evidence

```mermaid
flowchart LR
    Inspect["Agent needs screen content"] --> Query["Known control: ui-query<br/>Unfamiliar screen: ui-screen"]
    Query -->|"Semantic result"| Next["Agent chooses next step"]
    Query -->|"iOS semantic timeout"| Capture["Independent simctl screenshot"]
    Capture -->|"Visual evidence; semantic result unknown"| Next
    Next --> Check["Act once and verify the expected result"]
```

On iOS, pass `--run-dir "$RUN"` to reuse the XCTest session across commands. Use `call ui.tap --then-screen` when the next decision needs the resulting viewport, and `end-run --device ID --run-dir "$RUN"` when done. After a mutation with an uncertain outcome, inspect the device before taking another action. Empty or truncated hierarchy data leaves absence unverified.

Run artifacts live under `~/Documents/app-pilot/<app-name>/runs/<run-id>/`. The agent records `steps.json`, captures screenshots in `evidence/`, and renders `report.md`. Commands using `--run-dir` record timings. Use `--step N` to associate a command with an observation and `developer-metrics --run-dir "$RUN"` to render the timing report. Keep evidence private and redact it before sharing. [Report schema](skills/app-pilot/references/report-format.md) · [Edge cases](skills/app-pilot/references/edge-cases.md)

## Navigation memory

**Available today through explicit commands.** AppPilot saves a single verified navigation tap as a recipe scoped to its platform and app. A recipe contains the starting landmark, tap target, expected destination, and last verified build. Use stable identifiers or exact static labels.

```mermaid
flowchart LR
    First["First run<br/>learn-transition"] --> Verify["Check the live start and target<br/>Tap once and verify destination"]
    Verify -->|"Verified"| Store["Save or refresh recipe"]
    Store -->|"Later run"| Recall["list-transitions<br/>recall-transition"]
    Recall --> Verify
    Verify -->|"Unexpected state"| Inspect["Return outcome for fresh inspection"]
```

For a catalog app, learn **Home → Search**. On recall, AppPilot checks the Home landmark, resolves the Search button, taps once, and verifies that the search field appears. The agent supplies the current test query and checks the results live.

```sh
python3 skills/app-pilot/scripts/app_pilot.py learn-transition \
  --device ID --app APP_ID --run-dir "$RUN" --name open-search \
  --start-identifier home --target-identifier search-button \
  --expected-identifier search-field
python3 skills/app-pilot/scripts/app_pilot.py list-transitions --device ID --app APP_ID
python3 skills/app-pilot/scripts/app_pilot.py recall-transition \
  --device ID --app APP_ID --run-dir "$RUN" --name open-search
```

**Team routes.** Ordinary run-scoped ref taps can now return a review receipt from existing before/after viewport evidence. Confirm safe navigation with `save-observed-tap` and export it without repeating the action. End-run and developer metrics explain whether navigation was captured, learned, reused or shared. A developer can also learn a tap during the actual journey with `tap --learn`. For a newly discovered screen, use the returned capture ID to confirm a stable destination without repeating the action. Compose verified taps with `share-route`; it writes a reviewable catalog under the app checkout’s `.app-pilot/<platform>/<app-id>/`. Review and share that directory through your team's normal source control workflow. Private observations and captures stay in the run directory.

On a teammate's first run, the skill searches the checkout for a matching feature or alias, recognizes the current checkpoint and executes the remaining verified navigation in one CLI call. It stops at an unfamiliar screen or an uncertain outcome. Developer metrics count learned, reused and skipped taps. See the [team navigation walkthrough](skills/app-pilot/references/team-navigation.md) for commands, catalog format and repair.


## CI and release

The **Checks** workflow runs the unit suite and release package validation on Linux and macOS with Python 3.9 and 3.13. The Linux Python 3.9 job uses Ubuntu 24.04. It runs on pushes, pull requests, and manual dispatch. Dependabot checks GitHub Actions dependencies monthly. [Workflow](.github/workflows/checks.yml) · [Dependabot config](.github/dependabot.yml)

The self-contained skill lives in [`skills/app-pilot/`](skills/app-pilot/). Build helpers and store runtime state outside the skill. Before private distribution, run the checks below, verify hosted CI, and test installation from the reviewed Git ref. [Verification history](verification.json)

```sh
python3 -m unittest discover -s tests -v
python3 scripts/check_release.py
```
