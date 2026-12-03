# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the secure-update adapter without starting Kodi or the OS manager."""
from pathlib import Path
import queue
import subprocess
import sys
import types
import unittest
from unittest.mock import MagicMock, Mock, patch

STRINGS = {32500:"CB1 Software Update",32510:"Release",32511:"Pre-release",
           32512:"Rollback",32516:"Failed",32523:"Stop playback before installing",
           32534:"Installed",32538:"Rejected",32539:"Unavailable"}
player=Mock()
sys.modules['xbmc']=types.SimpleNamespace(Player=lambda:player, log=Mock(), LOGWARNING=2)
sys.modules['xbmcgui']=types.SimpleNamespace(Dialog=lambda:Mock())
sys.modules['oe']=types.SimpleNamespace(_=lambda number:STRINGS.get(number,str(number)))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'resources/lib'))
from cb1_update import SoftwareUpdate,label

class SoftwareUpdateTests(unittest.TestCase):
    def setUp(self):
        self.update=SoftwareUpdate()
        self.update.run=Mock(return_value={'current':{'id':'CB1-R1.4.0'},'ready':None,'pending':None})
        player.isPlaying.return_value=False

    def test_one_dropdown_and_release_status(self):
        settings=self.update.menu()['update']['settings']
        self.assertEqual(list(settings),['CurrentVersion','CheckUpdates','Version','Status','Cleanup'])
        self.assertEqual(label({'version':'CB1-R1.4.0','preview':False,'action':'update','reason':''}), 'CB1-R1.4.0 — Release')
        self.assertEqual(label({'version':'CB1-R1.4.1-RC1','preview':True,'action':'rollback','reason':''}), 'CB1-R1.4.1-RC1 — Pre-release · Rollback')

    def test_manager_diagnostics_are_localized_in_the_ui(self):
        entry = {"version": "CB1-R1.4.0", "preview": False, "action": "", "reason": "Already installed"}
        self.assertEqual(label(entry), "CB1-R1.4.0 — Release · Installed")
        entry["reason"] = "Unrecognized manager error"
        self.assertEqual(label(entry), "CB1-R1.4.0 — Release · Unavailable")
        self.update.run.return_value["pending"] = {"state": "rejected", "detail": "Raw diagnostic"}
        self.assertEqual(self.update.menu()["update"]["settings"]["Status"]["value"], "Rejected")
        self.update.error(ValueError("Raw exception"))
        self.update.dialog.ok.assert_called_once_with("CB1 Software Update", "Failed")

    def test_install_not_possible_while_playing(self):
        player.isPlaying.return_value=True
        self.update.install('CB1-R1.4.1','update')
        self.update.run.assert_not_called()
        self.update.dialog.ok.assert_called_once()

    def test_install_check_repeated_after_confirmation(self):
        player.isPlaying.side_effect=[False,True]
        self.update.dialog.yesno.return_value=True
        try:
            self.update.install('CB1-R1.4.1','update')
            self.update.run.assert_not_called()
        finally: player.isPlaying.side_effect=None

    def test_manager_protocol_is_utf8_under_an_ascii_locale(self):
        manager = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(bytes.fromhex(sys.argv[1]))",
                   '{"notes": "LibreELEC × CB1 · 你好"}\n'.encode("utf-8").hex()]
        real_popen = subprocess.Popen

        def start_manager(*args, **kwargs):
            kwargs.setdefault("encoding", "ascii")
            return real_popen(manager, **kwargs)

        with patch("cb1_update.subprocess.Popen", side_effect=start_manager), \
                patch("cb1_update.queue.Queue", return_value=TimeoutQueue()):
            result = SoftwareUpdate().run("catalogue")
        self.assertEqual(result["notes"], "LibreELEC × CB1 · 你好")

    def test_pipe_read_failure_reaches_the_caller(self):
        process = Mock()
        process.stdout = MagicMock()
        process.stdout.__enter__.return_value.__iter__.side_effect = OSError("test read failure")
        process.wait.return_value = 0
        process.poll.return_value = 0
        with patch("cb1_update.subprocess.Popen", return_value=process), \
                patch("cb1_update.queue.Queue", return_value=TimeoutQueue()):
            with self.assertRaisesRegex(ValueError, "test read failure"):
                SoftwareUpdate().run("catalogue")


class TimeoutQueue(queue.Queue):
    def get(self, block=True, timeout=None):
        try:
            return super().get(block, 2)
        except queue.Empty as error:
            raise TimeoutError("Reader never signalled completion") from error


if __name__=='__main__':unittest.main()
