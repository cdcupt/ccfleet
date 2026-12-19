# CC Fleet for Windows 0.2.3

Pair Gemini directly in PowerShell and open a Windows project in your terminal or in T3. File access, project skills and approved commands use that project on Windows. Fleet runs the subscription service. You do not need a Mac, WSL, a mapped directory or an SSH account. The app uses Windows OpenSSH internally through the Fleet broker.

Claude Code, OpenRouter and separately billed text-only API chat have their own gateway setup.

## Get the portable app

Starting with 0.2.1, installation, pairing and connections detect the Windows component in System32 and the standalone [Win32-OpenSSH installation](https://github.com/PowerShell/Win32-OpenSSH/wiki/Install-Win32-OpenSSH) in Program Files. The client prefers a complete pair in System32, then Program Files. It does not search PATH or your project. Run this in PowerShell. Check that at least one line says True for both tools in the same folder.

```powershell
py -3 --version
@([Environment]::SystemDirectory, [Environment]::GetFolderPath('ProgramFiles')) | ForEach-Object {
    $dir = Join-Path $_ 'OpenSSH'
    [pscustomobject]@{
        Folder = $dir
        SSH = Test-Path -LiteralPath (Join-Path $dir 'ssh.exe') -PathType Leaf
        Keygen = Test-Path -LiteralPath (Join-Path $dir 'ssh-keygen.exe') -PathType Leaf
    }
}
```


Use Windows 11 x64, Python 3.9 or later with the Python launcher and the Windows OpenSSH Client with SSH signature verification. Native Claude Code is required for Claude and OpenRouter. The client recognizes the default user install and the npm package under the current user's roaming profile. There is no installer, administrator prompt, PATH edit or automatic update.

Get the three assets from [the Windows release](https://github.com/cdcupt/ccfleet/releases/tag/windows-v0.2.3). Fetch the verifier from this repository at the same version. Use a new folder. The first verification trusts the repository's HTTPS distribution of the verifier and its pinned public key.

```powershell
. {
    $folder = Join-Path $HOME 'CCFleet-Windows-0.2.3'
    if (Test-Path $folder) { throw 'Choose an empty folder for this version.' }
    New-Item -ItemType Directory -Path $folder -ErrorAction Stop | Out-Null
    $source = 'https://github.com/cdcupt/ccfleet/releases/download/windows-v0.2.3'
    foreach ($file in 'ccfleet-windows-0.2.3.pyz', 'SHA256SUMS', 'SHA256SUMS.sig') {
        Invoke-WebRequest -UseBasicParsing "$source/$file" -OutFile (Join-Path $folder $file) -ErrorAction Stop
    }
    $verify = 'https://raw.githubusercontent.com/cdcupt/ccfleet/windows-v0.2.3/windows/verify.py'
    Invoke-WebRequest -UseBasicParsing $verify -OutFile (Join-Path $folder 'verify.py') -ErrorAction Stop
    py -3 -I "$folder\verify.py"
    if (-not $? -or $LASTEXITCODE -ne 0) { throw 'Stop. Signature verification failed.' }
    function ccfleet { py -3 -I "$HOME\CCFleet-Windows-0.2.3\ccfleet-windows-0.2.3.pyz" @args }
    ccfleet --version
    ccfleet doctor --online
}
```

This PowerShell function lasts for the current terminal. Run the function line again in each new terminal. If the verifier fails, stop and do not launch the download. For another folder, adjust the function path. Keep the previous verified folder when upgrading. To roll back, point the function at the earlier verified application. Windows has its own release line. The signed Linux and Mac update channel stays separate.

## Pair Gemini on Windows

Confirm the version reads `CC Fleet Windows 0.2.3`. Get a fresh Gemini setup code from the subscription page or the person who assigned your access. In an interactive PowerShell terminal run the first command, paste the entire code at the hidden prompt and press Enter. Never paste it into chat, a command argument or T3. Use an existing local project folder in place of the example.

```powershell
ccfleet pair gemini
Set-Location 'C:\Projects\demo'
ccfleet gemini
```

Use `/workspace` to check the folder, `/access` for the permissions offered by this service, `/skills` to list project skills and `/model` to list offered models. Invoke `skills/ai-commit/SKILL.md` with `$ai-commit` in the conversation. Type `/exit` to leave. To switch folders, start a new conversation in the other folder. Pairing saves a user-bound DPAPI profile and an OpenSSH device identity under `%LOCALAPPDATA%\CCFleet\Windows`. Use `ccfleet pair gemini --replace` only when replacing a pairing. The previous device stays registered until retired separately.

### T3 on the same Windows computer

Run these commands in the terminal where you defined the function. Copy the first result into the local ACP provider's executable field. Use the second result as the app path. T3 must launch the provider under the paired Windows account.

```powershell
py -3 -I -c "import sys; print(sys.executable)"
Join-Path $HOME 'CCFleet-Windows-0.2.3\ccfleet-windows-0.2.3.pyz'
```

Pass four separate arguments, replacing the example path with the second result.

```text
-I
C:\Users\Example\CCFleet-Windows-0.2.3\ccfleet-windows-0.2.3.pyz
gemini
--acp
```

Upgrading from a previous release? Keep the previous folder. After verification, update the app path in T3 and start a new thread. Existing pairing on the same Windows account can be reused. Existing threads may still run the older client.

### If T3 cannot open an ACP session

Check that T3 runs on the same Windows machine and under the same account that completed pairing. Check the Python executable, the versioned application path and the four separate arguments. Use a normal local project directory. Keep any working thread open. If a new thread is busy or times out, retry just that thread later. Real capacity depends on the service. A failed open releases its local place.

If Windows reports a profile protection error, use PowerShell in the signed-in Windows desktop session. The client checks local protection before requesting a setup code. Avoid replacing an existing pairing just to troubleshoot a startup error. Do not send codes, local paths or unredacted logs to support.

Open a trusted project on a fixed local drive. Start a new thread and check `/workspace`. Home, system folders, junctions and network paths are unsuitable for project tools. Up to two independent threads can run when the subscription has capacity. If busy, keep the existing thread open and retry later.

Gemini can read ordinary project files. Each edit, folder creation, test and supported PowerShell command requires approval. Commands run as your Windows user and can access files beyond the folder. Review the command first. Windows has no persistent `--full-access` grant. Prompts, file content and command output can reach Fleet and Gemini. Keep sensitive data out. The provider emits ACP tool calls and updates for local work, including the proposed command, approval status, output and exit code. The editor decides which details to display. Private model reasoning is unavailable. There is no automatic API fallback.

Since 0.2.2, actual operations appear without a placeholder tool for the model request. The final command event includes the command, output and exit code. Windows line endings display as line breaks. Output over the client limit is marked as truncated. When the editor collapses details, send these as plain messages in the same thread or use them at the Gemini prompt.

- `/activity` lists the last 32 local operations from the most recent model turn in this session, including declined commands and exit codes. It does not repeat file contents or command output.
- `/files` or `/files src` counts visible files and folders locally without a model request. It skips protected entries, counts one level and reports partial scans at the limit.

These commands do not grant extra capabilities. The client does not run the native Antigravity interface, import personal skills from another machine or add web search.

## Claude Code and OpenRouter

In [Your slots](https://ccfleet.io/account), choose a Fleet gateway connection for your own slots. Run `ccfleet setup` in an interactive Windows terminal. Supply the Fleet connection key at the hidden prompt. Keep pairing codes and provider credentials out of this prompt. Setup checks the route and saves the validated connection using Windows current-user DPAPI under `%LOCALAPPDATA%\CCFleet\Windows`. The two provider profiles are separate. Setup replaces the matching local profile. Removing or replacing a local profile does not revoke a key on the service.

```powershell
ccfleet status
ccfleet list --remote
ccfleet use slot-1234
ccfleet use pool
ccfleet claude --check
ccfleet start --project "$HOME\Projects\example"
ccfleet claude --permission-mode plan
ccfleet claude --continue
ccfleet sessions
ccfleet claude --bare --print 'Summarize the supplied text.'
```

Use an ID from `list`. It shows the gateway selection. Add `--slot ID` to pin one command. `start` opens Claude directly. Session selection, tool approvals, history, local skills and project trust belong to native Claude. `--bare --print` disables tools and session persistence. Settings and routing apply only to the child. A loopback relay checks a per-launch random token and forwards Messages requests to the fixed HTTPS endpoint. The child does not receive the Fleet key. Prompts and tool results can include project content and travel through Fleet to the selected provider. Choose trusted projects.

For OpenRouter, use `ccfleet setup --openrouter` with a separate Fleet OpenRouter connection, then `ccfleet openrouter --check` or `ccfleet openrouter-images --check`. Launch with `--model vendor/model`. Usage may incur balance charges. Existing integrations can provide the matching `CCFLEET_GATEWAY_TOKEN` or `CCFLEET_OPENROUTER_TOKEN` through a trusted process environment instead of saving it. Keep keys out of command arguments, source control and logs.

## Optional API chat and existing remote projects

**API chat on Windows** uses an explicit API model grant on the gateway. Check `ccfleet status` for `api_models`. In T3's local ACP provider, set the command to the absolute Python executable and pass the following as distinct arguments. Replace the example path and choose an offered model. Configure the same Windows account that ran setup.

```text
-I
C:\Users\Example\CCFleet-Windows-0.2.3\ccfleet-windows-0.2.3.pyz
acp
--model
fleet-gemini
```

`fleet-gpt` is also supported when offered. This route may incur API charges. It accepts plain text, keeps two independent conversation histories in memory and rejects automatic model changes. It has no file, skill, shell, image or MCP access. `/workspace` and `/access` are local status commands. Cancellation stops waiting locally. An already submitted request can still incur charges.

**Optional remote Mac project** uses an existing trusted SSH alias and the paired Mac's signed client. The target must already have a verified host key and noninteractive SSH access. Use a Mac you control. No host is selected automatically. For a terminal session, use this command.

```powershell
ccfleet host work-mac --cwd /Users/example/Projects/demo -- gemini --editor
```

For T3, use the same first two arguments as above, followed by the following arguments individually. The mapping accepts only the specified Windows folder for new sessions. The **actual working copy is on the Mac**. Review and approve changes there. No files are copied or synchronized. Per-session commands, including `/workspace`, follow that host's own grants.

```text
host
work-mac
--cwd
/Users/example/Projects/demo
--map-local
C:\Projects\demo
--
gemini
--acp
```

The Mac route retains that client's model controls, project skills, approvals, slot capacity and execution limits. Native Antigravity desktop windows, Ghostty, OS trust, pairing and full-access grants remain on their originating host. The Windows client does not emulate a Mac slot.

## Other command families

| Workflow | How to run it |
|---|---|
| Local Claude, interactive sessions, continuation, plan mode, print, slot choice and API models | Native Windows gateway |
| Fleet OpenRouter text and image input | Native Windows gateway with the matching Fleet connection |
| Legacy host pairing, SSH bridge, remote terminal, named remote sessions, inventory search and account-specific setup | Use the installed signed client in WSL or on a trusted host |
| Snapshots, live folders, background jobs, MCP, preferences, diagnostics and app launchers | Use the signed client on the machine that owns the project, history and tools |
| Windows host acting as a Fleet worker, Windows-native Mac sandbox or Finder launcher | Unavailable in this client release |

For an existing Linux distribution with the [signed terminal client](https://github.com/cdcupt/ccfleet#quick-start) at `~/.local/bin/ccfleet`, use `ccfleet wsl --distro Ubuntu --cwd /home/example/project -- claude`. For host-owned sessions, try `ccfleet host work-mac -- list`. These commands delegate to the installed client with its own configuration. Keep Linux work in the [WSL filesystem](https://learn.microsoft.com/windows/wsl/filesystems). Neither command installs or pairs a service. Host commands and arguments can appear in process listings. Use interactive prompts for sensitive input.

## Build and test

From the source root, run the following with a fresh output folder. Only the application modules are packaged. The fixture endpoints and diagnostics stay outside the release.

```powershell
py -3 -I windows\test_windows.py
py -3 -I windows\build.py dist
py -3 -I windows\test_acp.py dist\ccfleet-windows-0.2.3.pyz
py -3 -I windows\test_gemini.py dist\ccfleet-windows-0.2.3.pyz
py -3 -I windows\test_sessions.py dist\ccfleet-windows-0.2.3.pyz
py -3 -I windows\local_messages.py
```

The last smoke test requires an installed Windows Claude Code. It uses only synthetic test strings, an isolated temporary profile, disabled tools and loopback fixtures. It does not measure provider availability or billing.

The [release check](check_release.py) rebuilds the exact application, verifies the release signature, tests ACP stdio, and rejects both modified bytes and substituted checksums. Run `py -3 -I windows\check_release.py --published` from the corresponding tagged source to compare all three public downloads. The check uses a temporary folder and does not start a model session.
