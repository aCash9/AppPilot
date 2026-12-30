# Maintainer instructions

- Product scope: a developer asks their existing coding agent to test a new feature on a local Android emulator, explicitly selected USB Android phone, iOS simulator or explicitly selected wired iPhone, follow the basic user journey, probe relevant failures and produce an evidence-backed report.
- Keep the workflow explicit: choose among multiple running targets, verify the developer-installed build, obtain missing flow/expectations, execute, investigate and report. Do not guess the target or acceptance criteria.
- Keep only tools needed for this workflow. Cloud devices, automatic device provisioning, WebView DOM tooling, folding, live streaming and upstream engine parity are outside scope.
- Maintain our independent Python toolkit/native helpers. No external device engine or agent service dependency.
- Inspect relevant files with targeted searches. Make the smallest correct change, reuse utilities and preserve unrelated changes. Use a short plan for complex work.
- Ask before adding dependencies. No global/sudo installs or automatic SDK, trust, permission or device-data changes. Helper setup is separate from installation of the app under test.
- Do not install, reset, uninstall or modify the developer's app as part of a QA run. Ask for authorization for destructive feature actions or externally visible transactions.
- Run focused tests before the full suite. Separate fixture, build and live-app evidence; unsupported checks are blocked, never passed. Keep credentials, evidence, keys and build output out of Git.
- Update README.md or AGENTS.md when usage changes. Keep documentation concise. Do not publish, push or create a remote without authorization.

- Semantic checks must preserve uncertainty: empty/truncated trees and unknown visibility do not prove absence. Waits include native subprocess deadlines; poll host sessions through completion. Report generation formats recorded observations and never turns command success into a feature pass.

- Preserve bounded semantic ref recovery: retry only explicit pre-action stale rejection with unique identifier/type; never replay runner crashes. Report context comes from recorded evidence; cleanup_authorized is metadata, not deletion or expanded authorization.

- AppPilot is distributed as the self-contained skills/app-pilot folder. Keep generated state/builds under `~/Documents/app-pilot/_runtime/`, never in the installable skill. The public repository is source-available under the AppPilot Personal Non-Commercial License; official changes and releases are controlled by the owner. Keep both LICENSE files identical and SKILL.md license metadata consistent. Do not accept external code contributions without the owner's explicit permission. Run scripts/check_release.py and the focused/full test checks before a release; do not claim hosted CI or every agent was tested from local packaging checks.

- Route normal waits through selector-scoped ui.screen. Presence within viewport geometry is not confirmed occlusion visibility; zero-match queries require a completed nonempty source hierarchy to establish viewport accessibility nonvisibility.
- Bound read-only native phases from the host; snapshot APIs may block before traversal. Use immutable snapshots for tree collection, retain explicit truncation/phase errors, and never replay mutations after a timeout.

- Store reusable transitions only after a verified destination. Scope them by platform and app, record the observed build, and resolve every landmark live on recall. Use stable identifiers or static labels. Keep capture evidence in the run directory and never replay an action with an unknown outcome.

- The primary skill uses scripts/pilot.py and one persistent screenshot session. Keep the old command entrypoint and workflow under archive. Semantic selector rules above apply to that legacy path. Visual replay uses original PNG coordinates on a fixed device and zoom layout across builds, with unique screen and target checks before input and destination checks before learning. Keep unclassified raw actions, typed text and screenshots out of reusable routes. Compare exact target patches before replay. Quiet frames do not prove readiness. Never retransmit a wired action after a lost acknowledgement. Run tests/test_visual.py first for visual changes.

- Keep physical phones opt-in and outside default device discovery. Require permission for personal Xcode signing and first helper installation. Never change device trust, activate an unrelated app or automatically retry a failed device action.

- Keep ordinary navigation separate from explicit debug setup. Validate the expanded path before acting, check the selected state live and stop on unexpected values. Never let an ordinary route perform a setting change or store dynamic search results as reusable controls.

- Keep passive observations separate from actionable controls. Never promote frequency or visual change alone into navigation. Use host Xcode access for both iOS discovery paths and preserve the distinction between failed discovery and an empty inventory.

- Journal verified navigation before dispatch. A possibly sent step may resume only from the verified destination. Keep journey evidence in the run and bind delayed assertions to their original capture IDs. Never auto-resume settings or unclassified actions.

- Generate the private App Map snapshot only on explicit request. Keep viewer imports, reads and writes out of QA and navigation planning. Cross-layout hints never authorize input. Only verified local bindings may drive replay. Preserve binding history and exclude mutable reliability metrics from checkpoint signatures.
