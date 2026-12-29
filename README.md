# AppPilot

**Teach your coding agent a mobile journey once. Replay the verified steps locally and inspect the screenshots that matter.**

AppPilot is a skill for testing developer-installed apps on an iOS Simulator, a wired iPhone or an Android emulator. Your agent explores unfamiliar screens, decides what to test and evaluates the result. A local Python runner handles device input, checks known destinations and saves evidence for each run.

> Use AppPilot on my running iOS simulator. In the demo store, open Account from Home, then open Preferences. Verify that notifications are enabled without changing them. Show me the evidence and return to Home.

On a later run, you can ask for the same check without describing the route. AppPilot reuses verified navigation across app builds and reads the current state from the device.

[Install](#install) · [Device setup](#device-setup) · [How replay works](#how-replay-works) · [Evidence](#evidence-and-privacy) · [Agent instructions](skills/app-pilot/SKILL.md)

## Install

Use Python 3.9+ and a coding agent that can keep a terminal session open and inspect local PNG files. The Python toolkit uses the standard library. No external device automation service is required.

Clone the repository with an account that has access. From the checkout, install the skill using the skills installer, or point your agent directly at [SKILL.md](skills/app-pilot/SKILL.md).

```sh
git clone git@github.com:aCash9/AppPilot.git
cd AppPilot
npx skills add "$PWD" --skill app-pilot
```

The installer requires Node.js and npm. The complete portable skill lives in [skills/app-pilot](skills/app-pilot). Keep its scripts, toolkit and native sources together.

## Device setup

Install and open the app under test yourself. Tell the agent which app and device to use, what success looks like and which actions are permitted. If multiple targets match, select one explicitly.

| Target | Requirements | First run |
| --- | --- | --- |
| iOS Simulator | macOS, full Xcode, booted iOS 17+ simulator | Build the simulator helper below. |
| Wired iPhone | macOS, full Xcode, paired and unlocked iPhone, Developer Mode, signing team | Explicitly request the wired device and authorize helper signing and installation. |
| Android emulator | macOS or Linux, Android platform-tools, running emulator | Basic gestures use ADB. Unicode input may require the optional [Android helper](skills/app-pilot/native/android/). |

### iOS helpers

Run the appropriate command from the repository root after authorizing setup. Replace the physical device placeholders with the raw UDID and team ID. Xcode may update provisioning profiles for the signed build.

```sh
# Simulator
python3 -B skills/app-pilot/scripts/setup_ios.py

# Wired iPhone
python3 -B skills/app-pilot/scripts/setup_ios.py --iphone UDID --team TEAM_ID
```

First use installs the separate XCTest host and runner. Keep the selected app in the foreground. Trust and permission changes stay with the device owner. See [iOS setup](skills/app-pilot/native/ios/README.md) for signing and helper upgrades.

### Start a test

Normally the agent starts the runner. For direct use, launch one persistent process with writable stdin. Both iOS targets require host access to Xcode. In sandboxed Codex use `require_escalated` and `tty: true` at launch.

```sh
python3 -B skills/app-pilot/scripts/pilot.py --ios
```

Omit `--ios` for Android. Send one JSON array per line and wait for each reply. Use `["devices","ios"]` for simulators, `["devices","android"]` for emulators or `["devices","iphone"]` for explicitly requested wired phones. Ordinary discovery excludes physical phones.

## How replay works

```mermaid
flowchart LR
    A[Agent sets a goal] --> B{Verified path?}
    B -->|Yes| C[Run locally]
    B -->|No| D[Explore with agent]
    D --> E[Verify and save safe steps]
    E --> C
    C -->|Checkpoint| F[Save screenshot and progress]
    F -->|More steps| C
    F -->|Done| G[Agent reviews evidence]
    C -->|Blocked| H[Hand control to agent]
    H -->|Verified recovery| C
```

- **Learn.** Raw taps and swipes produce observations. Supported iOS tabs and static navigation can become reusable controls automatically when native landmarks and screenshots agree. Other controls may need explicit teaching. Dynamic product results, submissions and typed text stay out of reusable routes.
- **Reuse.** Memory follows the app ID, device and zoom layout across builds. Each step checks the current screen, exact target pixels and destination. Changed content can stop replay. Keep zoom, appearance and orientation stable. For magnification modes with identical logical dimensions, use a separate named zoom profile.
- **Verify.** A completed route establishes where the app went. The agent still checks whether the feature behaved as expected.

### Choose a journey

The following examples assume the corresponding screens and controls have already been verified. Use the names returned by your own session.

| Goal | Request |
| --- | --- |
| Find verified paths from the current screen | `["paths"]` |
| Reach a destination, allowing a verified restored tab | `["reach","preferences"]` |
| Visit a screen and return in one request | `["visit","preferences","home"]` |
| Require an exact regression sequence | `["navigate","home.account","account.preferences","preferences.home"]` |
| Save the recently verified navigation chain | `["save-flow","review_preferences"]` |
| Inspect a stopped journey | `["journey","JOURNEY_ID"]` |
| Continue after resolving the blocker | `["resume","JOURNEY_ID"]` |

AppPilot validates up to 256 navigation steps before starting. If step 70 stops, the agent receives the last verified checkpoint, expected destination, screenshot and dispatch status. After resolving the problem, the agent can resume on the same app, device and zoom profile, even in a fresh session. A possibly dispatched action is never resent. Its destination must be verified live before continuing.

Setting changes require separate authorization and a verified setup flow. Never use ordinary navigation to change an account, environment or permission. See the [skill workflow](skills/app-pilot/SKILL.md) for setup, recovery and assertions.

## Evidence and privacy

Each checkpoint has an image path and an evidence ID. After returning Home, the agent can still attach the Preferences screenshot to the right assertion. Pass the original ID, or a list of IDs for a comparison.

```jsonl
["check","passed","Notifications enabled","The switch is on","EVIDENCE_ID"]
["finish"]
```

Run artifacts stay under `~/Documents/app-pilot/<app-id>/runs/<run-id>/`.

| Artifact | Contents |
| --- | --- |
| `report.md` | Recorded checks, outcomes and linked evidence |
| `steps.json` | Action timeline, observations and timings |
| `evidence/` | Original device screenshots |
| `journeys/` | Durable navigation checkpoints and recovery state |
| `developer-metrics.md` | Device time, local work, waiting time and replay counts |

Memory and helper builds live under `~/Documents/app-pilot/_runtime/`. Reusable maps store names, coordinates and region digests. Screenshots can contain personal data. Review them before sharing, and keep run directories, signing credentials and build products out of Git.

## Troubleshooting

| Symptom | Next step |
| --- | --- |
| `ios_host_required` | Relaunch with host access and repeat discovery. |
| Discovery succeeds with no targets | Boot the intended simulator or emulator, or check USB pairing and unlock the selected phone. |
| `device_busy` | Finish the owning session or wait for its idle timeout. Do not delete the lock. |
| A landmark or target changed | Inspect the latest screenshot. Verify the new layout before teaching a new route. |
| A device action timed out | Inspect the live state before continuing. Never repeat an uncertain input. |

## Development

Start with the [visual session](skills/app-pilot/toolkit/app_pilot/visual.py), [navigation graph](skills/app-pilot/toolkit/app_pilot/navigation.py) and [journey runner](skills/app-pilot/toolkit/app_pilot/journey.py). The [archived semantic CLI](skills/app-pilot/archive/legacy-workflow.md) has a separate entry point and route catalog.

```sh
python3 -B -m unittest discover -s tests -p test_visual.py
python3 -B -m unittest discover -s tests
python3 -B scripts/check_release.py
```

See [verification notes](verification.json) for local coverage and limitations. Fixture tests, packaging checks and live device runs cover different behavior. This repository is intended for private distribution. No open-source license has been selected.
