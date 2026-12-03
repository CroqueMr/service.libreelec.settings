# SPDX-License-Identifier: GPL-2.0-or-later
"""Native LibreELEC settings adapter for the authenticated CB1 updater."""
import json
from pathlib import Path
import queue
import subprocess
import threading

import xbmc
import xbmcgui
import oe

MANAGER = "/usr/bin/cb1-update-manager"
BUILD = Path("/usr/share/cb1-update/build.json")

REASON_IDS = {
    "Unsupported update protocol": 32530,
    "Below security floor": 32531,
    "Recovery policy must authorize the new security epoch": 32532,
    "Revoked release": 32533,
    "Already installed": 32534,
}
PENDING_IDS = {"request": 32535, "installing": 32536, "installed": 32537, "rejected": 32538}


def unavailable(entry):
    return oe._(REASON_IDS.get(entry["reason"], 32539))


def log_detail(detail):
    xbmc.log(f"CB1 Software Update: {detail}", xbmc.LOGWARNING)


def pending_status(pending):
    if pending.get("detail"):
        log_detail(pending["detail"])
    return oe._(PENDING_IDS.get(pending.get("state"), 32517))


def label(entry):
    status = oe._(32511 if entry["preview"] else 32510)
    text = f'{entry["version"]} — {status}'
    if entry["action"] == "rollback":
        text += " · " + oe._(32512)
    if entry["reason"]:
        text += " · " + unavailable(entry)
    return text


class SoftwareUpdate:
    def __init__(self):
        self.heading = oe._(32500)
        self.dialog = xbmcgui.Dialog()

    def run(self, *args, progress=False):
        proc = subprocess.Popen([MANAGER, *args], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, encoding="utf-8", bufsize=1)
        messages = queue.Queue()

        def read_output():
            try:
                with proc.stdout as output:
                    for line in output:
                        try:
                            messages.put(json.loads(line))
                        except ValueError:
                            messages.put({"error": line.strip()[:500]})
            except (OSError, UnicodeError) as error:
                messages.put({"error": str(error)})
            finally:
                messages.put(None)
        threading.Thread(target=read_output, daemon=True).start()
        dlg = xbmcgui.DialogProgress() if progress else None
        result = {}
        cancelled = False
        try:
            if dlg:
                dlg.create(self.heading, oe._(32513))
            while True:
                if dlg and dlg.iscanceled():
                    cancelled = True
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    break
                try:
                    message = messages.get(timeout=.1)
                except queue.Empty:
                    continue
                if message is None:
                    break
                if not isinstance(message, dict):
                    continue
                if "progress" in message:
                    if dlg:
                        dlg.update(message["progress"], oe._(32514))
                elif "stage" in message:
                    if dlg:
                        dlg.update(100, oe._(32515))
                else:
                    result = message
            code = proc.wait(timeout=10)
            if cancelled:
                return None
            if code or "error" in result:
                raise ValueError(result.get("error", oe._(32516)))
            return result
        finally:
            if dlg:
                dlg.close()
            if proc.poll() is None:
                proc.terminate()

    def error(self, error):
        log_detail(error)
        self.dialog.ok(self.heading, oe._(32516))

    def menu(self):
        current = ""
        status = oe._(32517)
        try:
            state = self.run("status")
            current = state["current"]["id"]
            if state.get("ready"):
                status = oe._(32518)
            if state.get("pending"):
                status = pending_status(state["pending"])
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            log_detail(error)
            status = oe._(32516)
        return {"update": {"order": 1, "name": 32500, "settings": {
            "CurrentVersion": {"order": 1, "name": 32501, "value": current,
                               "type": "button", "action": "cb1_status"},
            "CheckUpdates": {"order": 2, "name": 32502, "value": oe._(32503),
                             "type": "button", "action": "cb1_refresh"},
            "Version": {"order": 3, "name": 32504, "value": oe._(32505),
                        "type": "button", "action": "cb1_versions"},
            "Status": {"order": 4, "name": 32506, "value": status,
                       "type": "button", "action": "cb1_status"},
            "Cleanup": {"order": 5, "name": 32527, "value": "",
                        "type": "button", "action": "cb1_cleanup"},
        }}}

    def refresh(self):
        try:
            data = self.run("refresh", progress=True)
            if data is not None:
                count = sum(bool(entry["action"]) for entry in data["entries"])
                self.dialog.ok(self.heading, oe._(32519).format(count=count))
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            self.error(error)

    def versions(self):
        try:
            try:
                data = self.run("catalogue")
            except (OSError, ValueError):
                data = self.run("refresh", progress=True)
            if data is None:
                return
            entries = sorted(data["entries"], key=lambda entry: entry["sequence"], reverse=True)
            if not entries:
                self.dialog.ok(self.heading, oe._(32520))
                return
            choice = self.dialog.select(oe._(32504), [label(entry) for entry in entries])
            if choice < 0:
                return
            entry = entries[choice]
            if not entry["action"]:
                self.dialog.ok(self.heading, unavailable(entry))
                return
            size = entry["archive_bytes"] / 1024**2
            detail = f'{label(entry)}\n{size:.0f} MiB\n{oe._(32521)}\n\n{entry["notes"]}'
            state = self.run("status")
            ready = state.get("ready")
            if not ready or ready != {"id": entry["id"], "action": entry["action"]}:
                if not self.dialog.yesno(self.heading, detail + "\n\n" + oe._(32522)):
                    return
                result = self.run("download", entry["id"], entry["action"], progress=True)
                if result is None:
                    return
            self.install(entry["id"], entry["action"])
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            self.error(error)

    def install(self, selected, action):
        if xbmc.Player().isPlaying():
            self.dialog.ok(self.heading, oe._(32523))
            return
        prompt = oe._(32524).format(version=selected)
        if action == "rollback":
            prompt = oe._(32525).format(version=selected)
        if self.dialog.yesno(self.heading, prompt):
            if xbmc.Player().isPlaying():
                self.dialog.ok(self.heading, oe._(32523))
                return
            self.run("confirm", selected, action)

    def cleanup(self):
        try:
            if self.dialog.yesno(self.heading, oe._(32528)):
                result = self.run("clean", progress=True)
                if result is not None:
                    self.dialog.ok(self.heading, oe._(32529).format(size=result["freed_bytes"] / 1024**2))
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            self.error(error)

    def status(self):
        try:
            state = self.run("status")
            ready = state.get("ready")
            pending = state.get("pending")
            if pending:
                detail = pending_status(pending)
                if pending.get("state") in ("rejected", "installing"):
                    if self.dialog.yesno(self.heading, detail + "\n\n" + oe._(32526)):
                        self.run("discard")
                else:
                    self.dialog.ok(self.heading, detail)
            elif ready:
                self.install(ready["id"], ready["action"])
            else:
                self.dialog.ok(self.heading, f'{state["current"]["id"]}\n{oe._(32517)}')
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            self.error(error)
