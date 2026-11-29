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

After updating AppPilot on a Mac with an older iOS helper, run `build-ios-helper` again to select the updated runner. It tracks foreground changes when an app launches after the XCTest session has started. If you set `APP_PILOT_XCTESTRUN` explicitly, point it at the new build.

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

AppPilot can learn a route during an ordinary QA task. For example, one agent can learn how to open a payment filter sheet, and a teammate can use that route on their first run.

1. **Capture the tap.** Use the same `--run-dir` for a full `ui-screen`, a tap on a unique element ref, and the resulting full viewport. On iOS, `call ui.tap --then-screen` combines the last two operations. When the observations identify a new, unique destination landmark, the CLI returns a `review_navigation` receipt.
2. **Save and share.** While the destination is visible, the agent uses `save-observed-tap` to verify stable identifiers or exact static labels and save the tap locally. `share-route` composes saved taps into a route under `.app-pilot/<platform>/<app-id>/` in the app checkout. Review that directory and share it through source control. Screenshots and capture receipts stay in the local run folder.
3. **Reuse on the next run.** The agent searches the checkout by feature name or alias with `find-route`, then calls `recall-route`. AppPilot recognizes the current checkpoint, skips any completed prefix, and verifies each remaining tap against the live app. An unfamiliar screen or uncertain action outcome stops the route for inspection.

To check whether memory helped, open `developer-metrics.md` in each run folder. On the learning run, look for **locally learned taps** and a **route export**. On the teammate’s run, look for **reused and verified taps**. A receipt alone means there is a candidate awaiting review. `end-run` also returns a navigation summary, including when nothing was saved.

For explicitly planned navigation, `learn-transition` and `tap --learn` can learn a tap as it is performed. Use `list-transitions` and `recall-transition` for local single-tap recipes. [Command examples and catalog format](skills/app-pilot/references/team-navigation.md)

## CI and release

The **Checks** workflow runs the unit suite and release package validation on Linux and macOS with Python 3.9 and 3.13. The Linux Python 3.9 job uses Ubuntu 24.04. It runs on pushes, pull requests, and manual dispatch. Dependabot checks GitHub Actions dependencies monthly. [Workflow](.github/workflows/checks.yml) · [Dependabot config](.github/dependabot.yml)

The self-contained skill lives in [`skills/app-pilot/`](skills/app-pilot/). Build helpers and store runtime state outside the skill. Before private distribution, run the checks below, verify hosted CI, and test installation from the reviewed Git ref. [Verification history](verification.json)

```sh
python3 -m unittest discover -s tests -v
python3 scripts/check_release.py
```
