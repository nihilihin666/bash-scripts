# bash-scripts

Personal Bash utilities for Linux: file and image processing, downloads,
diagnostics, application launchers, and Fedora setup and maintenance.
System and desktop setup scripts encode personal preferences; review their
changes before applying them to another machine.

## Running scripts

Use Bash or execute the scripts directly through their `#!/usr/bin/env bash`
shebang. The `.sh` extension is intentional; do not run them with `sh`.
Some scripts require Bash 4 features, including associative arrays. Linux tools
and package-manager support vary by script; this is not a POSIX shell suite.

Examples assume the current directory is the parent of `bash-scripts`:

```bash
./bash-scripts/image.sh --help
bash ./bash-scripts/image.sh --help
```

Scripts can also be invoked by absolute path from another directory. Default
output paths are anchored under `$HOME`, independently of the repository's
location. Explicit relative input/output arguments are resolved from the working
directory according to each script's interface.

Use each script's `--help` for complete options. Run as your normal user unless
a script requires sudo. Some scripts automatically install dependencies using
elevated privileges; help does not install anything. Only scripts advertising
a dry-run mode support it.

## Script catalog

Paths below are relative to the repository root. Dependencies listed are the
main requirements, not an exhaustive list of Linux utilities.

| Script | Purpose and requirements | Privileges, changes, and output |
| --- | --- | --- |
| [image.sh](image.sh) | Process static JPEG, PNG, and WebP images with ImageMagick and exiv2. Can install dependencies on Ubuntu, Fedora, and Omarchy. | Normal user; installation may need sudo. Results/backups under `$HOME/bash-scripts-output/image/<timestamp>/`. Supports `--inspect`, `--dry-run`, and `--no-install`. |
| [files-to-dash-case.sh](files-to-dash-case.sh) | Rename files, optionally recursively, with lowercase/camel-case conversion. | Normal user with write access. Renames in place, skips existing destinations, and attempts rollback on failure. No persistent undo map. |
| [randomise-filenames.sh](randomise-filenames.sh) | Recursively randomise filenames or restore them with an undo map. | Normal user with write access. Renames in place; saves maps under `$HOME/bash-scripts-output/` by default. |
| [youtube-download.sh](youtube-download.sh) | Download video or MP3 audio using Python, ffmpeg, and yt-dlp. Reuses an existing yt-dlp and uses Omarchy packages or pipx when installation is needed. | Run as normal user; system dependency installation may need sudo. Saves media under `$HOME/bash-scripts-output/youtube-downloaded/`. Optional browser cookies provide authentication. |
| [ssh.sh](ssh.sh) | Enable Omarchy’s session SSH agent or use OpenSSH client tools to load a key on Fedora and other systems. | Normal user. Omarchy requires a new login. Other systems use `$HOME/.ssh/agent.env` and default to `$HOME/.ssh/id_ed25519`. |
| [system-info.sh](system-info.sh) | Collect best-effort Linux diagnostics; can install missing tools through apt, dnf, or Omarchy. | Normal user; installation may need sudo. Console output; `--print-all` writes `$HOME/bash-scripts-output/system-info.txt`. |
| [codex-update.sh](codex-update.sh) | Update Codex through its active Omarchy mise provider or user npm. | Must run without root/sudo. Uses a writable npm prefix, falling back to `$HOME/.local`; reports any PATH changes needed. |
| [scan-local-ips.sh](scan-local-ips.sh) | Find devices that respond to ARP on the local IPv4 network and show this computer’s address. Use `--ports` to check common web development TCP ports, or pass a comma-separated list to override the defaults. Use `--identify-as NEW-NAME` to set this computer’s persistent hostname before scanning. | ARP discovery uses sudo. Installs missing nmap with pacman, dnf, or apt-get. |
| [t3code.sh](t3code.sh) | Install/update and launch an extracted Linux T3 Code AppImage. Can install missing helper tools through apt, dnf, or Omarchy. | Normal user; dependency installation may need sudo. Uses `$HOME/.local/opt/t3code` and `$HOME/.local/bin/t3code`. Network needed for installation/update. |
| [other/dir-tree.sh](other/dir-tree.sh) | Recursively list a directory using find or tree. | Normal user. Console output; `--tree` can install missing tree through apt, dnf, or Omarchy. |
| [other/file-contents.sh](other/file-contents.sh) | Combine text files below a directory, skipping selected generated/binary content. | Normal user. Prints to stdout or writes the explicitly supplied output filename inside the input directory. |
| [test-bash-scripts.sh](test-bash-scripts.sh) | Discover Bash syntax, ShellCheck, and ordinary Python unittest checks recursively. Requires Bash, Python 3, and ShellCheck. | Normal user; terminal results, no installation or persistent report. Runtime exclusions use `.test-runner-ignore` markers. |
| [update-bash-scripts.sh](update-bash-scripts.sh) | Download the latest default-branch version of this repository over public HTTPS. Requires Git and network access. | Normal user; updates this directory, without a GitHub login. Plain folder copies are backed up under `$HOME/bash-scripts-output/repository-backups/` before replacement. |
| [os/dd.sh](os/dd.sh) | Write an ISO to a selected removable/USB whole disk; uses GNU/Linux disk tools. | Real writes require root and destroy target data. `--dry-run` previews without unmounting or writing. |
| [os/maintenance.sh](os/maintenance.sh) | Report disk space, update age, firewall and system health, and clean selected caches on the system drive. | Run as the normal user. Report is the default. `--apply` cleans standard caches, and `--apply-all` adds T3 Code releases and Docker build cache. Fedora package-cache cleanup uses sudo. |
| [other/danger/erase-all-data.sh](other/danger/erase-all-data.sh) | Verified overwrite of eligible native ATA/SATA HDDs, read-only preflight, and optional reports on the selected drive. | Root for inventory, preflight, and erasure. Separate qualification requirements below. |

Fedora-specific scripts:

| Script | Purpose | Privileges and changes |
| --- | --- | --- |
| [os/fedora/fedora-update-all.sh](os/fedora/fedora-update-all.sh) | Update dnf packages, available Flatpak/Snap installations, and firmware through fwupdmgr. | Root for real updates. Requires at least 10% and 10 GB (10 billion bytes) available on `/`. If either minimum is missed, free space on `/` and rerun. Supports `--dry-run`. Use `--skip-reboot-check` to omit package and firmware restart checks. Some firmware updates require a full shutdown and power-on. Ordinary updates never restart the computer. See [interactive one-release upgrades](#fedora-updates-and-major-upgrades) for the separate `--system-upgrade` workflow. |
| [os/fedora/setup/fedora-setup-01-base.sh](os/fedora/setup/fedora-setup-01-base.sh) | Install base packages, third-party repositories, applications, and shell tools. | Run through sudo from your normal account. Modifies system configuration and the invoking user's environment. Supports `--dry-run`. |
| [os/fedora/setup/fedora-setup-02-kde-settings.sh](os/fedora/setup/fedora-setup-02-kde-settings.sh) | Configure Fedora KDE Plasma 6 Wayland preferences, including optional drive automount, window/panel settings and Yakuake installation. | Logged-in desktop user, without sudo. Optional Yakuake installation uses sudo. Supports `--dry-run`. |
| [os/fedora/setup/fedora-setup-02-xfce-settings.sh](os/fedora/setup/fedora-setup-02-xfce-settings.sh) | Configure XFCE preferences, both-Alt keyboard layout switching on X11, and optional panel/background settings. | Logged-in desktop user with sudo available for system changes. Supports `--dry-run`; some keyboard behavior is X11-specific. |
| [os/fedora/setup/fedora-setup-03-dev.sh](os/fedora/setup/fedora-setup-03-dev.sh) | Install Docker, Jujutsu (jj), and development tools, with optional language and GUI tools. | Run through sudo from your normal account. Changes packages, repositories, and development configuration. Supports `--dry-run`. |

Omarchy-specific scripts:

| Script | Purpose | Privileges and changes |
| --- | --- | --- |
| [os/omarchy/omarchy-update-all.sh](os/omarchy/omarchy-update-all.sh) | Run Omarchy's system update, then offer firmware updates. | Normal user. Omarchy handles sudo. Supports `--dry-run`. |
| [os/omarchy/setup/omarchy-setup-01-base.sh](os/omarchy/setup/omarchy-setup-01-base.sh) | Add missing KeePassXC and browsers, offer Restic, set the screensaver to 30 minutes idle and lock to 40 minutes idle, and offer a Plymouth disk-unlock keypad fix. | Normal user with Python 3. Package operations and the optional Limine boot-image rebuild may require sudo. Supports `--dry-run`. |
| [os/omarchy/setup/omarchy-setup-02-dev.sh](os/omarchy/setup/omarchy-setup-02-dev.sh) | Add missing Jujutsu, ShellCheck, and VS Code, check Jujutsu identity, and report existing Omarchy development tools. | Normal user. Omarchy handles package installation privileges. Supports `--dry-run`. |
| [os/omarchy/setup/omarchy-setup-02-dev-railway.sh](os/omarchy/setup/omarchy-setup-02-dev-railway.sh) | Install the Railway cloud CLI and its Codex skill, then print sign-in and project linking instructions. | Normal user. Network needed for installation. Supports `--dry-run` and `--next-steps`. |

## Common examples

Preview all maintenance actions or apply them after reviewing the plan.

```bash
./bash-scripts/os/maintenance.sh --dry-run --apply-all
./bash-scripts/os/maintenance.sh --apply-all
```

The report warns below 10% available space and when the last recorded
successful Fedora or Omarchy package upgrade was more than 72 hours ago. Bash, Python 3,
GNU coreutils, and `findmnt` are required. Individual checks depend on the
installed tools and permissions. Fedora with DNF5 supports package history
and downloaded-package cleanup. Omarchy reports completed full upgrades from
the configured pacman log, reboot markers, and pacman cache sizes. Package
history cannot confirm whether Omarchy migrations or boot checks completed.
Other distros use the portable checks and applicable user-cache cleanup.

Use `--apply` for npm, Go, and Fedora package caches only. Add
`--t3-releases` or `--docker-build-cache` to select either optional action
individually. Go cleanup uses only build-cache flags and skips cache shards
with unexpected contents. Fedora package cleanup skips staged offline updates.
Omarchy's pacman caches are report-only. Its npm and Go checks use system
executables to avoid triggering mise installations during inspection.
T3 Code cleanup requires Python 3.11 and `lsof`. It retains active and
referenced releases plus one older extraction. Docker cleanup only targets
unused build cache older than seven days on a verified local default builder.
`--yes` skips the confirmation prompt and uses noninteractive sudo for
system tasks. Journal and Flatpak information are report-only. The script does not
perform updates, alter firewall rules, run scrubs, or remove personal files.

The default firewall report lists firewalld status and active zones on Fedora,
UFW service status on Omarchy, and listening ports on both. Add
`--firewall-details` to read the firewalld zone rules or verbose UFW status
through terminal sudo. With `--apply` or `--apply-all`, the rule query and
any selected Fedora package-cache cleanup share one sudo invocation. Dry runs
preview the request without invoking sudo.

Image inspection and dry runs never install missing tools. Both report missing
dependencies and exit with an error when those tools are unavailable.

```bash
./bash-scripts/image.sh --inspect "$HOME/Pictures"
./bash-scripts/image.sh --dry-run --max-width 1920 "$HOME/Pictures"
```

Write resized results while keeping source images:

```bash
./bash-scripts/image.sh --no-install --max-width 1920 "$HOME/Pictures"
```

On Omarchy, enable the SSH agent for terminals and desktop apps:

```bash
./bash-scripts/ssh.sh
```

Log out and back in afterward. Omarchy handles key passphrase prompts through the
desktop session. On Omarchy, `--key` is ignored and `--print-env` sends setup
messages to stderr and emits no shell exports.

On Fedora and other systems, load an SSH key and import the agent environment
into the current shell:

```bash
eval "$(./bash-scripts/ssh.sh --print-env)"
```

List a directory or print its combined text-file contents:

```bash
./bash-scripts/other/dir-tree.sh "$HOME/Projects"
./bash-scripts/other/file-contents.sh "$HOME/Projects/example"
```

## Updating this repository

Run as your normal user, without sudo:

```bash
./bash-scripts/update-bash-scripts.sh
```

This example assumes the parent directory of `bash-scripts`. The updater also
works by absolute path from any working directory, and follows the location of
the script rather than assuming the directory is named `bash-scripts`.

Git and network access are required. The updater installs no software. It uses
the fixed public HTTPS source `https://github.com/nihilihin666/bash-scripts.git`;
no GitHub account, login, or SSH key is needed. An existing SSH-based `origin`
is left unchanged. The published default branch is discovered automatically.

- **Git checkout:** downloads and fast-forwards a clean checkout of the default
  branch. Already-current copies report success. Local edits, staged or untracked
  files, local commits, other branches, detached HEAD, and unfinished Git
  operations cause refusal. Ignored files are retained, and collisions with
  published files block replacement. There is no automatic stash, reset, rebase,
  or conflict resolution. Keep your working copy and download a separate fresh
  copy from GitHub if you want updates without resolving local Git changes.
- **Folder copy or extracted ZIP without `.git`:** downloads a fresh checkout
  first, copies the entire old folder to a unique backup under
  `$HOME/bash-scripts-output/repository-backups/backup-*/repository`, then replaces
  the folder. This includes local files absent from the published version; those
  files remain in the backup rather than the updated folder. Future updates use
  the new Git checkout. If your terminal was inside the old folder, use the
  printed `cd` command to enter the replacement before continuing.
  Backups are not deleted automatically. To restore one,
  move the updated folder aside and copy the backup's `repository` directory back
  to the original location.

The parent directory must be writable. An empty `.<folder-name>.update-lock`
directory beside the folder prevents overlapping updater runs. Normal exits and
handled signals remove it; after a forced kill or power loss, remove it with
`rmdir` only after confirming no updater is running. Folder replacement uses a
temporary sibling directory; ordinary failures and handled interruptions attempt
to restore the original folder. If restoration cannot complete, the error prints
the retained recovery path. Keep the reported backup until you have checked the
new copy. A forced kill or power loss can require restoring that backup manually.

## Outputs and recovery

Default persistent results go under `$HOME/bash-scripts-output`, not relative to
the script or working directory. Exceptions include explicitly selected outputs,
in-place operations, application installation/state, and system configuration.

Image processing, both batch renamers, and combined text listings stop before
processing files if directory traversal fails. Check permissions and rerun after
resolving the reported error. Combined listings refuse output symlinks and
require a new filename or an existing regular file whose ownership can be preserved.

- Image runs use `image/<timestamp>/result` and `image/<timestamp>/backup`.
  Unchanged images are not copied. `--overwrite` changes sources after validating
  output and backs them up unless `--no-backup` is supplied. Existing destination
  files are not overwritten. Output and backup directories can be overridden.
- Random filename undo maps are `randomise-filenames-*.map` files. Keep the map
  reported by the script. Restore using
  `./bash-scripts/randomise-filenames.sh --reverse /absolute/path/to/map-file`.
  Restore refuses redirected directories and symlinked paths. If rollback is
  incomplete, keep the map and any hidden staging directories for recovery.
  `--no-manifest` removes the persistent recovery map after a successful rename.
- Dash-case renaming attempts rollback on failure but has no undo command for a
  successful run. Existing names, including dangling symlinks, are skipped.
  Keep a separate backup when original names matter.
- Downloads go below `youtube-downloaded/`; the optional diagnostic report is
  `system-info.txt`. A failed report write exits nonzero and preserves the
  previous report. Review diagnostics and combined text listings before sharing.
  They can contain private paths, identifiers, configuration, or file contents.

For npm updates, `codex-update.sh` checks the active CLI version against the
requested package version. If they differ, check `type -a codex` and put the
reported npm bin directory first on PATH before retrying.

Output directories from earlier versions are not moved automatically. Preserve
needed reports, backups, and undo maps separately.

## Fedora updates and major upgrades

These examples assume a checkout under your home directory. Use the actual path
if you keep it elsewhere. Both modes are for DNF-based Fedora, including KDE.
Fedora Atomic desktops need their own update mechanism.

```bash
sudo bash ~/bash-scripts/os/fedora/fedora-update-all.sh
bash ~/bash-scripts/os/fedora/fedora-update-all.sh --system-upgrade --dry-run
sudo bash ~/bash-scripts/os/fedora/fedora-update-all.sh --system-upgrade
```

**Keep using the first command for regular updates.** It updates DNF packages
including security fixes, then available system and personal Flatpaks, Snaps and
firmware. It never requests a restart. Follow the summary, including any full
shutdown and power-on instructions. `--yes` accepts ordinary updates only.
`--skip-reboot-check` omits both restart checks. Use `--user-flatpak-dir PATH`
for an absolute personal Flatpak path when invoking through sudo.

After a completed run, even one with reported failures, a separate check spends
up to five seconds looking for a new stable release. It contacts
[Fedora's release list](https://fedoraproject.org/releases.json) and uses
[endoflife.date](https://endoflife.date/api/v1/products/fedora/) for release and
support dates. It needs Python 3 and GNU timeout. A lookup failure only adds a
warning on stderr. It leaves the update result and summary intact. The deadline
also covers output from child processes. If the lifecycle data shows a newer
release missing from Fedora's list, the script defers its recommendation and
blocks preparation until the sources agree.

The recommendation starts **42 calendar days after the next release** (UTC).
This waiting period is a preference, never a delay to routine updates or a
stability guarantee. Resolve update failures and restart requirements first.
The advisory checks release eligibility only. It cannot confirm working mirrors.
Both dry-runs are local previews without network access or changes.

### Preparing one release

Use `--system-upgrade` explicitly in a terminal. Only `--dry-run` can accompany
it. Back up important data, close other update tools such as Discover, connect
laptop AC power and allow uninterrupted time for installation. Real upgrades
require root, DNF5 with system-upgrade, offline, check-upgrade, JSON repository
reporting, repoquery and needs-restarting support, Python 3.11+ with
python3-rpm, rpmkeys, GNU timeout, flock and fwupdmgr with JSON device reporting.
Missing or inconclusive safety checks stop the upgrade. Check the named tool
or power source and retry. No dependencies are installed automatically.

1. The script considers only the installed version plus one. It requires a
   verified stable target. Early upgrades, unknown age and an expired
   intermediate release each require separate approval. An expired release
   receives no security fixes and may have lost its mirrors. A further upgrade
   requires another invocation.
2. Before preparation, the script requires both 10% and 10 GB (decimal) free
   on `/` and checks fresh DNF metadata in temporary caches for **both**
   releases. The Fedora base, updates and all enabled third-party repositories
   must supply usable packages for the machine's architecture or `noarch`
   packages. The script checks DNF's release and architecture,
   looks for native Fedora builds in both official repositories and verifies
   the target version of `fedora-release-common` in the base repository.
   It pins the release during the package operations and checks the target
   again after updating the current release. Empty or fully excluded repositories
   block preparation. Check connectivity and repository support if a probe fails.
   The script never disables repositories or rewrites their configuration.
   If a necessary release has lost its repositories,
   seek Fedora recovery guidance or plan a backed-up fresh installation.
3. Confirm preparation to update current DNF packages interactively. If updates
   remain or a reboot or power cycle becomes necessary, complete that work
   and rerun the same command. DNF then reviews and downloads one upgrade.
   Review the transaction and key prompts carefully. Some RPM versions
   record signing keys in the package database. If that database changes
   during download, the script proceeds only when the sole change is adding
   the target Fedora primary key. It checks the key against the installed
   `fedora-gpg-keys` package and verifies both database cookies. Other changes,
   including third-party key additions, stop preparation. Inspect the package
   history and signing keys before proceeding. The script never imports keys
   itself and skips Flatpak, Snap and firmware installation in this mode.
4. Before offering a restart, the script checks DNF's transaction records,
   referenced group and environment files, and each downloaded RPM. It uses
   `rpmkeys` to verify signatures and digests against your system keyring and
   compares package headers with the planned package names, epochs, versions,
   releases and architectures. A damaged, unsigned or untrusted package stops
   the process. Inspect DNF's diagnostics and check your signing keys.
5. Save your work. Confirm the offline restart separately. DNF then shows the
   destination and its own English confirmation. Answer `y` or `n` in the
   terminal. The script forwards approval only after rechecking staged files,
   the RPM database, power and scheduling conflicts. An unfamiliar prompt
   stops the request. Keep other updaters closed and power connected throughout.
   The script lock covers other copies of this script only. DNF offers no
   atomic way to tie the last checks to scheduling, so a change after the
   final check is still possible.
6. Installation runs during restart. After boot, check `cat /etc/fedora-release`,
   test the desktop and important apps and run the ordinary updater again.

### Postponement and recovery

Declining the restart leaves the download staged. Run `--system-upgrade` again
to verify it without a second download. Newer DNF5 state includes an RPM
database cookie that can detect intervening package changes. Ordinary updates
remain available and can invalidate staged work. Older DNF5 such as 5.2.18.0
lacks this cookie. The script checks the database in the same run and warns
before the restart question that postponing may require manual recovery.
A later run refuses to resume that older state. After download, even a new
signing key that changes the database cookie invalidates the verified state.

For an interrupted, stale, scheduled or unidentified transaction, inspect
`sudo dnf offline status`, `/system-update` and `/etc/system-update`. A status
message alone can miss incomplete work. Check `sudo dnf offline log` and, where
supported, `sudo dnf offline log --number=-1` for the last offline attempt.
Review the initiating command, releases and package history with the tool that
prepared it. Resolve conflicts with that tool or seek Fedora support before
retrying. The script never cleans or replaces pending work. Current packages
may already have changed after a failed preparation. A failed reboot request
can leave a scheduled update. Check before restarting. There is no automatic
rollback.

Only for a **verified, still-current matching download**, the manual alternative
`sudo dnf offline reboot` acts on whatever is currently staged and bypasses the
script's safety checks. Avoid it if anything changed or you are unsure.

## Fedora setup sequence

Review the package lists and personal desktop preferences first. Start with
`--dry-run`. To apply setup, use this order:

1. Run `sudo bash ./bash-scripts/os/fedora/setup/fedora-setup-01-base.sh`.
2. In the intended desktop session, run either
   `bash ./bash-scripts/os/fedora/setup/fedora-setup-02-kde-settings.sh` or
   `bash ./bash-scripts/os/fedora/setup/fedora-setup-02-xfce-settings.sh` as your
   normal user.
3. Run `sudo bash ./bash-scripts/os/fedora/setup/fedora-setup-03-dev.sh` if you
   want the development environment.

Base setup edits `~/.bashrc` as the invoking user. It refuses symbolic links,
non-regular files and files owned by another account. Developer setup clears
inherited root XDG and session bus settings for user commands. It checks for
Docker CE and the other required packages before offering to remove conflicts.
If the check fails, the existing packages stay installed.

Some settings require a new login or reboot. Read each script's summary.

The developer setup installs Jujutsu's `jj-cli` package (command: `jj`) while
keeping Git. If `jj` is already on PATH, it keeps that installation. Otherwise,
it uses enabled repositories when `jj-cli` is available there, or enables the
unofficial `aldantanneo/jj-vcs` COPR repository recommended by the
[Jujutsu installation guide](https://docs.jj-vcs.dev/latest/install-and-setup/#fedora-linux).
Package installations receive updates through DNF. Installation failures stop
setup; rerun after resolving the reported package or repository error.
The script does not configure your JJ identity or initialize existing projects.

### Automatic drive mounting on Fedora KDE

From the repository root, preview the plan, then run setup as the intended
user in their Plasma 6 Wayland session. The drive can be switched off throughout.

```bash
bash os/fedora/setup/fedora-setup-02-kde-settings.sh --dry-run
bash os/fedora/setup/fedora-setup-02-kde-settings.sh
```

The last question on every normal run is

> Automatically mount drives at login and when connected, including new USB devices? [Y/n]

**Enter or Yes** enables Plasma's automounter for this user. **No** leaves all
automount settings untouched, including previously enabled ones. Older redirected
answers that end before this question also leave them untouched. Rerunning with
Yes repairs only missing or disabled automount settings. The rest of setup still
reapplies keyboard layouts, Num Lock, screen locking and resume protection, plus
the other preferences you choose. Review those answers on every run.

Log out and back in once. Plasma should then mount eligible volumes that are
already on at sign-in or powered on later, including previously unseen USB media.
KDE decides eligibility and keeps per-device overrides. Other accessible volumes,
including some internal partitions, may also mount. There is no guaranteed
mount path, pre-login access, automatic unlocking, write access or repair of
unhealthy filesystems. Connect only media you trust.

Setup uses `kreadconfig6`, `kwriteconfig6`, Python 3, `rpm`, `busctl` and the
`device_automounter` plugin from Fedora's `plasma-desktop`. It checks four
`[General]` preferences and KDED's autoload setting after desktop setup succeeds.
It never starts or restarts the module. An already running module may reread
settings when a drive appears. The summary verifies configuration only.
Missing support or unsafe files cause a warning. A failed automount change
leaves the completed desktop setup in place.

#### Recovering automount preferences

For changes, look under the printed backup directory in `automount/`, normally
`~/.local/state/fedora-setup/kde-backups/<timestamp>-<pid>/automount/` under
the user's XDG state directory. Keep this directory private. It contains
`before.json`, `changes.log` and a snapshot of `kded_device_automounterrc` if
the file existed. Setup attempts targeted recovery on failure, INT or TERM.
Incomplete recovery returns a nonzero exit status. Power loss or SIGKILL can
leave pending changes.

1. In the same user session, compare the log and `before.json` with the current
   settings. A `pending` request may have succeeded even without a `verified`
   line. Skip recovered changes and preserve later edits. Never copy the
   snapshot over the live file, which may contain newer device history.
2. If the log shows a pending `device_automounter` change, check with
   `busctl --user --timeout=10s call org.kde.kded6 /kded org.kde.kded6 isModuleAutoloaded s device_automounter`.
   If setup enabled it and `effective.device_automounter` was false, restore with
   `busctl --user --timeout=10s call org.kde.kded6 /kded org.kde.kded6 setModuleAutoloading sb device_automounter false`
   and repeat the check.
3. Review only pending keys in reverse order. Set
   `file="${XDG_CONFIG_HOME:-$HOME/.config}/kded_device_automounterrc"` and set
   `key` to the exact logged name, for example `key=AutomountEnabled`.
   Inspect `[General]` in that file. If the local value is still the `true`
   written by setup, restore its previous spelling from `local` in the JSON
   with `kwriteconfig6 --file kded_device_automounterrc --group General --key "$key" -- false`
   (replace `false` with the recorded value). For `null`, remove only that
   local key with `kwriteconfig6 --file "$file" --group General --key "$key" --delete`
   to resume inheritance. Leave unrelated entries and device groups alone.
4. Recheck the local entries and effective values with
   `kreadconfig6 --file kded_device_automounterrc --group General --key "$key" --default false`.
   Stop if ownership, policy or conflicting edits make the result uncertain.
   Log out and back in after recovery.

## Omarchy updates

Run `./os/omarchy/omarchy-update-all.sh` as your normal user. It runs
`omarchy update -y` with Omarchy's unattended prompts setting, so the system
update finishes without prompting to reboot. After a successful update, it
asks before checking for and installing firmware updates. Follow any restart
instructions from Omarchy or the firmware updater. Use `--dry-run` to preview
both steps without running them.

## Omarchy setup

After a fresh install, update through Omarchy first. Preview and run the base
script as your normal user. Run the independent dev script when you want the
development tools. Examples below are from the repository root.

```bash
./os/omarchy/setup/omarchy-setup-01-base.sh --dry-run
./os/omarchy/setup/omarchy-setup-01-base.sh
./os/omarchy/setup/omarchy-setup-02-dev.sh --dry-run
./os/omarchy/setup/omarchy-setup-02-dev.sh
```

The base script installs GIMP, Krita, Geany, smartmontools, and Midnight
Commander (`mc`) if missing. It offers Kdenlive for video editing, qBittorrent,
Signal Desktop, and Blender, all defaulting to No. Blender comes from the Arch
repositories. Setup checks `blender --version` and runs background Python with
factory settings to verify `bpy`, including when Blender is already installed.
It also offers Gwenview, with a
separate prompt to make it the default for JPEG, PNG, WebP, and GIF. You can
change those defaults again through your file manager's Open With menu.

The base script adds a fallback to `~/.bashrc` so new Bash sessions skip commands
that start with a space when saving history. Other `HISTCONTROL` options are preserved.

The base script offers an optional **Super+W** starting-windows launcher.
It waits for Helium before launching ChatGPT, then rechecks workspace placement
for late windows. Application stderr goes to `$XDG_RUNTIME_DIR/omarchy-starting-windows.log`
until the next run (fallback directory `${XDG_STATE_HOME:-$HOME/.local/state}`).
It opens or moves Kitty to workspace 4 and leaves the **Super+Backtick**
console available for Codex. It reuses open app windows and collects other
windows on the first free unassigned workspace. **Super+Q** remains the
close-window shortcut. Edit
`starting_window_apps` in the base script to change the layout, then rerun
setup and answer Yes to update the installed launcher. Answering No skips
installation or updates. To remove the shortcut override, remove the managed
starting windows block from `~/.config/hypr/bindings.lua`.

The base script disables Caps Lock in Hyprland, including Shift + Caps Lock
Compose, and keeps Left Alt + Right Alt available for switching layouts.
It preserves your layout list. To undo the change, remove the marked block
from `input.lua` or restore the backup printed by setup.

The base script also enables click-to-focus for tiled and floating windows in
Hyprland. Moving the pointer over another window leaves the current window
focused. To restore Omarchy’s
default focus behavior, remove the line marked `bash-scripts: click-to-focus`
from `input.lua`.

The base script installs Micro if missing and sets it as the default editor
for the Omarchy launcher without a prompt. To undo the change, select another
editor in Omarchy or restore the editor state backup printed by the script.
The setup also adds a user-local **Micro (Omarchy)** launcher for Markdown and
plain text and makes it the default for Markdown double-clicks. To restore the
previous Markdown handler, run `xdg-mime default <previous-desktop-id> text/markdown`
using the ID printed by setup, or choose another default in your file manager.

The base script skips installed native packages. After browser installation, it
offers once to make native Helium the default browser and defaults to No. It
skips the prompt when Helium is already the default or the prompt was answered.
Remove `${XDG_STATE_HOME:-$HOME/.local/state}/bash-scripts/helium-default-answered`
to show the prompt again when another browser is the default. If only a Flatpak copy is
detected, it asks before installing a native copy alongside it. Restic and
OpenRGB (for lighting on supported RGB devices) are offered if missing and default to No.
Dolphin and Double Commander (Qt 6) are also offered separately and default to No.
After those prompts, choose Nautilus, Dolphin, or Double Commander as your
default file manager, or press Enter to skip. The choice sets the folder MIME
default for your user and makes Super + Shift + F open your home folder with
that default. The script backs up an existing `bindings.lua` before editing it
and prints the backup path. To undo the change, restore that backup (or remove
the added binding), then select your previous folder default with `xdg-mime`.
The script backs up `~/.config/omarchy/shell.json` next to the file
before setting `idle.screensaver` to 1800 seconds and `idle.lock` to 2400
seconds. Both timers count from the last activity. A missing config is
initialized from the packaged defaults. To undo the change, restore the backup
printed by the script or edit the timings in Omarchy's shell config.
If Stay Awake is active, the script reports it. Run
`omarchy toggle idle allow-idle` when you want the idle lock to take effect.

For browser integration, use native builds and enable Browser Integration in
KeePassXC. Select Firefox and Brave there, install the official KeePassXC-Browser
extension in each profile, then connect it to your unlocked database.

- **LibreWolf:** If it does not connect, check its Firefox-format manifest
  location. KeePassXC documents `~/.librewolf/native-messaging-hosts` and
  `$XDG_CONFIG_HOME/librewolf/native-messaging-hosts` for newer versions.
- **Helium:** Its upstream tracker reports
  `${XDG_CONFIG_HOME:-$HOME/.config}/net.imput.helium/NativeMessagingHosts`
  as a custom Chromium-format manifest location.
- **Zen:** Start with KeePassXC's Firefox integration and the native Zen
  package. If connection fails, check the installed build's manifest lookup
  before adding a custom location.

See the [KeePassXC troubleshooting guide](https://github.com/keepassxreboot/keepassxc-browser/wiki/Troubleshooting-guide)
and [Helium integration report](https://github.com/imputnet/helium/issues/2952).

After installing browsers, the base script enables a systemd watch that removes Omarchy's generated
`color.json` theme policies for Chromium and browsers that share its policy
directory, including Helium, as well as Brave, Chrome, and Edge. This step may
use sudo. Other policy files and customized `color.json` files are preserved.
The cleanup runs immediately, at boot, and when Omarchy rewrites those files.
Fully quit and reopen an affected browser if it still shows a managed theme.
To turn the cleanup off, run
`sudo systemctl disable --now bash-scripts-browser-theme-policy.path bash-scripts-browser-theme-policy.service`.
A subsequent Omarchy theme change can then restore browser color sync.

The base script also offers to make the numeric keypad enter digits at the
Plymouth disk-unlock prompt even with Num Lock off. The prompt defaults to No.
If accepted, the script backs up `/etc/vconsole.conf`, adds `numpad:mac` to
`XKBOPTIONS`, and rebuilds the Limine boot image with sudo. It skips an
existing keypad option. The change takes effect on the next boot. It applies
to Plymouth disk unlock, and the Num Lock LED can still be off.

If the rebuild fails, the script restores the original file and attempts a
recovery rebuild. Resolve any reported recovery failure before rebooting.
To undo a successful change, restore the backup printed by the script to
`/etc/vconsole.conf` with sudo and run `sudo limine-mkinitcpio` again.

The dev script checks for Jujutsu identity outside the current repository.
If needed, set it with `jj config set --user user.name "Your Name"` and
`jj config set --user user.email "you@example.com"`. Omarchy continues to
manage Docker, Compose, and mise-provided tools such as Codex and GitHub CLI.
When Docker is installed, the dev script offers to enable access without sudo
through Omarchy's confirmation prompt. Accepting adds your user to the
`docker` group, which grants root-equivalent access. Reboot after setup and
run `docker info` to verify access. To revoke access, use
`omarchy remove security sudoless docker` and reboot.

The dev script also offers game development tools. Answer Yes to choose
standard Godot (GDScript), Vulkan diagnostics (`vulkan-tools`), and a single
bundle of Blender, FFmpeg, Audacity, MangoHud, RenderDoc, Git LFS, and GIMP
independently. Each prompt defaults to No. Setup skips prompts for installed
groups and installs only missing packages. It checks `godot --version` and
the other tools on PATH. It skips installs that would pull in GPU drivers.

`vulkaninfo --summary` warnings include diagnostic output if Vulkan fails,
no integrated or discrete GPU is detected, or a software renderer is listed.
Hardware and software devices can coexist. These warnings do not fail setup.

### Optional Railway setup

Run this independently of the dev script as your normal Omarchy user.

```bash
./os/omarchy/setup/omarchy-setup-02-dev-railway.sh --dry-run
./os/omarchy/setup/omarchy-setup-02-dev-railway.sh
```

To print the follow-up instructions at any time without checking or installing anything, run
`./os/omarchy/setup/omarchy-setup-02-dev-railway.sh --next-steps`.

The preview runs without downloads, changes or invoking Railway. Setup reuses
a compatible CLI or runs the [official installer](https://railway.com/install.sh)
with curl and tar. It defaults to `~/.railway/bin`, respects `RAILWAY_BIN_DIR`
and `RAILWAY_HOME`, and may update your shell startup file for PATH. Avoid
`pacman -S railway` on Arch Linux. That package is a train timetable app.
If another executable conflicts, fix PATH first. If the CLI lacks skills
support, update it through its original installer and rerun setup.

Setup runs `railway skills install --agent codex` if needed and checks
`~/.codex/skills/use-railway/SKILL.md`. If this fails, inspect the skill
directory for local changes and rerun setup. Restart Codex and check for
`use-railway` in the skills list.

Open a new terminal and run `railway --version`. Sign in with `railway login`
or use `railway login --browserless` without a browser. Check your account
with `railway whoami` and accessible projects with `railway list`.

To link an existing project, run `railway link` from its directory. Choose
the workspace, project and environment. At `? Select a service (optional) <esc to skip>`,
**press Esc to skip (preferred)**. Run `railway status` to verify the link.

For optional SSH access, `--next-steps` shows how to register your public key.
If Railway reports `Key not found`, retry without `--key` and its path, keeping
the same `--name`. Run `railway ssh keys list` and check for the name you
chose. Setup only prints these commands.

## T3 Code launcher

Run `./bash-scripts/t3code.sh --bg` to install if needed and launch T3 Code.
Use `--update` to download the latest release. Running the repository script
refreshes its installed copy at `$HOME/.local/opt/t3code/launcher.sh`.
The `$HOME/.local/bin/t3code` command points to this copy, so moving the
repository does not break it. Ensure `$HOME/.local/bin` is on PATH.

The launcher maintains `t3code-launcher.desktop` under
`$HOME/.local/share/applications`. It restores URL-handler registration after
successful startup or forwarding to an existing instance, because T3 Code can
register its own generated entry during startup. An explicitly selected unrelated
handler is preserved. Application state and extracted releases remain outside
the repository.

If an updated release fails to start, the launcher restores the previous
AppImage and extracted release when available. The next ordinary launch uses
that restored version. The Chromium sandbox fallback requires explicit
`--allow-no-sandbox`. Use `--recover` only when needed. It stops your T3 Code
processes identified by their executable paths.

## Destructive disk operations

`os/dd.sh` overwrites the selected whole USB disk. Check its displayed identity
and plan before confirming. `--dry-run` previews its choices. The script stops
when it cannot verify swap, mounts, or the backing disks for the root filesystem
and ISO. Resolve the reported discovery error before trying again.

`other/danger/erase-all-data.sh` can permanently destroy drive data. Automatic
overwrite is restricted to eligible native ATA/SATA HDDs with resolved identity,
usage, and boot/system protection. USB HDDs, SSD/NVMe hardware erasure, and
unresolved boot/live-image layouts do not have qualified automatic backends.
Use `sudo bash other/danger/erase-all-data.sh --preflight` from the repository root
to see session blockers, per-drive erase eligibility, and potential report
destinations. It may wake sleeping drives. Use `--check` for inventory and
protection discovery alone.

After an inspection refusal or a failure before any possible overwrite, the
script can offer to save on a clean supported filesystem on the selected drive.
Type `SAVE` after reviewing the displayed destination. `SAVE OK` prints the
filename and partition after read-back and cleanup. `SAVE FAILED` gives the
failed step and reason, and prints the full report again. `SAVE UNAVAILABLE`
explains when the target cannot be written safely, including after a possible
overwrite. Saving a report does not change the erase result. NTFS saving
requires an `ntfsinfo` version that supplies verifiable journal status.

Read its help, [review notes](other/danger/tests/REVIEW-NOTES.txt), and
[release checklist](other/danger/tests/RELEASE-CHECKLIST.txt).

**Erasure runtime and physical qualification remain pending.** Passing ordinary
tests, syntax checks, or lint does not qualify it for a real batch. Its runtime
suites must run only on the separate disposable machine/VM required by the
checklist, never on the working computer or a VM hosted on it. Physical
qualification requires a separate test machine and sacrificial drives.

## Development and validation

Run the automatic test runner as your normal user:

```bash
./bash-scripts/test-bash-scripts.sh
```

This example assumes the parent directory of `bash-scripts`; an absolute path
works from any working directory. The runner locates the repository from its own
path, checks every `.sh` file with `bash -n` and ShellCheck, and runs ordinary
Python unittest files named `test_*.py` in every discovered directory. Add new
test files using that naming convention; no directory list needs updating.
Each directory runs in a separate Python process, and nested suites run once.
Python caches are disabled. Requires Bash, Python 3, and ShellCheck; missing tools
produce an error without installing anything.

A `.test-runner-ignore` file excludes its directory and all descendants from
runtime test discovery. Bash static checks still apply there. The erasure runtime
test directory carries this marker. Keep tests requiring a separate machine or
special setup in marked subtrees. The runner does not follow symlinks or traverse
Git metadata, Python caches, or virtual environments containing `pyvenv.cfg`.

The runner continues after ordinary failures, prints a summary, and exits with
status 1 if a check fails, no suites are found, or a discovered test directory
runs zero tests. Usage, missing-tool, and discovery errors return 2. Expected test skips do not cause failure. Results go
to the terminal; no persistent report is written.

For individual checks, run these commands from the repository root. Bash and
ShellCheck perform static checks without running script operations:

```bash
find . -type f -name '*.sh' -print0 |
  while IFS= read -r -d '' script; do
    bash -n "$script" || exit
  done

find . -type f -name '*.sh' -print0 | xargs -0 shellcheck
```

The ordinary tests use Python's standard-library unittest, temporary files, and
mocked external operations:

```bash
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s os/fedora/tests -v
python3 -m unittest discover -s os/fedora/setup/tests -v
```

When invoking unittest directly, run all three explicitly; root discovery does
not cover every directory.

The root suite includes disposable-file rename/restore and rollback tests,
image validation/replacement tests, and mocked disk-write, launcher, SSH-agent,
npm updater, and combined-file-output regressions. These do not install software,
launch applications, or write to real devices. The npm root-refusal case skips
when tests run as a normal user; do not elevate the suite just to run that case.
Disk tests cover mocked orchestration and selected refusal paths, not actual
block-device discovery, full storage topology, or hardware qualification.

The root CLI suite invokes `--help` and `-h` for every `.sh` script, including
the erasure script. Help must remain side-effect-free. Do not include the
separate erasure runtime suites in ordinary local testing.

See [AGENTS.md](AGENTS.md) for editing rules and
[other/danger/AGENTS.md](other/danger/AGENTS.md) for erasure-specific constraints.
