# AppPilot

**Give your coding agent a way to see and test what it builds.**

AppPilot is a mobile QA skill for iOS and Android. Your agent can tap, swipe, type and inspect screenshots in the app you installed. It can follow a user journey, check the result against your requirements and show you the exact screen behind each finding.

> Use AppPilot on my Android emulator. In Demo Store, open Account → Preferences. Tell me whether notifications are enabled, show me the screenshot and return Home. Leave the setting unchanged.

![AppPilot follows Home to Account to Preferences and back, keeping the Preferences screenshot for the report](assets/replay.svg)

## Get started

**1. Install the skill** from your project folder. Choose your coding agent when prompted.

```sh
npx skills add aCash9/AppPilot --skill app-pilot
```

You need Git, Node.js with npm, Python 3.9+ and an agent that can keep a terminal session open and inspect local images. The installer needs access to this repository. No manual clone is required.

<details>
<summary>Using a private repository with GitHub SSH access?</summary>

If the short command asks for HTTPS credentials, use your authorized SSH key.

```sh
npx skills add git@github.com:aCash9/AppPilot.git --skill app-pilot
```

</details>

**2. Choose a [device](#device-setup).** Install your build and open it on the starting screen. AppPilot leaves installation and updates of your app to you.

**3. Ask for a check.** Name the device, app, expected result and any limits. Give a short navigation hint the first time. Ask for the report and screenshots when the agent finishes.

## What you can ask

### Check a UI change during development

A product card can look fine in a preview and break when a real title wraps onto three lines. After you install the new build, your agent can inspect the layout with the data your app loads and use the screenshot to refine the code.

> Use AppPilot on my USB-connected Android phone. Search Demo Store for refrigerators. Find a long product name and check whether it overlaps the price. If it does, show me the screenshot and suggest a code fix.

### Validate a feature from start to finish

> Use AppPilot on my wired iPhone. In Demo Store, open Support from the chat icon on Home. Check that the welcome message and composer appear. Close chat and verify I'm back on Home. Don't send a message.

### Repeat a check on the next build

> Use AppPilot on the iOS Simulator. Recheck Demo Store Support. Verify the welcome message, composer and return to Home. Include a screenshot for each finding.

Include the expected behavior each time. AppPilot remembers verified navigation across builds. The agent evaluates fresh evidence for each check.

## Device setup

| Target | Setup |
| --- | --- |
| Android emulator | On macOS or Linux, install Android SDK Platform-Tools and start an emulator. Run `adb devices -l` and look for an entry such as `emulator-5554 device`. |
| USB Android phone | Install Platform-Tools, enable USB debugging, connect by USB and authorize your computer. The unlocked phone must appear once in `adb devices -l` with state `device` and a USB path such as `usb:1-2`. |
| iOS Simulator | On a Mac with full Xcode, boot an iOS 17+ simulator. Ask your agent to build the AppPilot XCTest helper once and approve its first launch. |
| Wired iPhone | Pair your unlocked iPhone with a Mac running full Xcode. Enable Developer Mode and approve signing and installing the helper with your Xcode team. |

**Phones are opt-in.** Explicitly request a connected phone. If several targets match, specify the device ID. A sandboxed agent may need host access to ADB or Xcode for discovery.

<details>
<summary>Helper setup and upgrades</summary>

Run these commands from the installed [skill folder](skills/app-pilot/). For a project-local Codex installation, this is typically `.agents/skills/app-pilot/`.

For the simulator, run

```sh
python3 -B scripts/setup_ios.py
```

For a wired iPhone, supply the raw device UDID and your team ID. Xcode may update provisioning profiles.

```sh
python3 -B scripts/setup_ios.py --iphone YOUR_UDID --team YOUR_TEAM_ID
```

Rebuild older iOS helpers to enable the latest toolbar recognition. See [iOS signing and trust](skills/app-pilot/native/ios/README.md). Android uses ADB directly for screenshots, taps and swipes. Unicode input may require the [optional Android helper](skills/app-pilot/native/android/).

</details>

## How navigation memory works

- **First visit.** The agent reads screenshots and explores. AppPilot records observations automatically. Supported iOS tabs and toolbar buttons can become reusable when native information and visual checks agree. Other safe controls need confirmation.
- **Repeat visit.** AppPilot can follow several verified steps in one request. It favors reliable routes, checks the current screen and target before input, and saves evidence along the way. Typed text, submissions and changing search results stay out of reusable routes.
- **Different device or zoom.** AppPilot can suggest paths learned for the same app ID on another layout. Each device must verify its own controls before replay.
- **Unexpected screen.** AppPilot pauses a verified journey and records the interrupted step. If a tap may have gone through, resuming requires proof of arrival. AppPilot never automatically repeats that tap.

<details>
<summary>Optional · See what AppPilot remembers</summary>

Ask your agent to **show the App Map for your app**. It generates a private, interactive HTML snapshot from saved memory, even with the device disconnected. Choose two screens to explore a route or look for missing return paths. Ask again for an updated snapshot.

Ordinary QA runs work independently of the viewer. To export manually from the installed skill folder, replace the example app ID below.

```sh
python3 -B scripts/show_map.py com.example.store
```

</details>

## Results and privacy

Each run lives under `~/Documents/app-pilot/<app-id>/runs/<run-id>/`.

| File | What to look for |
| --- | --- |
| `report.md` | Passed, failed, blocked and untested checks with links to evidence |
| `evidence/` | Original screenshots, including intermediate screens |
| `steps.json` and `journeys/` | Action history and recovery checkpoints |
| `developer-metrics.md` | Timing, device calls and navigation reuse |

AppPilot stores memory, optional maps and helper builds under `~/Documents/app-pilot/_runtime/`. Screenshots and reports may contain personal data. Review them before sharing and check your coding agent's data settings before using sensitive accounts.

## Development and feedback

AppPilot is developed and maintained by Akash Srivastava. Feedback and bug reports are welcome, but external code contributions, modified distributions and unofficial releases are not authorized. The official releases are maintained by the author.

## License

AppPilot is **source-available, not open source**. It is free to install and use unmodified for personal, non-commercial purposes under the [AppPilot Personal Non-Commercial License](LICENSE). Commercial use (including employer or client work), modifications, and redistribution are prohibited without the author's prior written permission. These terms do not revoke permissions validly granted under an earlier license.
