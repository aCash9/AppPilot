# AppPilot

Test a mobile app by telling your coding agent what to check. AppPilot runs on a local **iOS Simulator**, **Android emulator** or **wired iPhone** and saves screenshots alongside the test results.

> Use AppPilot on my Android emulator. In Demo Store, open Account, then Preferences. Check whether notifications are enabled without changing them. Show me the screenshot and return to Home.

Once AppPilot has verified the route, you can shorten the request to “Check notification settings in Demo Store again.” The agent reads the current setting from the app each time.

## Install the skill

You need Python 3.9+ and a coding agent that can keep a terminal open and inspect local screenshots.

```sh
git clone git@github.com:aCash9/AppPilot.git
cd AppPilot
npx skills add "$PWD" --skill app-pilot
```

The installer uses Node.js and npm. You can also open the checkout in your coding agent and ask it to follow [SKILL.md](skills/app-pilot/SKILL.md) directly.

## Set up your device

Choose one target. Install the app you want to test yourself and open it on the starting screen. Run the setup commands below from the repository root.

### iOS Simulator

On a Mac with full Xcode, boot an iOS 17+ simulator. Build the AppPilot test helper once.

```sh
python3 -B skills/app-pilot/scripts/setup_ios.py
```

The first test starts the XCTest helper. Give your agent host access to Xcode so it can discover the simulator.

### Android emulator

On macOS or Linux, install Android SDK Platform-Tools and start a virtual device in Android Studio. Check that ADB can see it.

```sh
adb devices
```

Look for an entry such as `emulator-5554` with status `device`. Taps, swipes and screenshots work through ADB. Unicode input may require the optional [Android helper](skills/app-pilot/native/android/).

### Wired iPhone

Connect your unlocked iPhone to a Mac with full Xcode. Pair it, enable Developer Mode and select a development team in Xcode. With permission to sign and install the AppPilot helper, run the following command with your device and team IDs.

```sh
python3 -B skills/app-pilot/scripts/setup_ios.py --iphone YOUR_UDID --team YOUR_TEAM_ID
```

Use the raw device UDID. Xcode may update provisioning profiles. Keep the phone unlocked and explicitly ask the agent to use your **wired iPhone**. Physical phones are excluded from default discovery. See [iOS helper setup](skills/app-pilot/native/ios/README.md) for signing and trust details.

## Run a test

Tell the agent which app and device to use, what to verify and which actions are allowed. For unfamiliar screens, include a short description of how to get there.

> Use AppPilot on my wired iPhone. In Demo Store Beta, open Support using the chat icon on Home. Wait for the message field to appear. Take a screenshot, close the chat and return to Home. Do not send a message.

**On the first run**, AppPilot records what happened. It can automatically learn supported iOS navigation when native controls and screenshots agree. Unfamiliar controls may need guidance. Changing search results and submissions stay out of reusable routes.

**On repeat runs**, AppPilot can follow verified paths locally, capture evidence at each stop and return control to the agent for review. Memory carries across app updates on the same device and zoom layout.

**If a step fails**, the agent gets the last verified screen, the interrupted step and its screenshot. It can resolve the blocker and resume from a checkpoint. AppPilot never automatically repeats an action that may already have run.

## Find your results

Ask the agent for the report and the screenshots behind each finding. Runs are saved locally under `~/Documents/app-pilot/<app-id>/runs/<run-id>/`.

| File | What it contains |
| --- | --- |
| `report.md` | Test results with links to the relevant screenshots |
| `evidence/` | Original screenshots, including intermediate screens |
| `steps.json` and `journeys/` | Action history and recovery checkpoints |
| `developer-metrics.md` | Timing, device calls and navigation reuse |

Screenshots may contain personal information. Review them before sharing. AppPilot keeps local memory and helper builds under `~/Documents/app-pilot/_runtime/`.

## Contributing

The [skill folder](skills/app-pilot/) is the complete installable package. See [agent instructions](skills/app-pilot/SKILL.md) for runner commands and [contributor notes](AGENTS.md) for development checks. GitHub Actions runs the [tests](tests/) and [checks the skill in an isolated directory](scripts/check_release.py).
