# Course Hub · 课程助手

[简体中文](README.md) · **English**

Turn course notices into tasks and organize lecture slides and lab materials by course on your Windows PC. Start by pasting a notice and checking the extracted dates and requirements. You can then enable QQ or WeChat notifications, or check public announcements from South China University of Technology (SCUT).

Course Hub uses local rules for Chinese text and needs no cloud model or paid API. It never submits assignments, sends group messages, or downloads group attachments automatically. Group reception, course folders, history checks, university announcements, and startup at sign-in are all off by default.

To replay a synthetic QQ/WeChat stream without opening any accounts or live tasks, run `python -B app.py --offline-replay demo`; use `selfcheck` to verify the archived fixtures and run 128 checks, `notice-audit` for deadline provenance, or `revision-audit` for duplicate/conflicting edits and cancellations. `review-demo --html` renders a static synthetic source-evidence review; `transaction-demo` exercises confirmation, compensation and failure recovery in temporary SQLite. For a deployed installation use the [standalone offline tool entry](tools/REPLAY.md); no live restart is needed.

For public release, inspect the committed history using `python -B tools/publication_check.py` and review the full diff for private data. These diagnostics are not production changes or proof of anonymization. See the [architecture and release roadmap](docs/ARCHITECTURE-TESTING-ROADMAP.md).

## Start with one notice

Use Windows 11 x64, Python 3.14, PowerShell 7, .NET Framework 4.8 reference assemblies, the Windows SDK, and a .NET SDK with Roslyn. The [build script](build.ps1) looks for the compiler and references in the default installation directories. Run these commands from the repository root.

```powershell
python -m pip install -r requirements.txt
.\build.ps1 Receiver.cs Receiver.exe
python -B -X utf8 app.py
```

1. Leave the terminal running and open [Course Hub](http://127.0.0.1:18476/). The service listens only on the local IPv4 loopback address. Keep it off public reverse proxies.
2. Click **粘贴消息** (paste message), enter a course, paste **选修课选课通知，12月26日上午九点至下午四点** into the original notice field, and click **整理消息** (process message). This example from the [date recognition tests](tests/test_extract.py) describes an enrollment window from 9 a.m. to 4 p.m. on December 26. You can substitute a date from your current term.
3. Open [选课 (enrollment)](http://127.0.0.1:18476/?view=enrollment) and check the original text and closing time. For this single clear window the end time should be 16:00. Check **待确认** (needs review) for notices with only a start time, several rounds, tentative dates, or a weekday that conflicts with the date.

The page displays dates in Beijing time. A date-only deadline stays date-only. Before pasting an old notice, replace relative expressions such as “tomorrow” or “next week” with dates. For everyday use, [open_hub.pyw](open_hub.pyw) checks the local service and starts it if needed.

## Choose your sources

Open **接收设置** (reception settings) and enable only the sources you need. Give each course a separate, trusted directory. Avoid selecting an entire drive or a folder that also contains private chats.

| Goal | Setup | Where to check |
| --- | --- | --- |
| Receive new group notices | Enable **自动处理符合规则的群消息**. Enter the course, exact group name, and an optional sender. Leave the sender blank to look for explicit tasks and files from anyone in the group | [监测群聊 (group monitor)](http://127.0.0.1:18476/?view=monitor) shows recent arrivals, suggested groups, and filters |
| Organize slides and lab materials | Add a course folder and click **索引已有文件** to index existing materials. Directory events trigger processing for new files | [资料索引 (materials index)](http://127.0.0.1:18476/?view=files) shows the course, source, versions, and original file |
| Check official announcements | Enable group reception, set up a QQ group or math modeling rule, enable QQ history checks, then select the SCUT website option | [学校官网 (university sites)](http://127.0.0.1:18476/?view=official) lists sources and notice text |
| Find math modeling teams | Enable group messages and **接收队伍缺人通知**. Optionally specify the exact name of one QQ group | [数模招募 (team openings)](http://127.0.0.1:18476/?view=teams) lists the original group, sender, roles, and openings |
| Keep a separate exam schedule | Enter the course, venue or platform, exam times, and source manually. Split morning and afternoon sessions and overnight online exams are supported | In [期末考试 (finals)](http://127.0.0.1:18476/?view=exams), edit, cancel, or restore exams. Update rescheduled exams yourself |

**Notification permissions.** Sign in to QQ or WeChat yourself. Windows grants notification listener access to all notifications. The receiver forwards only candidates from supported apps with matching group names to its local parent process, which filters by title, sender, and content. You can keep Notification Center delivery on while turning banners and sounds off. A group name and notification source cannot authenticate a sender.

**Start at sign-in.** When enabled, `CourseHubLocal` starts `pythonw.exe` at Windows sign-in for the current user, without opening a browser. Disable it on the same page. You still need to sign in to your chat apps.

## Check for missed updates

- **Check the bell.** [Unread updates](http://127.0.0.1:18476/?view=updates) cover tasks, team openings, materials, exams, and announcements. The current list becomes the initial baseline. The tab title shows the unread count. Open details or mark items in bulk to clear the red dot. Read status is shared across local pages and tracked separately from task completion.
- **Check actual arrivals.** The group monitor distinguishes new notifications, historical checks, recovered files, and the local cache. Pasted and imported messages do not count as live arrivals. Notifications can be missed if Windows never receives them, the group is muted, the app is in the foreground, or messages are combined or hidden. Suggested groups retain only clues such as names. Check and save the rule after clicking **预填规则** (prefill rule).
- **Check the original notice.** The page and tab can alert you only to recorded data. Manual title or schedule changes also generate updates. Countdowns, repeated checks, and marking a task complete do not generate duplicate alerts. With the page closed, there are no sounds or system pop-ups. Course Hub compares local records when you reopen it. Tasks created from university announcements retain your reviewed details, so check the original notice for schedule changes.

## Recover missing records

<details>
<summary>Check the last 14 days of QQ notifications or import your own group exports</summary>

Enable group reception, configure at least one QQ group or math modeling rule, and select **回查指定 QQ 群近 14 天的通知**. Checks run when Course Hub starts or when a top-level QQ window appears, is restored, or returns to the foreground. You can also click **立即回查** (check now) in the group monitor. Closely spaced window events are combined. There is no scheduled group polling.

The receiver identifies QQ by process name and reads available notifications through the Windows notification API. In compatibility mode it watches only for Notification Center filename changes. The official API still provides the message text. Course Hub does not read chat or notification databases. Cleared notifications cannot be recovered unless cached. WeChat supports new events only.

[qqcache.py](coursehub/qqcache.py) uses the current Windows user's DPAPI to protect cached QQ notices matching the rules, including text that did not yield a task. The math modeling filter caches only clues about recruitment and closing a search. Items expire 14 days after the original message. Disable history checks and save to clear the cache. Tasks, supporting records, material indexes, and your own files remain separate.

Place your own exports in `data/QQ-import/`. Use one file per configured group, name it after the exact group name, and keep each file at or below 8 MiB. File changes trigger a combined history check.

- In `群全名.txt`, begin each message with a line such as `2026-12-25 10:00:00 老师` and put the body on the following line. Supported encodings are UTF-8, UTF-16 with a byte order mark, and GB18030.
- For `群全名.json` or `群全名.jsonl`, use [ChatLab 0.0.2](https://docs.chatlab.fun/standard/chatlab-format) with platform `qq`, conversation type `group`, and timestamps in integer seconds. Text messages and file messages (`type=4`) with a full filename in `content` are supported.

</details>

<details>
<summary>Recover downloaded materials and check originals and versions</summary>

The [materials index](coursehub/library.py) checks configured folders at startup, after watcher errors, and during QQ history checks. It keeps older materials separate from new assignments. If you overwrite a file at the same path, only its previous record remains. Keep your own copies of originals. Files over 32 MB, scans, and encrypted documents may yield no readable requirements.

Optionally select **补录 Windows「下载」顶层的匹配课件** to recover matching files from the top level of the current user's `Downloads` folder. Pausing group reception also pauses this feature. Subdirectories, links, and temporary files are skipped. The [matching rules](coursehub/delivery.py) accept two cases.

1. A download uniquely matches a pending filename from the past 14 days and still meets the group and sender rules. A numbered suffix in parentheses added during download is allowed.
2. Exactly one complex analysis course is configured, with no sender restriction. The filename contains a chapter number, a complex analysis topic in English, the word English, and a courseware extension. The recorded source is a local download only.

If exactly one course directory matches, Course Hub keeps the download and saves a verified copy without overwriting a different version of the same name. Otherwise it links to the original path. Separately mapped shared inboxes process only filenames already recorded for that platform. See **资料补查** for the latest results. Renamed files or attachments that have not been downloaded may be missed. Save available materials in the course's own directory.

</details>

<details>
<summary>Check the scope of SCUT announcements and math modeling recruitment</summary>

The [announcement rules](coursehub/school.py) target the 2025 undergraduate intake. They cover 10 public sections across SCUT's undergraduate, future technology, Guangzhou International Campus, student affairs, financial aid, and mathematics sites. The service checks the first 60 undergraduate notices and the first listing page of each section. The usual lookback is 21 days, with 14 days for enrollment, 40 for finals, and 60 for math modeling. Each run checks up to 10 matching articles in full.

Website checks follow QQ history events and reuse successful results for 10 minutes. Click **立即回查** to check again. Requests visit only predefined paths on the university sites and include no account details, group names, or messages. The service skips attachments and registration links. Failed sources are flagged separately. Some enrollment, exam, and math modeling notices go to the review queue. Add other notices manually as needed. Page changes, attachments, or multiple time windows can cause missed details.

Without an exact group name, the [team recruitment rules](coursehub/teams.py) look for signals such as 数学建模 or 数模 in the group title. Duplicate posts by the same sender in the same group are merged within a day. A closing message can update a uniquely matching post within 7 days. Check duplicate nicknames and ambiguous wording by hand. Course Hub never contacts the sender.

</details>

## Local data, APIs, and tests

The database and rotating logs are in `data/` by default. Stop the service before copying the entire directory for migration. Protect the files as you would a chat history and avoid running under a shared Windows account. If the page will not open, check `data/run.log`, the startup entry, and port `18476`.

| What to investigate | Where to look |
| --- | --- |
| Missing Windows file events or group notices | [Receiver.cs](Receiver.cs) receives system events, the [runtime](coursehub/runtime.py) filters and dispatches them, and the [group monitor](coursehub/monitor.py) records actual arrivals |
| Notices that did not become tasks | [Extraction rules](coursehub/extract.py) parse tasks, extensions, and cancellations. [Local storage](coursehub/core.py) manages SQLite transactions. [Unread rules](coursehub/updates.py) detect content changes |
| Differences between the page and stored data | [app.py](app.py) provides the HTTP API and event stream for the [local interface](ui/). The page calculates countdowns locally |
| Results after a rule change | [tests/](tests/) covers extraction, file indexing, group monitoring, history recovery, and runtime behavior |

<details>
<summary>Local API and optional OneBot event source</summary>

Standard write endpoints check the local origin and require the `X-Course-Hub: 1` header.

- `GET /api/state` returns `unread`, `exams`, and the latest `catchup`. The `catchup.materials` field records file recovery results. `POST /api/read` accepts up to 1,000 `tokens` at a time and applies only to content versions that still match.
- `POST /api/recheck` runs a manual check. `POST /api/school` accepts only announcement IDs from the latest list.
- For `POST /api/exam`, supply `start`, `end`, and optional `pause` and `resume` in `YYYY-MM-DD HH:MM` format. Set `mode` to `exam` or `window`. Updates to an existing exam require its `id` and original `revision`.
- If you already run a private QQ event source, send events to the local `POST /onebot/event` endpoint with `Authorization: Bearer <密钥>`. Replace the placeholder with the configured `bridge_key`. Requests are rejected when no key is set, which is the default. Supply the matching full group name or configure the rule with a group number.

</details>

Run `python -B -X utf8 -m unittest -v` from the repository root. Tests use isolated temporary data. Build `Receiver.exe` first for the Windows directory event test. To test importing originals, set `COURSEHUB_TEST_INDEX` to a trusted local index of teaching materials.

## References and license

Course Hub uses the [Windows notification listener](https://learn.microsoft.com/en-us/windows/apps/develop/notifications/app-notifications/notification-listener), [filesystem events](https://learn.microsoft.com/en-us/dotnet/api/system.io.filesystemwatcher), and [pypdf](https://github.com/py-pdf/pypdf). The listener design, task structure, and material organization draw on [WinToastRelay](https://github.com/RavelloH/WinToastRelay), [群务台](https://github.com/ExpertKT/notice-hub), and [CyberTechRep](https://github.com/lukeyancn/CyberTechRep), respectively. Course Hub implements reception and classification itself. It includes no copied application code from those projects and does not require their clients.

Code and documentation by S4kuzy0 are licensed under [MITNC-1.0 (MIT + NO CLAUDE)](LICENSE). Third-party dependencies keep their own licenses. Imported courseware, notices, and other user materials are outside the scope of this license.
