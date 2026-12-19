# Deploy Maker Windows

[![30-second walkthrough showing repository selection, Windows npm progress, separate RAR downloads and nightly build history](docs/media/walkthrough.webp)](https://raw.githubusercontent.com/yeonatanRosental/deploymakerwindows/main/docs/media/walkthrough.mp4)

[Download the full-resolution video (MP4, 30 seconds)](https://raw.githubusercontent.com/yeonatanRosental/deploymakerwindows/main/docs/media/walkthrough.mp4) · The demo uses fictional repositories and simulated build progress.

[![RepoPack desktop dashboard with three package differences, phone alerts enabled and separate Code and Modules downloads](docs/media/dashboard.png)](docs/media/dashboard.png)

Build Windows x64 dependency bundles from Linux. RepoPack exports a Git snapshot and its Windows `node_modules` into separate RAR files. It can check `dev` against each project's main branch at 02:00 and send a phone alert when package declarations differ.

> With the [Code Whitening Service configured](#optional-code-whitening-service), clicking **Code** or **Modules** opens the RAR's folder and launches the service in a **new browser window**. The dashboard stays on your selected build. You choose which file to upload.

[Quick start](#quick-start) · [Phone commands](#phone-commands) · [Phone alerts](#phone-alerts) · [Package comparison](#package-comparison) · [Build and download](#build-and-download) · [Code Whitening Service](#optional-code-whitening-service) · [Build history](#build-history)

## Phone commands

[![Animated demo of checking packages, choosing PixelDesk in Hebrew, requesting both RARs and receiving a completion message](docs/media/phone-commands.webp)](docs/media/phone-commands.webp)

The demo uses fictional projects and simulated ntfy screens. View individual frames for the [package report](docs/media/phone-status.png), [system menu](docs/media/phone-menu.png), [archive choices](docs/media/phone-archives.png), [queued build](docs/media/phone-queue.png) and [finished build](docs/media/phone-ready.png).

After [pairing your phone](#phone-alerts) and [starting the listener](#start-the-phone-listener), send a message in your paired ntfy topic. Send each command or number as a separate message.

| Message | What happens |
| --- | --- |
| **סטטוס** | Compares the latest package declarations against each project's main branch. The Hebrew reply counts matches, differences and unavailable checks, with additions, removals and changes by system number. |
| **תבנה** | Opens the project menu. Reply with the system number, then **1** for Windows `node_modules`, **2** for source code or **3** for both. |
| **ביטול** | Closes a pending menu. A build already in the queue continues. |

For example, send **תבנה**, then **2**, then **3** to build both RARs for the second project. Each choice expires after five minutes. The last number queues a **Latest dev** build with the dashboard's usual reuse rules. RepoPack sends a queue confirmation and a completion or failure message. Find the files in the **Phone** row under **All builds** on the PC.

The standalone **סטטוס** check leaves builds, saved dashboard reports and alert history alone. It has a 10-second cooldown. Numbered replies can follow each other immediately. The listener ignores messages older than 90 seconds on reconnect.

## Phone alerts

[![RepoPack pairing panel with a hidden QR code beside a simulated 02:00 ntfy notification on a phone](docs/media/phone-alerts.png)](docs/media/phone-alerts.png)

The phone screen is a simulation. Open your own dashboard to generate the pairing code. **Keep your topic and QR code private.** Anyone who knows the topic can read or publish messages there. With the optional listener running and alerts enabled, they can also request builds that run npm scripts on the host. Use trusted projects and choose aliases you are comfortable sending to `ntfy.sh`. Archives, logs and package versions stay on the PC.

1. After [setup](#quick-start), install [ntfy for Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy) or [ntfy for iPhone](https://apps.apple.com/app/ntfy/id1625396347) and allow notifications.
2. On the computer running RepoPack, open [Phone alerts](http://127.0.0.1:8791/#phone-alerts) and choose your phone type. On Android, scan the QR code to subscribe. On iPhone, copy the topic from the QR code or the displayed text, tap **+** in ntfy, and paste it into the topic field. Both use the default `ntfy.sh` server.
3. Click **Send test**. When the notification arrives, click **Enable alerts**. To retire the topic, click **Turn off & forget** and remove the subscription from your phone.

The desktop uses `qrencode` to generate QR codes locally. If it is unavailable, enter the topic manually. See the [ntfy phone guide](https://docs.ntfy.sh/subscribe/phone/) for subscription options.

### Start the phone listener

Automatic alerts work without the listener. To accept commands, keep the dashboard running and start the listener from a second terminal in the same checkout.

```bash
python3 phone_status.py
```

Leave the host awake, online and signed in with its Git credentials available. You can close the browser. For automatic startup, use the [user services](#optional-daily-builds-at-0200) below.

The menu follows `repos.json` in order. By default, only numbered labels such as **מערכת 1** appear on the phone. The **Phone alerts** panel maps these numbers to local folders. For optional custom labels, create an ignored `phone-aliases.json` alongside `repos.json`. Use distinct labels of up to 24 characters.

```json
{"LumaNotes": "לומה", "PixelDesk": "פיקסל"}
```

You can then send **תבנה פיקסל** to skip to the archive choices. Restart the dashboard and listener after changing either configuration file.

## Quick start

Use an x86-64 Linux host with Python 3.12 or later, Git, curl, 64-bit Wine including `wineboot`, and `unrar` for extraction checks. Use a trusted desktop account. npm install scripts run with that account's permissions. Wine does not isolate those scripts from the host.

Clone the tool alongside the repositories you want to package.

```bash
git clone https://github.com/yeonatanRosental/deploymakerwindows.git
cd deploymakerwindows
cp repos.example.json repos.json
```

Edit `repos.json` to list the folder names of your local Git checkouts. For instance, if the tool is in `~/projects/deploymakerwindows` and your app is in `~/projects/ExampleApp`, use the following list.

```json
["ExampleApp"]
```

Only listed siblings are eligible. The file stays out of Git. Leave credentials out of it. Restart the dashboard and any running listener after changing the list.

```bash
./pack --list
./pack --setup
python3 server.py
```

Open [RepoPack on this computer](http://127.0.0.1:8791/). The server binds to loopback. Keep it local because anyone with access to this endpoint on the machine can read builds and start jobs.

Setup downloads a pinned Windows Node.js 24.24.0 distribution and verifies its checksum. It uses an installed `rar` executable if available, otherwise it downloads a checksum-verified RAR 7.23 trial. See `.tools/rar/license.txt` for trial and licensing terms. The runtime, npm cache and RAR executable stay on the build host.

## Package comparison

[![Sample comparison with a new backend dependency, a changed frontend version and a removed shared dependency](docs/media/packages.png)](docs/media/packages.png)

Click **Check now** to fetch both branches over HTTPS without building archives. Expand **view packages** to compare each dependency by file and section. **Absent** means that declaration is missing on one branch. **Outside dev install** identifies a manifest outside the selected installation folders.

RepoPack also checks on every **Latest dev** build and scheduled run, even when both RARs can be reused. Checks include development, optional, peer and bundled dependencies, peer metadata and overrides. They ignore folders named `E2E` at any depth. Script, lockfile and project version changes alone do not trigger alerts.

The default comparison is `main` against `dev`. To use a different main branch for one repository, create a local `branches.json` alongside `repos.json` and restart the dashboard.

```json
{"ExampleApp": "release/stable"}
```

Remote builds still use `dev`. An unavailable comparison branch shows **Check unavailable** and lets the build continue. Local and offline builds leave the comparison unchanged.

Each enabled channel sends once per repository for a new set of differences. Matching branches reset the alert. Failed deliveries retry on the next check if the differences persist. **Sent to ntfy** means the service accepted the message. Phone delivery depends on connectivity and notification settings.

### Desktop and email alerts

Install `notify-send` for desktop notifications. For optional detailed email alerts, install `zenity` and `secret-tool` and use a desktop keyring. Click **Set up email** to enter the recipient, Gmail sender and [Google app password](https://support.google.com/accounts/answer/185833). The desktop dialog verifies the login over TLS and stores the app password in the keyring. Email includes the repository, branches, changed packages and versions. Choose a recipient who is allowed to see those details.

Local settings, delivery records and topics stay in ignored files. Keep `repos.json`, `phone-aliases.json`, `branches.json`, `typescript-fixes.json`, `out/`, `.tools/` and `.work/` out of commits and screenshots.

## Build and download

![The user toggles Windows dependencies, starts a build, watches npm progress, and finds the Code and Modules downloads](docs/media/build.gif)

1. Select an app. **Latest dev** fetches the remote `dev` branch over HTTPS without switching branches or changing working files. **Local** includes uncommitted edits and new files that Git has not ignored.
2. Choose **Source code**, **node_modules** or both. Watch progress in **All builds**. Each verified archive becomes available as soon as it is ready.
3. Click **Code** or **Modules** in the same build row. By default, each click downloads a RAR. If you set `CODE_WHITENING_SERVICE_URL`, each click shows the RAR in your file manager and opens the **Code Whitening Service** in a separate browser window.
4. On Windows, extract both archives into the same empty directory, preferably a short path like `C:\apps`. The two archives share a top-level app folder.
5. Use Windows x64 Node.js 24 and supply any required environment files. Run your project's build or start scripts. Running `npm ci` on the destination replaces the extracted dependencies.

The source archive excludes `.git`, `dist`, `node_modules`, build output, local environment files, npm configuration, key files and previous archives. Environment templates are retained. Inspect archives before sharing them because filename filters cannot detect secrets embedded in code or examples.

The Windows build runs `npm install --include=dev` followed by `npm ci --include=dev` in disposable copies of applicable shared, backend, frontend and root packages. It includes optional dependencies and uses `--install-links` for portable copies. npm workspaces install at the root. Shared libraries are built before their consumers. The tool checks package resolution, Windows command shims, supported native modules and the RAR contents. Large packages with many small files can take several minutes under Wine.

### Optional Code Whitening Service

[![Clicking Code or Modules highlights the matching PixelDesk RAR in the file manager and opens the Code Whitening Service in a separate browser window](docs/media/code-whitening.webp)](docs/media/code-whitening.png)

[View the full-size still](docs/media/code-whitening.png). The preview uses a fictional project and simulated file manager and service windows. The dashboard stays open while you choose the file to upload.

If you use a Code Whitening Service, copy [.env.example](.env.example) to `.env` beside `server.py`. Set `CODE_WHITENING_SERVICE_URL` to your service's HTTPS address. Leave credentials, query parameters and fragments out of the address. Keep `.env` private. A process environment variable with the same name takes priority.

Restart the dashboard after changing the setting. For a systemd installation, run `systemctl --user restart windowspack-web.service` once the queue is idle.

RepoPack verifies the selected RAR before opening the service. If your browser blocks the new window, use the **Open Code Whitening Service** link above the build list. Uploads are manual. RepoPack sends no archives, file paths or build details to the service.

The dashboard uses the Linux desktop's FileManager1 interface through `busctl`, with `gio` as a fallback to open the folder. Reused modules can be in an older build folder. Leave the setting empty to keep browser downloads.

### Optional TypeScript fixes

For a project that needs a known correction in its Windows export, add literal substitutions to a local `typescript-fixes.json`. The tool edits only the temporary copy. For example, this rule handles a possibly missing label in a fictional app.

```json
{
  "ExampleApp": [
    {
      "file": "Frontend/src/label.ts",
      "find": "const label: string = item.label;",
      "replace": "const label: string = item.label ?? '';"
    }
  ]
}
```

Each rule runs only if the source text occurs exactly once and the replacement is absent. Paths must point to TypeScript files or `tsconfig*.json` within the export. The build log lists changed files, and corrected source archives end in `-ts-fixed-code.rar`. No rules are enabled by default.

### Terminal commands

```bash
./pack ExampleApp
./pack --all --check-packages
./pack --code-only ExampleApp
./pack --modules-only ExampleApp
./pack --local ExampleApp
./pack --offline ExampleApp
./pack --all --daily --jobs 3
```

Offline mode uses the local checkout and an existing Windows npm cache. A missing dependency fails the build. For remote builds, configure Git's HTTPS credential helper before starting the service. The tool converts SSH origins to HTTPS for the fetch and supports the GitHub desktop keyring via Git's libsecret helper when installed. Background jobs cannot prompt for credentials.

## Optional daily builds at 02:00

The user services assume a checkout at `~/deploymakerwindows`. If you cloned elsewhere, set `WorkingDirectory` in each installed service file to the absolute checkout path before enabling it. Stop any manually started dashboard or listener first.

```bash
mkdir -p ~/.config/systemd/user
cp systemd/windowspack* ~/.config/systemd/user/
```

After adjusting the paths if needed, run the following commands.

```bash
systemctl --user daemon-reload
systemctl --user enable --now windowspack-web.service windowspack.timer
systemctl --user list-timers windowspack.timer
```

To also accept phone commands at sign-in, run `systemctl --user enable --now windowspack-phone.service`. To stop commands while keeping automatic alerts, run `systemctl --user disable --now windowspack-phone.service`.

The timer uses local time. Leave the machine awake, online and signed in with its keyring unlocked for on-time fetches. The persistent timer catches up after a missed run. Check logs with `journalctl --user -u windowspack.service`. To pause the schedule, run `systemctl --user disable --now windowspack.timer`.

- Scheduled comparisons start together. The supplied service limits npm and archive work to three projects at a time.
- A daily job skips packaging when the dev commit and export rules are unchanged and both previous archives are present at their recorded sizes.
- A new commit with unchanged package declarations reuses the verified Windows dependency RAR. Changes to dependency names, ranges, development dependencies or install settings trigger a fresh install. A lockfile-only edit does not trigger one. Manual builds can always refresh source.
- If a shared library's source changes while its dependency bundle is reused, rebuild and refresh the installed local copies after extraction. Check the build log for the command for supported `sharedFiles` projects.
- Build data stays under `out/`. The dashboard displays the most recent 40 jobs per repository plus active jobs. Retain original RARs while newer builds reference them. Monitor disk space.

## Checks

```bash
python3 -m unittest -v
python3 verify.py ExampleApp
```

Unit tests use temporary fixtures. The second command extracts the latest paired build into a temporary directory and checks the dependencies with Windows Node.js under Wine. Omit the repository name to verify every configured app.

## Build history

[![All builds shows a frontend install, an unchanged dev branch, and a new build reusing previous modules](docs/media/history.png)](docs/media/history.png)

**All builds** shows the current npm step and file count. **Unchanged** links to both previous archives. **Reused modules** means a new source archive is paired with an existing dependency download.

## Dashboard theme

The retro interface has a motion toggle, a stills gallery and a popup cascade that closes with Escape. **Stills + credits** links to the source of each image. The gallery uses third-party imagery including stills from *Serial Experiments Lain*. Credits and links are in [web/wired.js](web/wired.js). All images load locally.
