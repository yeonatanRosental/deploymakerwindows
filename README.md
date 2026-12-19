# Deploy Maker Windows

Build Windows x64 dependency bundles from a Linux machine. RepoPack is a local dashboard and command-line tool that exports a Git snapshot and its Windows `node_modules` into separate RAR files. A systemd timer can check the `dev` branch of each selected repository every night.

**[▶ 30-second video walkthrough (MP4)](https://raw.githubusercontent.com/yeonatanRosental/deploymakerwindows/main/docs/media/walkthrough.mp4)** · [Animated preview](#build-and-download) · [Screenshots](#screenshots) · [Quick start](#quick-start)

[![RepoPack desktop dashboard showing the latest dev branch, Windows x64 packages and two separate RAR downloads](docs/media/dashboard.png)](docs/media/dashboard.png)

The walkthrough uses the real dashboard with fictional repositories and simulated build progress. On-screen captions follow a build from selecting a repo to finding its downloads and checking which archives the nightly job reused.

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

Only listed siblings are eligible. The file stays out of Git. Leave credentials out of it. Restart the dashboard after changing the list.

```bash
./pack --list
./pack --setup
python3 server.py
```

Open [RepoPack on this computer](http://127.0.0.1:8791/). The server binds to loopback. Keep it local because anyone with access to this endpoint on the machine can read builds and start jobs.

Setup downloads a pinned Windows Node.js 24.24.0 distribution and verifies its checksum. It uses an installed `rar` executable if available, otherwise it downloads a checksum-verified RAR 7.23 trial. See `.tools/rar/license.txt` for trial and licensing terms. The runtime, npm cache and RAR executable stay on the build host.

## Build and download

![The user toggles Windows dependencies, starts a build, watches npm progress, and finds the Code and Modules downloads](docs/media/build.gif)

1. Select an app. **Latest dev** fetches the remote `dev` branch over HTTPS without switching branches or changing working files. **Local** includes uncommitted edits and new files that Git has not ignored.
2. Choose **Source code**, **node_modules** or both. Watch progress in **All builds**. Each verified archive becomes available as soon as it is ready.
3. Download both files from the same build row. Extract them into the same empty directory on Windows, preferably a short path like `C:\apps`. The two archives share a top-level app folder.
4. Use Windows x64 Node.js 24 and supply any required environment files. Run your project's build or start scripts. Running `npm ci` on the destination replaces the extracted dependencies.

The source archive excludes `.git`, `dist`, `node_modules`, build output, local environment files, npm configuration, key files and previous archives. Environment templates are retained. Inspect archives before sharing them because filename filters cannot detect secrets embedded in code or examples.

The Windows build runs `npm install --include=dev` followed by `npm ci --include=dev` in disposable copies of applicable shared, backend, frontend and root packages. It includes optional dependencies and uses `--install-links` for portable copies. npm workspaces install at the root. Shared libraries are built before their consumers. The tool checks package resolution, Windows command shims, supported native modules and the RAR contents. Large packages with many small files can take several minutes under Wine.

### Terminal commands

```bash
./pack ExampleApp
./pack --code-only ExampleApp
./pack --modules-only ExampleApp
./pack --local ExampleApp
./pack --offline ExampleApp
./pack --all --daily --jobs 3
```

Offline mode uses the local checkout and an existing Windows npm cache. A missing dependency fails the build. For remote builds, configure Git's HTTPS credential helper before starting the service. The tool converts SSH origins to HTTPS for the fetch and supports the GitHub desktop keyring via Git's libsecret helper when installed. Background jobs cannot prompt for credentials.

## Optional daily builds at 02:00

The user services assume a checkout at `~/deploymakerwindows`. If you cloned elsewhere, set `WorkingDirectory` in both installed service files to the absolute checkout path before enabling them. Stop any manually started dashboard first.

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

The timer uses local time. Leave the machine awake, online and signed in with its keyring unlocked for on-time fetches. The persistent timer catches up after a missed run. Check logs with `journalctl --user -u windowspack.service`. To pause the schedule, run `systemctl --user disable --now windowspack.timer`.

- A daily job skips an unchanged dev commit if both previous archives are present at their recorded sizes.
- A new commit with unchanged package declarations reuses the verified Windows dependency RAR. Changes to dependency names, ranges, development dependencies or install settings trigger a fresh install. A lockfile-only edit does not trigger one. Manual builds can always refresh source.
- If a shared library's source changes while its dependency bundle is reused, rebuild and refresh the installed local copies after extraction. Check the build log for the command for supported `sharedFiles` projects.
- Build data stays under `out/`. The dashboard displays the most recent 40 jobs per repository plus active jobs. Retain original RARs while newer builds reference them. Monitor disk space.

## Checks

```bash
python3 -m unittest -v test_pack
python3 verify.py ExampleApp
```

Unit tests use temporary fixtures. The second command extracts the latest paired build into a temporary directory and checks the dependencies with Windows Node.js under Wine. Omit the repository name to verify every configured app.

## Screenshots

Select a screenshot to open it at full size.

<table>
  <tr>
    <th width="80%">Build history</th>
    <th width="20%">Mobile layout</th>
  </tr>
  <tr>
    <td><a href="docs/media/history.png"><img src="docs/media/history.png" alt="All builds shows a frontend install, an unchanged dev branch, and a new build reusing previous modules"></a></td>
    <td><a href="docs/media/mobile.png"><img src="docs/media/mobile.png" alt="Narrow dashboard with stacked archive options and both downloads"></a></td>
  </tr>
</table>

**All builds** shows the current npm step and file count. **Unchanged** links to both previous archives. **Reused modules** means a new source archive is paired with an existing dependency download.

### Dashboard theme

The retro interface has a motion toggle, a stills gallery and a popup cascade that closes with Escape. **Stills + credits** links to the source of each image. The gallery uses third-party imagery including stills from *Serial Experiments Lain*. Credits and links are in [web/wired.js](web/wired.js). All images load locally.
