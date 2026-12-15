# YellowDog Commander

<!--ts-->
   * [Overview](#overview)
   * [Installation](#installation)
   * [Running](#running)
      * [Launch Details](#launch-details)
   * [How It Works](#how-it-works)
      * [Command Details](#command-details)
   * [Objects and the Data Client](#objects-and-the-data-client)
      * [Data Client Details](#data-client-details)
   * [Quitting](#quitting)
   * [Naming and Matching Assumptions](#naming-and-matching-assumptions)
      * [Matching by Name](#matching-by-name)
      * [Matching Pitfalls](#matching-pitfalls)
      * [Object Naming and Matching](#object-naming-and-matching)
         * [Object Path Details](#object-path-details)
   * [File Dialogs](#file-dialogs)
      * [File Dialog Details](#file-dialog-details)
   * [Selecting a Configuration (Panel 1)](#selecting-a-configuration-panel-1)
   * [Submitting and Managing Work (Panel 2)](#submitting-and-managing-work-panel-2)
      * [Adding to a Work Requirement](#adding-to-a-work-requirement)
         * [Add To Details](#add-to-details)
      * [Resubmitting Tasks](#resubmitting-tasks)
         * [Resubmit Details](#resubmit-details)
      * [Following a Work Requirement](#following-a-work-requirement)
         * [Follow Details](#follow-details)
   * [Provisioning and Managing Compute (Panel 3)](#provisioning-and-managing-compute-panel-3)
      * [Resizing a Worker Pool](#resizing-a-worker-pool)
         * [Resize Details](#resize-details)
   * [Collecting and Managing Results (Panel 4)](#collecting-and-managing-results-panel-4)
      * [Dry Runs and the Selection Dialogs](#dry-runs-and-the-selection-dialogs)
      * [Results Details](#results-details)
   * [Namespace, Tag, and Name Overrides](#namespace-tag-and-name-overrides)
      * [How the Placeholders Are Read](#how-the-placeholders-are-read)
   * [Variables](#variables)
   * [Properties](#properties)
      * [Properties Details](#properties-details)
   * [Quoting](#quoting)
   * [Utility Actions](#utility-actions)
      * [Utility Action Details](#utility-action-details)
   * [Running Arbitrary Commands](#running-arbitrary-commands)
      * [How Typed Commands Are Run](#how-typed-commands-are-run)
   * [Exploring Usage](#exploring-usage)
      * [Running the Explorer on Its Own](#running-the-explorer-on-its-own)
      * [Usage Explorer Details](#usage-explorer-details)
         * [The PDF Report](#the-pdf-report)
   * [The Command Output](#the-command-output)
      * [Reading the Output](#reading-the-output)
         * [Reading Details](#reading-details)
      * [Moving Around](#moving-around)
      * [Filtering the Command Output](#filtering-the-command-output)
         * [Filtering by Process](#filtering-by-process)
         * [Filtering by Text](#filtering-by-text)
         * [Copying and Saving Filtered Output](#copying-and-saving-filtered-output)
      * [Acting on IDs in the Output](#acting-on-ids-in-the-output)
         * [ID Action Details](#id-action-details)
      * [Stopping a Command](#stopping-a-command)
         * [Stop Details](#stop-details)
      * [Sending Input to a Running Command](#sending-input-to-a-running-command)
   * [A Note on Confirmations](#a-note-on-confirmations)
      * [Choosers and Other Dialogs](#choosers-and-other-dialogs)
      * [Confirmation Details](#confirmation-details)
   * [Troubleshooting](#troubleshooting)

<!-- Created by https://github.com/ekalinin/github-markdown-toc -->
<!-- Added by: pwt, at: Mon Dec  7 09:55:58 GMT 2026 -->

<!--te-->

## Overview

YellowDog Commander is a cross-platform desktop GUI for driving the YellowDog CLI. It runs on macOS, Windows and Linux, adopting the native look and feel of each platform, and works by running `yd` commands on your behalf and showing their output in a command-output window.

Its object actions — downloading, deleting and listing the objects your Tasks write — use the CLI's **data client**, the rclone-backed `yd data download` and `yd data delete`, so they work with whatever storage the configuration's `[dataClient]` section names; see [Objects and the Data Client](#objects-and-the-data-client).

Commander is supported on a best-effort basis: report a problem with it through the same channel as one with the CLI, with the output window's contents if you can (**Save Command Output** writes them to a file). The commands it runs are the CLI's own, and are fully supported.

![YellowDog Commander on macOS, with the configuration file open in a window of its own](screenshots/screenshot_macos.png)

## Installation

Commander requires the optional `commander` extra (it pulls in PyQt6):

```commandline
uv tool install "yellowdog-cli[commander]"
```

In a virtual environment, install it with `uv pip install -U "yellowdog-cli[commander]"` or `pip install -U "yellowdog-cli[commander]"` instead (see [Installation](../../docs/installation.md)).

## Running

Start Commander with the configuration file your `yd` commands use:

```commandline
yd commander config.toml
```

The configuration file can be given as the first argument, as here, or with `-c`/`--config`, as it is to the `yd` commands. It is optional: without one, Commander selects the configuration file you last used, or starts with none selected (see [How It Works](#how-it-works)).

Commander's fields and file selections can be filled in from the command line too, using the same option names as the `yd` commands. This opens Commander with the Tag field set to `render-test`, a variable defined, and a Work Requirement definition selected:

```commandline
yd commander config.toml -t render-test -v frames=120 -r render.json
```

| Option | Fills |
|---|---|
| `-n`, `--namespace <namespace>` | The **Namespace** field |
| `-t`, `--tag <tag>` | The **Tag** field |
| `--name <glob>` | The **Name** field |
| `-P`, `--path <object-path>` | The **Path** field |
| `-v`, `--variable <name=value>` | The **Variables** field; repeat it for each variable |
| `--property <section.key=value>` | The **Properties** field; repeat it for each property. A value containing spaces is quoted for you |
| `-r`, `--work-requirement <file>` | The selected Work Requirement definition, as if chosen with **Select Work Requirement JSON** |
| `-p`, `--worker-pool <file>` | The selected Worker Pool definition, as if chosen with **Select Worker Pool JSON** |

Pass `--usage-explorer` to open only the Usage Explorer (see [Running the Explorer on Its Own](#running-the-explorer-on-its-own)). Pass `-y`/`--yes` to run the session without confirmation dialogs (see [A Note on Confirmations](#a-note-on-confirmations)), and `--reset-appearance` to open with the window's default size and place, Dark Mode following your system, and the default output text size, forgetting what was remembered of them.

### Launch Details

**Starting values only.** The launch options only set where Commander starts. Once the window is open, the values are ordinary field contents, which you can edit or clear, and a definition file can be deselected with **Deselect...** as usual.

**Relative paths.** A relative definition file path is taken from the directory you launched Commander in, as the shell would take it. It is not taken from the configuration file's directory.

**Values refused at launch.** Values Commander could not hold as given are refused at launch:

- a configuration file or definition file that does not exist, so a missing configuration file fails the launch rather than starting Commander without it
- a variable not of the form `name=value`, or one containing whitespace: the field is split on whitespace when a command is built, so `title=my run` would become two tokens
- a property not of the form `section.key=value`, or one containing both kinds of quote as well as a space
- for the other fields, an empty value or one containing a tab or newline

**What `--yes` skips.** `-y`/`--yes` disables, for the session, the destructive-action confirmation dialogs, the download chooser, and the **Add to…** chooser where there is only one choice.

**What Commander remembers.** Commander remembers its window and the configuration file you last selected:

- **Size and place.** Commander opens at the size and place it was last closed at, with the Command Output text at the size you last left it.
- **Dark Mode.** It opens in Dark Mode if you last turned it on (until you choose, it follows your system's appearance).
- **The configuration file.** Started without a configuration file, it selects the one the CLI reads by default: `config.toml` in the directory you launched it in, else your own user configuration file, as the [Usage Explorer run on its own](#running-the-explorer-on-its-own) does. Failing both, it selects the one last selected, if it still exists. **Deselect...** on the configuration file forgets it.
- **Forgetting.** `--reset-appearance` at launch, or Cmd+Shift+0 (Ctrl+Shift+0 on Windows and Linux) in the window, forgets the size and place, Dark Mode and text size, but not the configuration file.

**Several windows.** Multiple instances of Commander can run simultaneously.

**The deprecated name.** `yd-commander`, the command's deprecated name, also works, with a warning that it is deprecated.

## How It Works

Commander does not talk to the YellowDog platform directly. Every action runs one of the `yd` commands for you and streams its output into the **Command Output** window.

The full command line for every operation is echoed to the Command Output window before it runs, prefixed with `Executing:`, so you can always see exactly which `yd` command and arguments were used.

Hover over any button, checkbox or field for a one-line description of what it does; the sections below give the detail.

### Command Details

**Where commands run.** Each command runs in the directory containing the selected configuration file, or in the launch directory if none is selected.

**Which CLI runs.** Each command runs as a subprocess under the same Python as Commander itself. So it is always this installation's CLI that runs, whatever your `PATH` holds or however Commander was started.

**Several at once.** Commands run asynchronously, so you can start several at once. Their output is interleaved as it arrives (see [Filtering the Command Output](#filtering-the-command-output)).

**Without a configuration file.** If no configuration file is selected, Commander runs the `yd` commands with `--no-config`. They take their settings from environment variables (`YD_KEY`, `YD_SECRET`, `YD_NAMESPACE`, `YD_TAG`, `YD_URL`) together with the Namespace, Tag, and Variables fields described below. Results and downloads are written under the launch directory.

**No hidden `config.toml`.** Because `--no-config` is passed explicitly, a `config.toml` in the launch directory is ignored while nothing is selected. One found at launch is selected, and shown at the top of the window, rather than used unseen.

**Default placeholders.** With no configuration file selected and nothing set in the environment either, the Namespace, Tag, and Path placeholders show the CLI's defaults: namespace `default`, your user name as the tag, and a Path of `<user name>*`. A failure to resolve them is reported in the Command Output window, whether or not a configuration file is selected.

## Objects and the Data Client

The object actions in panel 4 — **Download Matching Objects**, **Delete Matching Objects**, and the listings their dialogs are built from — are carried out by the CLI's data client: `yd data download` and `yd data delete`, which move and remove objects with [rclone](https://rclone.org/). To use them, name the remote storage in the configuration file's `[dataClient]` section:

```toml
[dataClient]
    remote = "s3-results"
    bucket = "acme-render-output"
```

The `remote` is an rclone remote name, or an inline connection string. The rclone binary is downloaded automatically the first time it is needed.

With that in place, the default Path, `<tag>*`, matches the results your Work Requirements wrote under the current namespace and tag, and **Download Matching Objects** fetches them into a `results` directory beside the configuration file.

### Data Client Details

**The same commands as the CLI's.** The data client commands are fully supported, and are the same commands you would run by hand; see [the CLI's documentation of the data client](https://github.com/yellowdog/yellowdog-cli/blob/main/docs/data-client.md) for everything they accept.

**Where they act.** They act on the remote storage the data client is configured for: the `remote`, `bucket` and `prefix` in the configuration file's `[dataClient]` section, or the `YD_DATA_CLIENT_*` environment variables. They do not act on anything held by the YellowDog platform itself, and they need no YellowDog credentials.

**The Path field.** The **Path** field is relative to the data client's `prefix`, which is `{{namespace}}/{{tag}}` by default. That is why the default Path matches the current namespace and tag's results; see [Object Naming and Matching](#object-naming-and-matching).

**Where downloads go.** Downloads go to a `results` directory beside the configuration file, or in the launch directory if none is selected. **Browse Results Directory** opens it.

**Changing the storage for a session.** The **Properties** field reaches the data client too. So `dataClient.remote=...`, `dataClient.bucket=...` or `dataClient.prefix=...` changes where these actions look, for this session only.

## Quitting

Quitting with commands still running asks first, listing the commands that would be stopped, with **Cancel** as the default — stopping a submission part-way is usually worse than waiting for it.

Choosing **Quit and Stop** signals each command to finish, and forces it to stop if it doesn't. Work already accepted by the YellowDog platform continues there regardless, since stopping the CLI command does not cancel it. Launching with `-y`/`--yes` suppresses the question and quits immediately.

Commander only asks about commands you started from the buttons or the command field, not about the short-lived `yd variables` invocations it makes internally to read your configuration.

## Naming and Matching Assumptions

Commander's bulk management actions — cancelling Work Requirements, terminating Compute Requirements, shutting down Worker Pools, and downloading or deleting objects — do not act on a specific entity you name. Instead they select every entity that matches the current **namespace** and **tag**. This relies on the CLI's default naming convention, in which the tag is embedded in the names, tags, and object paths of the entities you create.

That convention holds automatically when you submit or provision without overriding names, because the CLI derives them from the tag:

- A Work Requirement is named `<tag>-<timestamp>` and tagged with the tag.
- A Compute Requirement is tagged with the tag.
- A Worker Pool's name incorporates the tag.
- Results are written to an object path beginning with the tag.

The default namespace is `default` and the default tag is your username. Both can be overridden in the configuration file, by the Namespace and Tag fields, or by environment variables.

Given that convention, the management actions match as follows:

- **Cancel Work Requirements** (`yd workrequirement cancel`) — Work Requirements in the namespace whose tag contains the current tag.
- **Terminate Compute Requirements** (`yd computerequirement terminate`) — Compute Requirements in the namespace whose tag contains the current tag.
- **Shutdown Worker Pools** (`yd workerpool shutdown`) — Worker Pools in the namespace whose name contains the current tag.
- **Download / Delete Matching Objects** (`yd data download` / `yd data delete`) — objects whose path matches the **Path** field, defaulting to `<tag>*` (objects whose path begins with the current tag).

Use the confirmation dialog's listing of affected items to check exactly what will be acted on before you proceed. You can untick anything in that listing you want left alone.

### Matching by Name

When the default convention does not fit, because you have named entities your own way, the **Name** field is the escape hatch. Enter a glob pattern (`*`, `?`, `[…]`), such as `render-*`, and Cancel Work Requirements (with or without Abort Tasks), Shutdown Worker Pools, and Terminate Compute Requirements select entities whose **name** matches that pattern within the namespace, instead of matching by tag.

A value without wildcards matches the name exactly, so use `*` for partial matches. The confirmation dialog still lists exactly what the pattern matched before anything is acted on, and you can untick individual matches there, so the pattern only has to get you close.

### Matching Pitfalls

Matching by tag is by substring or prefix, not exact equality, which has two consequences:

- If you override an entity's name, tag, or object path so that it no longer contains the tag, these actions will not find it.
- A tag that is a substring of another (for example `test` also matches `test2`) will match more entities than you intend.

Set the Namespace, Tag, and Path fields deliberately, and read the confirmation dialog's listing before confirming.

### Object Naming and Matching

The **Path** field is the equivalent escape hatch for the object actions, and is more capable than its default suggests. Its value is passed straight through as the remote path argument to `yd data download` / `yd data delete`, so anything those commands accept can be typed into it. There are four ways to widen or narrow the reach of a download or deletion:

- **Wildcards** (`*`, `?`, `[…]`) in the last part of the path, matching files and directories: `render-test-2610*` for one month's runs, or `*` for everything under the prefix. The matched names are listed before anything is downloaded or deleted.
- **A specific file or subdirectory**, with `/` separators: `render-test-261027-1045001-4f/taskoutput.txt` retrieves a single object rather than a whole tree.
- **Variable substitution** with `{{...}}`: the built-in variables (`{{namespace}}`, `{{tag}}`, `{{username}}`, `{{date}}`) and any variable set in the Variables field or the configuration file. No quoting is needed, unlike on the command line: Commander passes the field's contents to the command directly, with no shell in between to expand or mangle them.
- **An absolute rclone path**, beginning with the configured remote's name and a colon, such as `s3-results:acme-archive/2025/`. It is used verbatim and bypasses the configured bucket and prefix entirely.

#### Object Path Details

**Why `<tag>*` finds your results.** Paths are interpreted relative to the `prefix` configured in the `[dataClient]` section of the configuration file (`{{namespace}}/{{tag}}` by default). The default `<tag>*` matches the per-Work-Requirement directories written beneath that prefix, named `<tag>-<timestamp>`. The placeholder text shows the default that will be used if you leave the field blank.

**When no tag could be discovered.** The default is built from the discovered tag. So when no tag could be discovered, because the configuration could not be read, Download Matching Objects and Delete Matching Objects refuse an empty Path field and say so, rather than acting on a guess at what you meant. With nothing configured at all, the tag is the CLI's default, your user name, as the placeholder shows.

**Reaching outside the namespace and tag.** An absolute rclone path reaches anywhere the data store profile has access to, including objects that have nothing to do with the current namespace and tag. A path that escapes the configured prefix also escapes the namespace and tag scoping that otherwise limits what these actions can reach, as does a broad wildcard such as `*`. Take particular care with both.

**Deletion is recursive.** Delete Matching Objects deletes recursively, so a matched directory goes with everything inside it. The confirmation dialog always lists the objects and top-level directories it matched first, and you can untick anything you want to keep, so read it before confirming. A ticked directory is deleted with everything inside it, since the listing shows top-level matches only.

## File Dialogs

The file dialogs — choosing a configuration or definition file, and the two directory-viewing buttons — are Qt's own dialogs rather than the platform's. Each carries a preview pane down the right-hand side: highlight a file to see its name, size and kind, together with a thumbnail if it is an image or its first lines if it is text.

The three selectors accept with a **Select** button rather than Qt's **Open**: they nominate a file for a later command to read, and nothing is opened by pressing it. The two directory-browsing dialogs do say **Open**, because there they really do open the chosen file in the default application for its type.

The two directory-browsing dialogs leave the main window usable while they are open, and stay open as you open files from them, so you can open one result after another; **Close** closes one. Pressing the button again brings the dialog already open on that directory to the front rather than opening a second, and quitting Commander closes them.

Those two also carry a **Use Finder** button (**Use Explorer** on Windows, **Use File Manager** on Linux). It hands the directory you are looking at, including a subdirectory you have navigated into, to the platform's own file viewer and closes the dialog. That is the way to delete or rename anything in the `results` directory, since the Qt dialog is deliberately read-only.

Directories expand in place, as in the Finder's list view: click the triangle beside one to see what is in it without leaving the directory you are in. Double-clicking a directory still descends into it. The left-hand of the two buttons at the top right switches to a flat listing of the current directory alone.

### File Dialog Details

**Binary files.** A binary file is named and sized but not previewed, rather than shown as gibberish. Whether a file counts as text is decided by reading the start of it, not by its extension, so task output named whatever the task named it is previewed all the same.

**How much text is previewed.** A text file is previewed from the top: up to 500 lines, or the first 256 KiB of it (262.1 kB, as the last line shows it), whichever comes first. The last line of the preview says which, so a preview that stops short says so: `… first 500 lines shown`, or `… first 262.1 kB shown` for a file whose lines are long. The heading always reports the whole file's size, so the two together tell you how much of it you are looking at.

**Long lines.** A single line beyond 2,000 characters is cut there and marked with an ellipsis, because minified JSON and single-record output are otherwise slow to draw.

**The preview pane's width.** Drag the divider to set the pane's width; the thumbnail rescales as you do. That width is remembered for the rest of the session, so a pane widened once stays wide in every later dialog, whichever button opened it. The pane cannot be dragged shut, because a pane collapsed to nothing leaves nothing obvious to drag back out.

**Names only.** The listing shows file names and nothing else. Size, kind and date columns would between them take most of the width and leave the name, the one column that identifies a file, elided. The preview pane reports the size and kind of whatever you highlight instead.

**Expanded directories.** Expanding a directory in place saves navigating in and back out, which is what reading a task's output three levels down otherwise costs. The triangle and the double-click each do their own thing, and a file you select inside an expanded directory is the file you get.

**Order.** Every level is listed in name order, including the ones you expand into. Numbered names are ordered by their numbers — `task-2` before `task-10`, not after `task-100` — the way the platform's own file viewer orders them.

**The sidebar.** The places sidebar down the left — **Computer** and your home directory — opens wide enough to read its entries, rather than at the width Qt would choose, which truncates even *Computer* to *Co...*.

**Remembered preferences.** Whichever view you leave a dialog in, and whatever width you drag the sidebar to, is how the next dialog opens, whichever button opened it and after a restart.

**Saving output.** The **Save Command Output** dialog carries no preview pane: it names a file that does not exist yet, so there is nothing worth previewing. It lists files the same way as the others, and shares the same sidebar width.

**Where a save is suggested.** A save dialog first suggests the configuration file's directory. Once you have saved something, every save dialog (Save Command Output and the Usage Explorer's exports alike) opens in the directory that save went to, with its own suggested name, until Commander is closed.

## Selecting a Configuration (Panel 1)

Use the **Select** button to choose a `config.toml` file. All subsequent commands run in that file's directory and are passed it with `-c`. If you launched Commander with a file argument, it is pre-selected; otherwise the CLI's default file is, if there is one (see [What Commander remembers](#launch-details)).

The selected file's full path is shown at the top of the right-hand column, level with the button. When the window is too narrow for it, it is shortened from the left, keeping the filename; hover over it for the whole path.

## Submitting and Managing Work (Panel 2)

To submit a Work Requirement, choose its definition with **Select Work Requirement JSON** (or leave it unselected to use the configuration file's), tick **Follow Progress** to watch it run, and press **Submit Work Requirement**.

- **Submit Work Requirement** — runs `yd workrequirement submit`. If a Work Requirement definition has been chosen with **Select Work Requirement JSON**, it is submitted; otherwise the definition from the configuration file is used.
- **Add to…** — runs `yd workrequirement submit --add-to`, adding the Task Groups and Tasks of the same definition to a Work Requirement that has already been submitted, rather than submitting a new one (see [Adding to a Work Requirement](#adding-to-a-work-requirement)).
- **Dry Run** — when ticked, the submission is validated and the generated specification is printed, but nothing is submitted.
- **Follow Progress** — when ticked, the command follows the Work Requirement's progress until it concludes.
- **Select Work Requirement JSON** — pick a Work Requirement definition file (`.json` or `.jsonnet`) to submit. While a file is selected the button's label is `Work Requirement: <filename>`, so you can see at a glance whether a definition is in force. Hover for the full path, and use **Deselect...** to revert to the configuration file's definition.
- **Extra Options** — free-text command-line options appended to the `yd workrequirement submit` command, split as described in [Quoting](#quoting).
- **Follow…** — runs `yd workrequirement follow` on an active Work Requirement you choose, showing its events as it runs (see [Following a Work Requirement](#following-a-work-requirement)).
- **Resubmit Tasks…** — runs `yd workrequirement resubmit`, submitting the failed, aborted or cancelled Tasks of a Work Requirement you choose as a new Work Requirement (see [Resubmitting Tasks](#resubmitting-tasks)).
- **Cancel Work Requirements** — cancels all matching Work Requirements.
- **Abort Tasks** — when ticked, **Cancel Work Requirements** also aborts the matching Work Requirements' running tasks, and asks for confirmation separately from a plain cancel.

### Adding to a Work Requirement

To add more Tasks to a Work Requirement you have already submitted:

1. Press **Add to…**. Commander lists the Work Requirements that can still be added to, with the most recently created selected.
2. Double-click the one to add to, or select it and press **Add**.

The Work Requirements listed are those matching the current namespace and tag, or the **Name** pattern, that are running or held: the only ones that can take new Tasks.

#### Add To Details

**The Panel 2 settings.** The **Dry Run**, **Follow Progress** and **Extra Options** settings apply exactly as they do to **Submit Work Requirement**. A dry run reads the chosen Work Requirement to report what would be added, without adding it.

**Following a Work Requirement already followed.** **Follow Progress** does not follow a Work Requirement that a command still running in this window is following already, which would show each of its events twice. That command may be the **Submit Work Requirement** that created it, an earlier **Add to…**, or a `yd follow` from the command box. The output window says when this happens.

**Nothing to add to.** If nothing can be added to, or the listing fails, the output window says so and nothing is submitted.

**No tag.** With no **Tag** or **Name** entered and no tag discovered from the configuration, it lists nothing rather than every Work Requirement in the namespace.

### Resubmitting Tasks

To run the failed Tasks of a Work Requirement again:

1. Press **Resubmit Tasks…**. Commander lists the Work Requirements whose Tasks did not all complete, with the most recently created selected.
2. Under **Resubmit**, tick the statuses of the Tasks to run again: **Failed** (ticked to begin with), **Aborted** and **Cancelled**.
3. Double-click the Work Requirement to resubmit from, or select it and press **Resubmit**.

Its Tasks in those statuses are copied, as they were submitted, into a new Work Requirement named after the original (`<name>-resubmit-1`, or the next number free). The Work Requirements listed are those matching the current namespace and tag, or the **Name** pattern, in any status, since a running Work Requirement can have finished Tasks too.

#### Resubmit Details

**The Panel 2 settings.** **Dry Run** prints the Work Requirement that would be submitted, and **Follow Progress** follows the new one. **Extra Options** are not passed, since they are written for `yd workrequirement submit`. To resubmit only some Task Groups or Tasks, type `yd wr resubmit` in the command box (see the [Command List](https://github.com/yellowdog/yellowdog-cli/blob/main/docs/commands.md#yd-workrequirement-resubmit)).

**What is listed.** A Work Requirement whose Tasks all completed has none to resubmit and is left out. One whose unfinished Tasks are still waiting or running, with none in the statuses ticked, is listed, and resubmitting from it reports that no Tasks were selected.

**The statuses.** Commander keeps the statuses last ticked until it is closed. **Resubmit** is greyed while none is ticked. With `--yes` there is no dialog, and only the failed Tasks are resubmitted.

**Nothing to resubmit.** If nothing is listed, or the listing fails, the output window says so and nothing is resubmitted. With **No tag**, as for **Add to…**, nothing is listed.

### Following a Work Requirement

To watch a Work Requirement already running, one submitted before Commander was started or from elsewhere:

1. Press **Follow…**. Commander lists the active Work Requirements matching the current namespace and tag, or the **Name** pattern, with the most recently created selected.
2. Double-click the one to follow, or select it and press **Follow**.

#### Follow Details

**Followed already.** A Work Requirement that a command still running in this window is following already, such as the **Submit Work Requirement** that created it with **Follow Progress** ticked, is not followed again, which would show each of its events twice. The output window says when this happens.

**Nothing to follow.** If nothing is active, or the listing fails, the output window says so and nothing is followed. With no **Tag** or **Name** entered and no tag discovered from the configuration, nothing is listed.

**Stopping.** Following ends when the Work Requirement does. To stop sooner, use **Stop Process …** on its output (see [Stopping a Command](#stopping-a-command)).

## Provisioning and Managing Compute (Panel 3)

To provision a Worker Pool, choose its definition with **Select Worker Pool JSON** (or leave it unselected to use the configuration file's) and press **Provision Worker Pool**.

- **Provision Worker Pool** — runs `yd workerpool provision`. If a Worker Pool definition has been chosen with **Select Worker Pool JSON**, it is used; otherwise the definition from the configuration file is used.
- **Resize…** — runs `yd workerpool resize` on a Worker Pool you choose, setting its number of nodes (see [Resizing a Worker Pool](#resizing-a-worker-pool)).
- **Dry Run** — when ticked, validates and prints the specification without provisioning.
- **Follow Progress** — when ticked, follows the Worker Pool's progress after provisioning. The provisioning command follows the Worker Pool, and its Compute Requirement is followed by a `yd follow --compute-requirements` of its own, so you can [filter the output](#filtering-by-process) to either. A pool provisioned in batches is several Worker Pools, each with its Compute Requirement followed this way.
- **Select Worker Pool JSON** — pick a Worker Pool definition file (`.json` or `.jsonnet`) to provision. As with the Work Requirement button, the label becomes `Worker Pool: <filename>` while a file is selected.
- **Extra Options** — free-text command-line options appended to the `yd workerpool provision` command, split as described in [Quoting](#quoting).
- **Shutdown Worker Pools** — shuts down all matching Worker Pools.
- **Terminate Compute Requirements** — terminates all matching Compute Requirements.

### Resizing a Worker Pool

To change how many nodes a Worker Pool has:

1. Press **Resize…**. Commander lists the active Worker Pools matching the current namespace and tag (or the **Name** pattern), each with its status and the number of nodes it expects now.
2. Choose a Worker Pool and set **Target nodes**.
3. Press **Resize**.

The dialog is the confirmation, so no second one follows.

#### Resize Details

**The node count.** The count starts at the pool's current one and is kept within the pool's minimum and maximum. **Resize** is unavailable until you change it.

**Scaling down.** A warning appears if you are reducing the count, since nodes will be shut down and tasks running on them may be interrupted.

**Configured Worker Pools.** Configured (on-premise) Worker Pools are not listed, as their nodes are not a number the platform can change.

**Pools awaiting nodes.** A Worker Pool still awaiting nodes is listed but cannot be chosen, since the platform will not resize it until its nodes have arrived. If every matching pool is awaiting nodes, the output window says so and no dialog opens.

**The Panel 3 checkboxes.** The **Dry Run** and **Follow Progress** checkboxes apply to creation only.

**Nothing to resize.** If nothing can be resized, or the listing fails, the output window says so and nothing is resized.

## Collecting and Managing Results (Panel 4)

To collect your results, press **Download Matching Objects**, untick anything you don't want in the list it shows, and press **Download**. The objects arrive in a `results` directory alongside the configuration file, which **Browse Results Directory** opens.

- **Path** — the object path to match for download and deletion. If left blank, all objects matching the current tag are used. Wildcards, `{{variable}}` substitution, and absolute rclone paths are all accepted (see [Naming and Matching Assumptions](#naming-and-matching-assumptions)).
- **Download Matching Objects** — downloads matching objects into a `results` directory alongside the configuration file. It first lists what the path matched and lets you choose which of those items to fetch.
- **Dry Run Download/Deletion** — when ticked, reports what would be downloaded or deleted without transferring or removing anything, and without offering a selection.
- **Browse Results Directory** — browses the `results` directory in a read-only [file dialog](#file-dialogs), previewing whatever you highlight, while the main window stays usable. Opening a file opens it in the default application for its type and leaves the dialog open for the next; closing it opens nothing. A button switches to the platform's file viewer when you need to change the directory's contents rather than look at them.
- **Delete Matching Objects** — deletes matching objects from remote storage. Like the download, it first lists what the path matched and lets you choose which of those items to remove.

### Dry Runs and the Selection Dialogs

The dry run overlaps with the selection dialogs, deliberately: both show you what the path matched before anything happens, and either lets you back out. They differ in three ways:

- The dry run skips the dialog and writes its report to the command output window, where you can scroll it, copy it, and save it to a file. The dialog's listing is transient, and shows about a dozen rows before scrolling.
- The dry run reports what the *pattern* matched, so it also lists objects whose names contain a wildcard character or a `{{` placeholder. The selection dialogs refuse to act on those, and so cannot show you acting on them.
- Because `-y`/`--yes` suppresses both dialogs, a dry run is the only preview left in a session launched that way.

A path matching nothing reads the same either way: Commander lists what matches first, dry run or not, and says `No objects match '…'` instead of running anything.

### Results Details

**No tag discovered.** If the Path field is blank and the tag could not be discovered from the configuration, the download and delete actions report that and do nothing, rather than guessing a path.

**Directories.** A ticked directory is downloaded, or deleted, with everything inside it, since the listings show top-level matches only.

**What is inside a directory.** Neither the dry run nor the dialogs report how much sits inside a matched directory. The download's listing does walk each matched directory, since it works from the files a download would fetch, but it gathers them back into the top-level items for the chooser. The deletion's listing reads only the directory the path points into.

**Empty directories.** Because the download chooser is built from files, a matched directory with nothing in it is left out. A path that matches only empty directories reports that no objects match, rather than offering them.

**No results yet.** If there is no `results` directory yet, because nothing has been downloaded, **Browse Results Directory** says so in a dialog, rather than only in the command output window. `--yes` reduces that to the log line alone.

## Namespace, Tag, and Name Overrides

The **Namespace** and **Tag** fields override the values from the configuration file for every command. The default values discovered from the configuration are shown as placeholder text, so you can see what will be used if you leave a field blank.

The **Name** field is different in scope: it is a glob pattern, such as `render-*`, that selects entities by name rather than by tag (see [Naming and Matching Assumptions](#naming-and-matching-assumptions)). Leave it blank to keep the default tag-based matching. It applies only to these five actions, and a single Name field is shared by all of them, so it applies to whichever one you run:

- Cancel Work Requirements, with or without Abort Tasks
- Shutdown Worker Pools
- Terminate Compute Requirements
- the Work Requirements **Add to…** offers
- the Worker Pools **Resize…** offers

### How the Placeholders Are Read

Reading the configuration contacts nothing, and is bounded by a 10-second timeout. The first `yd` command of a session can be slow to start, on Windows especially. So a timed-out read is reported in the Command Output window and tried once more, with a longer allowance, rather than leaving the placeholders unresolved for the rest of the session.

## Variables

The **Variables** field passes variables to the commands for substitution in specifications. Enter them as `name=value` pairs separated by spaces, for example:

```text
instances=2 region=eu-west-2
```

Each pair is passed to the command as a `-v` option (`-v instances=2 -v region=eu-west-2`).

Editing the field re-resolves the Namespace, Tag, and Path placeholders shortly after you stop typing, since a variable can be used in the configuration file's `namespace` or `tag`. It waits until every pair in the field is a complete `name=value`, so a name part-way through being typed does not report itself as an error.

## Properties

The **Properties** field overrides configuration file properties for every command, exactly as the CLI's `--property` option does. Enter them as `section.key=value` pairs separated by spaces, quoting any value that contains spaces (see [Quoting](#quoting)), for example:

```text
workRequirement.taskCount=10 workRequirement.workerTags='["gpu", "large"]'
```

Each pair is passed to the command as a `--property` option.

### Properties Details

**Sections and values.** The valid sections are `common`, `dataClient`, `workRequirement`, `workerPool` and `computeRequirement`. Values are read as JSON where they can be, so numbers, booleans, lists and tables need no special treatment; see the CLI's documentation of `--property` for the details.

**Which commands it reaches.** The **Extra Options** fields reach only `yd workrequirement submit` or `yd workerpool provision`. This field reaches every `yd` command, including the data client commands behind **Download** and **Delete**, so it can change `dataClient` properties such as the remote.

**Re-reading the placeholders.** Like the Variables field, editing it re-resolves the Namespace, Tag, and Path placeholders shortly after you stop typing, since `common.namespace` and `common.tag` can be set this way. It waits until every entry is a complete `section.key=value` and no quote is left open.

**An open quote.** If the field cannot be split because a quote is left open, every action that runs a `yd` command says so in the output window and does nothing.

## Quoting

The **Extra Options** fields, the **Properties** field and a `yd` command typed into **Run Command in Config Directory** are split into separate arguments at spaces, except where text is inside single or double quotes. A quoted run of text is kept as one argument, with its quotes removed, as it would be in a shell. Quotes can surround the whole argument or any part of it, so both of these pass the same single argument:

```text
--property 'workRequirement.workerTags=["gpu", "large"]'
--property workRequirement.workerTags='["gpu", "large"]'
```

A backslash has no special meaning, so Windows paths can be entered as they are. The one consequence is that a quote character can only be written inside quotes of the other kind: `"it's"` is `it's`, and `'say "hi"'` is `say "hi"`. A quote left open is an error, reported in the output window, and nothing is run.

## Utility Actions

- **Browse Config Directory** — browses the configuration file's directory in the same read-only [file dialog](#file-dialogs), which leaves the main window usable; opening a file opens it in the default application for its type.
- **Show Config** — opens the selected configuration file in a window of its own, which can stay open beside the main window while you work.
- **Show WR JSON** / **Show WP JSON** — open the Work Requirement / Worker Pool definition file in a window of its own (the file selected in Panel 2 or 3, or the one referenced by the configuration).
- **Deselect...** — clears selected files: the configuration file, and any explicitly selected Work Requirement and Worker Pool definition files (reverting to the definitions in the configuration file). A dialog lets you choose which.
- **Clear Command Output** / **Copy Command Output** / **Save Command Output** — clear the output window, copy its contents to the clipboard, or write them to a file you nominate.
- **Dark Mode** — toggle between light and dark appearance.
- **Usage Explorer...** — opens a window of its own showing the account's Instance usage and estimated cost, which you can drill into from namespaces down to single Instances; enabled once a configuration file is selected. See [Exploring Usage](#exploring-usage).
- **Help** — opens this guide in a window of its own, which can stay open beside the main window while you work. **F1** opens it too (as does **Cmd+?** on macOS).

### Utility Action Details

**Deselecting one file.** The **Deselect...** dialog lists whichever files are currently selected, each as a checkbox reading `Deselect <type>: <file>`, so you can deselect just one of them. All of them start checked, so accepting the dialog unchanged deselects everything. Uncheck a row to keep that file selected, and hover it for the full path. If nothing is selected, the button reports that and does nothing rather than showing the dialog.

**Copy, Save and Clear while filtered.** While the output is [filtered](#filtering-the-command-output), Copy and Save take only the lines shown. Clear clears everything and ends the filter by process, keeping the text filter.

**Saving.** The save dialog suggests a timestamped name in the configuration directory, so repeated saves do not overwrite one another. There is nothing to save when the window is empty.

**The file windows.** Each file opens in one window: showing it again brings that window forward. The output window notes each file shown.

- **Colouring.** The text is coloured: the configuration file and any `.toml` file as TOML, a `.jsonnet` or `.libsonnet` file as Jsonnet (its keywords, comments and `|||` text blocks included), the others as JSON.
- **Changes on disk.** The text is read again when the file changes on disk, keeping your place.
- **Find** (Cmd+F, Ctrl+F on Windows and Linux) searches it, Return for the next match and Shift+Return for the previous.
- **Esc** closes the window, and **Open in Editor** opens the file in the default application for its type.
- **Size and Dark Mode.** The table's text has a size of its own: Cmd/Ctrl+= and Cmd/Ctrl+− make it larger or smaller, and Cmd/Ctrl+0 puts it back to its default, leaving the output window's size alone. The table follows Dark Mode.

**Help.** Section links jump within the Help window, and **Back** returns to where you followed one from. Closing and reopening it keeps your place.

## Running Arbitrary Commands

The **Run Command in Config Directory** field runs any command in the configuration file's directory. Type a `yd` command as you would in a terminal, and Commander adds the selected configuration file and the Namespace, Tag, Variables and Properties fields for you:

```text
yd list work-requirements --active-only
```

Any other command runs through the system shell, so wildcards, pipes and redirection work as they would in a terminal:

```text
ls results | wc -l
```

The **←** and **→** buttons step back and forth through your command history.

### How Typed Commands Are Run

**What is added to a `yd` command.** If the command begins with `yd` (or a deprecated `yd-*` name), the selected configuration file, the namespace and tag overrides, the user-defined variables and the properties are added to it automatically. Each is added only where the command takes it: `yd show` takes no tag, and `yd cloudinfo` none of them.

**Where the additions go.** A noun and its verb, such as `yd wr submit`, are one command, as is a command such as `yd list`. The additions come after it.

**Your own configuration options.** If you type your own `-c`/`--config` or `--no-config`, Commander does not add the selected configuration file.

**Splitting.** A `yd` command is split into arguments as described in [Quoting](#quoting).

**An unrecognised `yd` command.** A `yd` command Commander does not recognise is still run as the CLI's, which reports it. It is never handed to the shell, where another `yd` on your `PATH` could run.

**Commands that need no configuration.** `yd version`, `yd help`, `yd schema`, `yd init`, `yd completion`, `yd format-json`, `yd jsonnet tojson`, `yd jsonnet fromjson` and `yd jsonnet factor` need no configuration and take none of those options, so they are run as typed. Only `--nf` is added, unless you typed it, to those that accept it: all of them but `yd jsonnet fromjson`, `yd jsonnet factor` and `yd completion`.

**The shell.** Any other command is run through the system shell: `%ComSpec%`, normally `cmd.exe`, on Windows, and `/bin/sh` elsewhere.

## Exploring Usage

**Usage Explorer...** (beside Help, enabled once a configuration file is selected) opens a window over `yd usage`: the hours your Instances spent running and stopped, and what they cost, which you drill into rather than ask for one grouping at a time. Every figure is the CLI's, so the window shows what `yd usage --json` reports for the same arguments.

![The Usage Explorer on macOS, drilled into the team-render namespace and totalled by Compute Requirement, with estimated costs](screenshots/screenshot_usage_explorer_macos.png)

1. Select a configuration file and click **Usage Explorer...**. The window opens on the last seven days for all namespaces on first use (it then opens on the window preset last chosen), and fetches nothing until you click **Fetch Report** at the centre of the table, so you can choose the window and namespace first. The table then has one row per namespace and a bold **Total** row beneath.
2. Double-click a namespace (or select it and press Return, or right-click it and choose **Drill Into**). The table now shows that namespace's Compute Requirements, with the breadcrumb above it reading `All › <namespace>`.
3. Drill again, to instance types, then to single Instances, which are the last level. Each row shows Instances, running, stopped and total time, and an estimated cost.
4. Click a crumb or press **Back** (Alt+Left; Cmd+[ on macOS) to go back up, and **Forward** (Alt+Right; Cmd+] on macOS) to go down again to a level you left, or tick keys in **Total by** to regroup the level you are on: tick **Region** beside **Namespace**, for example, for a row per namespace and region. Type in **Find**, beside **Total by**, to show only the rows whose first column holds that text. Click a heading to sort by it, and again to reverse. Shift-click another heading to sort by it next, within the first.
5. Change **Window** (a preset: the last 24 hours, 7 days or 30 days, this week from Monday, this month or last month, in UTC; or type **From** and **Until** as `yd usage --from` and `--until` read them, or choose a day from the calendar in each) or **Namespace**, then click **Fetch Report** to start again at the top. A namespace whose usage for the window shown is already kept loads at once. **Kept Reports**, at the end of the Window row, lists the reports kept from earlier runs (`yd usage --reports`); choosing one sets the window and namespace to its own and shows it at once, without fetching it. **Import Report…**, beside it, shows a usage report zip downloaded from the YellowDog portal and keeps it with the others (`yd usage --import`). **Refresh Report** fetches the report again straight away, and Cmd/Ctrl+R runs the latest view again (or fetches the report awaited).

Beneath the table, a count says how many rows it has (`4 rows`). The notes beneath that say when the report covers only the namespaces the Application can read usage in, and repeat any warning the CLI gave. The line beneath them names the report's window and when it was fetched, and the last line is the `yd usage` command of the view, as you would run it in a terminal, which **Copy** puts on the clipboard. Where the configuration file is your own (`~/.config/yellowdog/config.toml`), it is named by its full path, so the line finds it from any directory. **Export**, at the right of the breadcrumb, saves the table to a CSV file, as shown or as `yd usage --csv` prints it, or the view as a PDF report for printing.

### Running the Explorer on Its Own

`yd commander --usage-explorer` opens the Usage Explorer without Commander's main window, for when usage is all you want to look at:

```bash
yd commander --usage-explorer ~/projects/render/config.toml
```

The configuration is the file named (as an argument or with `-c`), else the one the CLI reads by default (`config.toml` in the current directory, else your own), else one you choose in a dialog as the window opens. A **Configuration** row at the top of the window names it, and its **Select…** chooses another, which starts the explorer again at the top, awaiting **Fetch Report**. `--property` is given to every run, as Commander's Properties field is, and `-n` sets the Namespace to start on; the other launch options belong to the main window, and are refused with `--usage-explorer`.

`yd usage … --explorer` opens it the same way, on the view that `yd usage` command line describes, fetched at once: a table seen in the terminal, or the command line shown beneath the explorer's table, opens in the explorer where it is. See [yd usage](https://github.com/yellowdog/yellowdog-cli/blob/main/docs/commands.md#yd-usage) for what carries over.

![The Usage Explorer run on its own on macOS, with the Configuration row, Select… and Dark Mode above the window and namespace controls](screenshots/screenshot_usage_explorer_standalone_macos.png)

**Dark Mode**, in the Configuration row, switches the window between light and dark. It shares Commander's setting: the explorer opens as Dark Mode was last chosen in either, else as your system's appearance.

Everything else is as in Commander: the explorer's own preferences are shared with it, and closing the window quits. With no output window, nothing is logged or printed to the terminal; a failure is said beneath the table, as in Commander.

### Usage Explorer Details

**Where the figures come from.** Each view is one `yd usage --json` run in the configuration file's directory, with the configuration file and the Properties field given as every other action gives them. Commander groups, sorts and adds up nothing itself.

**Importing a report.** **Import Report…** runs `yd usage --import` on the zip chosen, then shows it at the top level for its own window and every namespace, as a kept report is shown. The zip must be of the configuration's account: another account's, or a file that is not a usage report, is refused, said beneath the table, and the view shown stays. A download narrowed to some namespaces shows those alone. The file dialog opens where the last zip was chosen.

**The window is pinned after its first run.** A relative window such as the last seven days moves on with the clock, so once a run of a window succeeds the explorer uses the report's own dates, and every drill-down, sort and **Total by** regroups that one kept report. Changing the window or namespace, **Refresh Report** or a new configuration starts again.

**Totalling by several keys.** **Total by** lists the keys the breadcrumb leaves open (once you have drilled into a namespace, Namespace is no longer offered). The menu stays open while you tick and untick, so several keys can be changed at once, and the table is regrouped in one run when it closes. Each key ticked adds a column after those already there, and each row is one combination of their values; unticking a key removes its column. **Unticking every key** shows one row, the **Total**, of all the usage in the level (in every namespace at the top level), which **Total by** names as **None** and the command line as `--by none`; there is nothing to drill into or Find in it, and a CSV export of it keeps that row whether or not **Include Total Row** is ticked. Tick a key to subdivide it again. **Instance ID** gives one row per Instance, combined with any other keys ticked (by creator, then Instance ID, says whose each Instance was). It is the last level, so its rows are not drilled into, and they have no Instances column, each being one Instance. Drilling down to it ticks the keys that describe an Instance with it (instance type, provider, region, pricing and Compute Requirement, bar any already drilled into), which you can untick. Double-clicking a row of several keys filters on all of them, and its crumb names each value (`team-render · eu-west-2`).

**Large levels.** A view shows its first 500 rows in the order sorted (`--top 500`), with the rest summed in one `(n more)` row above **Total**, so a level of many thousands of Instances opens quickly. The command line beneath leaves the limit out, since in a terminal you would want every row. The count beneath the table then reads `500 of 1,234 rows`, and **Show All**, beside it, shows every row of that level. The summed row cannot be drilled into; sort by another column to bring its rows into the first 500. A level drilled into starts at 500 again.

**Find.** **Find** shows the rows whose first column (named in the field) holds its text, in any case, through `--where <key>=*text*`, so the **Total** row is that of the rows found. A `*` or `?` typed is a wildcard. It runs a moment after you stop typing, or at once on Return; Esc empties it, and Cmd/Ctrl+F goes to it. A Find belongs to its level: drilling down starts the next level with none, and **Back** returns to it. **Total by** keeps it while the first key stays the same, and a PDF report says what was found.

**Drill-downs match exactly.** Drilling into a row filters by its value with `--where key==value`, so the match is case-sensitive (`Render` does not match `render`) and a `*` or `?` in the value matches itself, not any characters. A creator row is filtered by the creator's ID.

**Choosing days.** The calendar icon in **From** opens a calendar: the day chosen starts the window at midnight UTC. The one in **Until** ends the window at the end of the day chosen, so the next day's midnight, UTC: choosing 31 October gives `2026-11-01 00:00 UTC`. Each opens at the day its field names, or at today.

**Ad-hoc namespaces.** The **Namespace** list holds the namespaces the Platform lists, which are those created as Namespace resources, and adds any other namespace a report shown has usage in, marked `(ad-hoc)`: one that exists only because Compute Requirements use it. Choosing one reports on it as on any other.

**Fetch Report.** Changing **Window**, **From**, **Until** or **Namespace** dims the table under **Fetch Report** rather than fetching at once, so several can be changed and fetched together; putting them back to the report shown clears it. **Fetch Report** is the window's default button, in the accent colour, so Return fetches too, wherever the focus is: in the table, or in a field just typed in. **A namespace chosen with the window unchanged loads at once** when a report kept with exactly the shown report's window holds it: the namespace's own, or every namespace's that covered it. It is shown in that window, so the report is used again, not fetched. Drilling, sorting, **Total by**, **Estimated cost** and **Back** regroup the report already fetched and run straight away. A new configuration also waits for **Fetch Report**.

**Waiting for a new window.** While a new window or namespace awaits **Fetch Report** or is loading, double-clicking, sorting, **Back**, the crumbs and **Total by** wait, since there is no report to regroup yet. After a short delay the table dims, saying how long the run has taken, with **Stop**. While a report is fetched it says how far the fetch has got: waiting for the Platform to build the report, then how much has been downloaded.

**A failed or stopped first run.** A failure shows the CLI's message beneath the table in red, with what its exit code means where that helps; **Stop** shows `Stopped` there, plainly. Either way the Window, From, Until and Namespace controls go back to the window shown before. If nothing was shown yet they keep what you typed, with **Fetch Report** back, so you can correct it and fetch again.

**Overlapping runs.** If you change the view, change a control or press **Refresh Report** or Cmd/Ctrl+R while a run is going, only the latest request's result is shown. The older run is left to finish, so a report it was fetching is kept for the views that follow, and its result is discarded.

**Estimated cost.** The **Estimated cost** checkbox, ticked when the window first opens and remembered after that, adds the cost column (`--cost`). The prices are today's list prices, not those when the Instances ran. Instance types with no list price are not costed: a line says how many, and **Details** lists them. An Application that may not read cloud prices, or an account whose prices cannot be read in any region, gets no estimate, and says so; the PDF report's cost tile then reads **Not estimated**, with why.

**Statuses.** **Statuses**, beside **Estimated cost**, chooses the statuses whose time is counted (`--status`): untick all but **Running**, for example, to see which Instances ran and for how long. The menu stays open while you tick, and the view is counted again, on the same report, when it closes.

- **An Instance with no time in any status ticked is left out**, and a row of nothing but such Instances.
- **Only the statuses ticked have columns**, the rest greyed out in **Columns**, and a sort by one no longer counted is dropped.
- **The PDF report says what it counts** (**Counting:** in its scope lines and the **Total time** tile), and leaves out the **Running time** tile without running time.
- **A status ticked alone is the total column**, headed by its name (`Pending (h:mm)`), and the PDF report has one tile for its time.
- **No cost without Running**: the cost is of running time, so without **Running** ticked there is no cost column, and a note says why; **Estimated cost** stays ticked for when it is.
- **The last status ticked stays ticked**, and every status is counted when the window opens.

**Sorting by several columns.** Each column Shift-clicked is the next sort key, and Shift-clicking a sort key drops it. The first key's heading carries the sort arrow, and each later one its place as a small number (`Running (h:mm) ²`), with a tooltip giving its order. Names sort A to Z and figures the most first, as `yd usage --sort` sorts. Clicking the first key's heading again reverses every key together, since `--reverse` turns them all round. Clicking any other heading sorts by it alone. A key no longer totalled by leaves the sort.

**Share.** The **Share** column gives each row's share of the **Total**: of the estimated cost while **Estimated cost** is ticked (`Share of cost`), else of the total time (`Share of time`), as `yd usage --json` gives it. Sorting by it sorts by the cost or the total time, and the raw CSV export gives it as a fraction.

**Choosing columns.** **Columns**, beside **Total by**, shows or hides any figure column, as right-clicking a heading does; the menu stays open while you tick and untick: Instances, Running, Stopped, the pending, stopping, terminating and unknown times, which are hidden at first, then Total and Share. The columns keep that order, every status before the total, as `yd usage` prints them.

**A heading's menu.** Right-click a heading for more:

- **A grouping column** can be moved a place left or right (**Move … Left**, **Move … Right**), or removed (**Remove …**), among the keys the level is totalled by. Either regroups the level, as **Total by** does, and the command line shows it (`--by region,namespace`); Find looks in the first key. Removing the last key leaves the Total row alone, as unticking it in **Total by** does.
- **A figure column** can be hidden (**Hide …**), as unticking it does. Figure columns do not move, since `yd usage` prints them in its own order. The last one shown stays shown.

**The command line prints the table shown.** The command beneath the table, typed in a terminal, prints the same table: the same columns, the Total row, and the row count. Where the columns shown are not `yd usage`'s default, it carries `--columns` naming them (`--columns instances,running,total,cost,share`), and it changes as columns are hidden or shown.
 The cost column comes and goes with **Estimated cost**. A hidden column stays hidden at every level, and an export leaves it out.

**Exporting.** **Export**'s menu saves the view in three forms, and the report itself, grouped by format, each format's settings beneath its exports. Both CSV forms write the table's visible columns, with any hidden column left out, and every row in the order shown. A CSV file is UTF-8, suggested as `usage-<date>-<time>.csv` in the configuration file's directory, or the directory you last saved to this session.

- **Save CSV (As Shown)…**: the headings and cells exactly as displayed (`Running (h:mm)`, `47:12`, `248.10+`), ending with the **Total** row unless **Include Total Row**, under the CSV saves and ticked at first, is unticked.
- **Save CSV (yd usage --csv)…** for a spreadsheet: exactly what the command line beneath the table prints with `--csv`, run in the window of the report shown. Times are decimal hours and the cost a plain number, empty where nothing was priced. It has no Total row.
- **Save PDF Report (Portrait)…** and **Save PDF Report (Landscape)…**: the view as a report to print or share, on portrait or landscape pages, suggested as `usage-<date>-<time>.pdf`. See [The PDF Report](#the-pdf-report).
- **Save Report Zip…**: the usage report as the Platform sent it, its summary, Compute Requirement and Instance CSV files, suggested as `usage-report-<from>-to-<until>.zip`. It is the whole report the view reads: for a namespace read from a kept report of every namespace, that report, every namespace's.

**A row's menu.** Right-click a cell for **Drill Into** its row, **Filter to** its value (a key column, where the level is totalled by several keys: the level is totalled by the others, for that value alone, as a crumb of its own), **Copy** the cell or the selected cells, and, inside Commander, **Show** a YellowDog ID it holds, which runs `yd show` in the output window. A row's tooltip says what double-clicking it shows.

**Several rows together.** Select several rows (Shift- or Cmd/Ctrl-click) and right-click one of them: **Drill Into** shows them together, as one crumb naming their values (`team-render, team-sim`), and **Filter to** keeps the selected rows' values of the column clicked. Where a level is totalled by several keys, only **Filter to** is offered, since each key's values matched separately would take in rows you did not select. A key filtered to several values is still offered in **Total by** beneath, and kept as a column of the Instances, since each row may hold any of them; a key filtered to one value is not.

**A long breadcrumb.** A crumb longer than 24 characters is shortened in the middle, and named whole in its tooltip. Where the trail still has no room, its middle levels are gathered behind **…**, whose menu goes back to any of them: **All** and the level you are on always show, the level you are on shortened further if it must be.

**Copying.** Cmd/Ctrl+C copies the selected cells as tab-separated text, with their headings. Esc does nothing in this window; close it with its own close button.

**The Properties field.** `yd usage` takes `--property` but not `-v`, and the explorer has its own Namespace control, so the Namespace and Tag fields at the top of Commander and the Variables field are not passed. A Properties field that cannot be split refuses the button, and fails a run of an open window visibly in its notes line, running nothing.

**The configuration.** Selecting another configuration file resets an open explorer to the top for it, awaiting **Fetch Report**, and deselecting the configuration closes it. Commander closing closes it too, stopping any run.

**The output window.** Each view's `yd usage` command is logged there as it runs (`Executing: 'yd usage …' in directory '…'`, the command line shown beneath the table, as Commander logs its own commands), followed by a line when it fetched a report or failed; exports are logged too. Listing the namespaces and the kept reports is not. An export that fails is also said beneath the table.

**Kept Reports.** The menu lists the reports `yd usage` keeps for this configuration's account and Application, the last fetched first, each by its window (in UTC) and namespace, its tooltip saying when it was fetched and last used. It is listed again whenever a report is fetched, and is disabled while none is kept. Where the reports cannot be listed at all, as with a configuration file `yd` refuses, it is disabled too, and its tooltip and the space beneath the table say why. A report fetched for a window ending now is listed by its fixed dates, so choosing it shows that report as it was. Reports are kept for a week unused, at most 20 of them, though the system's cleaning of its temporary directory may remove one sooner (after three days unused on macOS), when it is fetched again.

**What is remembered.** Between sessions: the window's size and place, the window preset, whether **Estimated cost** is ticked, which figure columns are shown, the table's text size, and whether an export includes the Total row.

#### The PDF Report

**Save PDF Report (Portrait)…** and **Save PDF Report (Landscape)…** save the view shown as a printable report, with the YellowDog logo. Its first page names the account and the Platform's URL beneath the title, then the period (`October 2026` for a calendar month), the namespace, the window in UTC, what the table is totalled by, sorted by and drilled into (each key by name with every value drilled into, however many, `Within: Namespace team-render › Compute Requirement render-nightly`, on as many lines as it takes), and when the report was fetched. Headline figures follow: the Instances, the running time, the total time in every status beside it, and the estimated cost. A long figure is set in smaller type, and wrapped if it still does not fit, the tiles growing taller to hold it, rather than shortened. Then comes the table, with its visible columns and every row, ending with the **Total** row.

![The top of a PDF report's first page: the title, the account and Platform URL, the period and namespace, the scope, the Instances, running time, total time and estimated cost, then the table by Compute Requirement with its Total row and notes](screenshots/screenshot_usage_explorer_pdf.png)

- **The table always fits the page's width.** Its type is reduced as far as 6pt for a wide view. Beyond that, long names are shortened in the middle with `…`. Nothing is cut off at the side.
- **Rows continue on as many pages as they need.** Each later page repeats the column headings, and every page is numbered.
- **Notes follow the table**: which namespaces are covered, any warning, and the instance types with no list price.
- **Without Estimated cost**, nothing about cost appears: its figure, its column and the footer's note on list prices are left out, and the title is "Compute Usage".
- **Pages are A4**, or US Letter where your system measures in US units. Landscape pages fit a wide view at a larger size.
- **The report is of the view shown.** Controls changed since, awaiting **Fetch Report**, do not change it.
- **The same report from the command line**: `yd usage --pdf usage.pdf` writes it for the command's own view, for a scheduled job or a script (see [yd usage](https://github.com/yellowdog/yellowdog-cli/blob/main/docs/commands.md#yd-usage)).


## The Command Output

Everything Commander runs reports in the Command Output window: each command's `Executing:` line, its output as it arrives, and a last line saying how it ended. Right-click any line for more: to show only one command's output, to act on an ID in it, or to stop the command that printed it.

### Reading the Output

The output is coloured so that what matters stands out in a long run, much as the CLI colours it in a terminal. Only the colour changes: Copy and Save take the text as it is.

| You see | Meaning |
|---|---|
| A line in red | The CLI's `ERROR :` lines, and `✗ … failed (exit N)` or `✗ … crashed` at the end of a command that failed |
| A line in amber | The CLI's `WARNING :` lines, and `■ … stopped` at the end of a command that was stopped |
| A line in violet | A message that nothing was found or acted on, such as `No objects match 'render*'`: often a mistaken tag or path |
| A line in green | `✓ … finished (exit 0)`, at the end of a command that succeeded |
| A word in red, green, blue, grey or orange | A status: `FAILED`, `COMPLETED`, `RUNNING` or `EXECUTING`, `CANCELLED`, and transitional ones such as `STARVED` |
| Orange text | A YellowDog ID, which you can right-click (see [Acting on IDs in the Output](#acting-on-ids-in-the-output)) |
| Blue keys, green strings, cyan numbers | A JSON document, such as a dry run's or `--json` output |
| A bold line | `Executing:`, announcing each command: a heading for its output |

#### Reading Details

**How each command ended.** When a command finishes, its last line says how: `✓`, `✗` or `■`, with its exit code. Like the `Executing:` line, it belongs to the command's output and to Commander's own messages.

**The grey prefix.** The time and process ID starting each message are grey, so the message stands out; a line coloured whole keeps its colour throughout.

**Tables.** A table's outline is a muted blue, so its content stands out from the grid.

**JSON, line by line.** Each line is judged by its shape alone, so a JSON line the text filter shows on its own is still coloured, and on rare occasions a line that only looks like JSON is too. `true`, `false` and `null` are magenta, where the CLI makes `false` red, which here would read as an error.

**What counts as nothing found.** A message starting `No `, after its prefix; a task's own output starting so is not one.

### Moving Around

- **Jump to End** — while you are scrolled up in the Command Output window, new output arrives without scrolling it. A **↓** button appears in its bottom-right corner: click it, or choose **Jump to End** from the right-click menu, to return to the end and follow new output again.
- **Jump to Top** — while you are scrolled down from the start of the output, a **↑** button appears in the window's top-right corner: click it, or choose **Jump to Top** from the right-click menu, to go back to the first line. New output then arrives without scrolling the window, until you return to the end.
- **Text size** — Cmd+= and Cmd+− (Ctrl on Windows and Linux) make the Command Output window's text larger and smaller, and Cmd+0 puts it back; the size is remembered for the next session.
- **Reset the window's appearance** — Cmd+Shift+0 (Ctrl+Shift+0 on Windows and Linux) puts the window back as it first opens: its default size, centred, Dark Mode following your system's appearance, and the Command Output text at its default size. To open Commander that way, launch it with `--reset-appearance`.

### Filtering the Command Output

When several commands are running at once their output is interleaved, each message prefixed with the PID of the process that printed it. To follow just one of them, right-click any line of its output and choose **Show Only Output from Process 012345 (yd workrequirement submit)**. To see only the lines containing some text, such as `error`, type it in the *Filter lines* field at the right of the *Command Output* heading. Press Esc in the output window to see everything again.

#### Filtering by Process

The line you right-click need not carry the PID: continuation lines, tables and JSON belong to the command that printed them. Right-clicking one of Commander's own messages offers **Show Only Commander's Own Messages** instead.

The `Executing:` line announcing a command belongs to both. It is about the command, but printed by Commander with Commander's own PID, so right-clicking it offers both options. Each view includes it: the command's, as the line saying what it ran, and Commander's, alongside every other command Commander started.

While the output is filtered, a bar above it says whose output is shown and how many of the window's lines that is. Output from the filtered command keeps arriving as usual. Output from everything else is kept but hidden, and counted on the bar as *N new lines hidden*.

To see everything again, in the order it arrived, click **Clear Filters** on the bar, choose **Clear Filters** from the right-click menu, or press Esc in the output window. The line you right-clicked stays where it was on screen when the filter is applied, and the top line stays where it was when it is lifted. If the window was following the output at its end, it still is.

To choose one or more processes from the whole list, right-click anywhere in the output window and choose **Show Output from Process…**. Tick the processes to show, using **All** and **None** if they help, and click **Show Output** or press Return. The dialog lists Commander's own messages and then each command in the order it started, with:

- its PID
- its command line as you gave it, without the configuration and formatting options Commander adds (hover a row for the full command line)
- when it started
- whether it is still running, or how it ended
- how many lines of output it has in the window

A command whose output has been cleared is not listed unless it is still running. The rows ticked when the dialog opens are the processes being shown, otherwise the command of the line you right-clicked, otherwise the latest.

With several processes shown, their output is interleaved as it arrived and the bar names each of them. Right-clicking a line of one of them offers to narrow the view to that one alone.

#### Filtering by Text

Type text in the *Filter lines* field, or press Cmd+F (Ctrl+F on Windows and Linux) to get there. The output is filtered a moment after you stop typing, or at once if you press Return. Press Esc in the field to empty it and see every line again.

Each line is matched on its own, as `grep` would. A message wrapped onto several lines is shown only where the text falls, and a line of a table or JSON document is shown only if it contains the text itself.

Case is ignored, and the text can fall anywhere in the line. Two characters are wildcards: `*` matches any run of characters and `?` any single one. So `ydid:task:*` finds every line naming a Task, and `error` every line mentioning an error. Every other character, `[` and `]` included, stands for itself.

The text filter works together with the filter by process, so filtering to one command and typing `error` shows only that command's lines mentioning an error. The bar says what each filter is, and lines arriving that do not match are counted as hidden like any others. **Clear Filters**, or Esc in the output window, lifts both filters at once. **Clear Command Output** ends the filter by process but leaves the text in the field, which goes on applying to new output.

#### Copying and Saving Filtered Output

**Copy Command Output** and **Save Command Output** take what is shown, so filtering is also how to copy or save one command's output, or just its errors, on their own. The filters last until you lift them, and are not remembered between sessions.

### Acting on IDs in the Output

To look at, or follow, something a command printed the ID of, right-click the line it is on. For a line with one YellowDog ID, the menu offers **Copy … ID**, **Show …** (`yd show`) and, for a Work Requirement, Worker Pool or Compute Requirement, **Follow …** (`yd follow`), each named by what the ID identifies, as in **Show Work Requirement**. While a `yd follow` in this window is following the ID, **Stop Following …** takes Follow's place, and stops it.

#### ID Action Details

**Several IDs on a line.** Each gets a submenu of its own, titled by its kind and the ID shortened in the middle, with **Copy ID**, **Show** and **Follow**. The ID you clicked on comes first, and at most five are offered.

**Followed already.** As with **Follow…**, an ID that a command still running in this window is following already is not followed again; the output window says so.

**What Stop Following stops.** It stops the `yd follow` command, as **Stop Process …** would, so a `yd follow` given several IDs stops following all of them. A Submit or Provision with Follow Progress is not stopped this way, since stopping it could cut its submission short; use **Stop Process …** on its output instead.

### Stopping a Command

To stop one command while others carry on, right-click any line of its output and choose **Stop Process …**, which names the process and its command. It is asked to finish, and made to if it has not within two seconds; the output window says so, and the process chooser lists it as *stopped*. Stopping a submission part-way leaves what the YellowDog platform has already accepted in place, as quitting does.

#### Stop Details

**Commands typed in the command box.** A command that is not a `yd` command runs through the shell (`/bin/sh -c`, or `cmd /c` on Windows). Stopping it stops the shell, and a program the shell started alongside it, as in a pipeline, may carry on. `yd` commands, Commander's own included, run directly, so stopping one stops the command itself.

### Sending Input to a Running Command

If a running command prompts for input, type into the **Command Input** field and press Enter to send a line to the process's standard input.

## A Note on Confirmations

Cancellation (with or without abort), object deletion, Worker Pool shutdown, and Compute Requirement termination cannot be undone, so their buttons are labelled in red, and each asks for confirmation before running. The confirmation dialog lists the specific items that would be affected — the Work Requirements, Worker Pools, or Compute Requirements, or the objects and top-level directories that would be deleted — determined in advance without changing anything.

For all five destructive actions that listing is **checkable**:

- Every item is ticked to begin with: untick anything you want left alone.
- **All** and **None** set every item at once, and the count above the list shows how many are currently selected.
- **Yes** acts on precisely the items you have ticked, and is unavailable while nothing is selected.
- **Yes to All (Don't Ask Again)** acts on every listed item regardless of what you have ticked, and stops asking for that action for the rest of the session.
- **No** does nothing.

Check the namespace, tag, and path you have set before confirming.

### Choosers and Other Dialogs

**Download Matching Objects** shows a chooser rather than a confirmation. Downloading destroys nothing, so it has no warning icon, no **Don't Ask Again**, and its default button is **Download**. It offers the same checkable listing, **All** and **None** buttons and selection count as the confirmations, and **Download** is unavailable while nothing is ticked.

**Add to…** shows a chooser too, of exactly one Work Requirement: a plain list with one row selected rather than a checkable one, since a submission can be added to only one.

**Resize…** shows its dialog even under `-y`/`--yes`, because the dialog is the only place to give the number of nodes.

**Deselect...** also shows a chooser rather than a confirmation. Nothing it does is destructive or irreversible, so it has no **Don't Ask Again** option and its default button is **Deselect**. It is not suppressed by `-y`/`--yes`, because it is the only way to deselect one file and not the others. Accepting it unchanged deselects everything, so it costs a single keypress.

### Confirmation Details

**Nothing matches.** If nothing matches, Commander reports that in the output window and does nothing, rather than showing a dialog.

**The listing fails.** If the listing itself fails, the output window says so and the confirmation asks about the whole scope instead, with no list. Confirming it acts on everything the namespace and tag (or the **Name** pattern) select, as the command would from a terminal. A download whose listing fails fetches the whole pattern, with no chooser.

**Object deletion.** Object deletion is selectable in the same way, with one caveat: the listing shows top-level matches, so unticking works at that level, and a ticked directory is deleted with everything inside it.

**Don't Ask Again.** After **Yes to All (Don't Ask Again)**, that action always applies to everything in scope for the rest of the session.

**Waiting for the listing.** Working out what an action would affect means asking the platform or the object store, which takes a moment.

- **While it happens**, the output window says so, and the eight action buttons in panels 2, 3 and 4 are greyed until it finishes (**Add to…** and **Resize…** among them, since they list their targets the same way).
- **Why the buttons are greyed.** That wait keeps the window responsive rather than freezing it. Without the greying, a second action could be started against a listing that was still being assembled.
- **A click that lands anyway** is refused with a note in the output window, rather than silently ignored.

**Dry runs.** A real object deletion is confirmed, but a dry-run deletion is not, since it changes nothing.

**`--yes`.** Launch with `-y`/`--yes` to disable these confirmation dialogs entirely for the session, in which case every action applies to everything in scope. It also skips the download chooser and downloads everything the path matched: it asks for an unattended session, and an unattended session cannot answer a chooser either. To fetch a subset without being asked, narrow the **Path** field instead.

**`--yes` and Add to….** Launching with `-y`/`--yes` skips the **Add to…** chooser when only one Work Requirement can be added to, and adds to that one. When there are several it refuses and says so, since an unattended session cannot choose and Commander will not choose for it. Narrow the choice to one with the **Name** field.

**Objects with wildcard names.** Objects whose names contain a wildcard character (`*`, `?`, `[`) or a `{{` substitution placeholder cannot be named individually on a command line: `yd data download` and `yd data delete` would expand them and act on whatever they matched instead. So selecting one refuses the whole run and says which names are at fault. Those objects can only be reached with rclone directly.

## Troubleshooting

- **Commander does not open.** Without the `commander` extra, `yd commander` exits saying how to install it; install it as you installed the CLI (`uv tool install "yellowdog-cli[commander]"`, or `uv pip install -U` / `pip install -U "yellowdog-cli[commander]"` in its virtual environment). `yd doctor`'s `Commander` row says whether the extra is installed and loads.
- **On Linux, `Qt cannot start here`.** PyQt6 is installed but a system library Qt needs is missing, which the message names. It also gives the packages to install on Debian and Ubuntu (`libgl1`, `libegl1`, `libglib2.0-0t64`, `libxkbcommon0`, `libdbus-1-3`, `libfontconfig1`); a minimal or container image often lacks them.
- **The Namespace and Tag placeholders stay empty.** Commander reads them with `yd variables`, and says in the Command Output window why it could not:
  - `Error parsing config with 'yd variables' (Exit 3): ...` is the configuration's own error, which `yd doctor -c config.toml` in a terminal shows in full.
  - `Timed out after 10s ...` is a slow first start, retried once on its own.
  - `the Properties field cannot be used` means its quotes do not balance (see [Quoting](#quoting)).
- **A command fails.** Its error is in the Command Output window, below the `Executing:` line that shows the command line and the directory it ran in. Running that command in a terminal, from that directory, reproduces it, and `yd doctor` checks the configuration, credentials and connection the commands share.
- **An action lists nothing.** The listing is by the Namespace and Tag (or the Name pattern) shown at the top, as in [Naming and Matching Assumptions](#naming-and-matching-assumptions): entities named another way are found by giving the **Name** a glob pattern that matches them.
