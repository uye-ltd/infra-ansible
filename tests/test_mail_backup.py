"""The nightly mail backup, with a fake Docker and a temporary disk."""
import io
import os
import re
import stat
import subprocess
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

FILES = Path(__file__).resolve().parents[1] / 'roles/uye_deploy/files'
METRIC = 'uye_mail_server_backup_newest_timestamp_seconds'


def archive(*names):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode='w') as tar:
        for name in names:
            info = tarfile.TarInfo(name)
            info.size = 3
            tar.addfile(info, io.BytesIO(b'abc'))
    return data.getvalue()


GOOD = archive('mail/uye.rocks/admin/cur/1', 'mail-state/tls/key.pem')


class MailBackupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.disk, self.bin, self.metrics = (self.root / name for name in ('data', 'bin', 'metrics'))
        for path in (self.disk, self.bin, self.metrics):
            path.mkdir()
        self.target = self.disk / '.mail-backups'
        text = (FILES / 'uye-mail-server-backup').read_text()
        for old, new in (('disk=/data\n', f'disk={self.disk}\n'), ('/var/lib/node-exporter/', f'{self.metrics}/')):
            self.assertEqual(text.count(old), 1)
            text = text.replace(old, new)
        self.script = self.root / 'backup'
        self.script.write_text(text)
        self.fake('chown', f'echo "$@" >> {self.root}/owner')

    def fake(self, name, body):
        (self.bin / name).write_text(f'#!/bin/sh\n{body}\n')
        (self.bin / name).chmod(0o755)

    def run_backup(self, data=GOOD, rc=0, mounted=True):
        (self.root / 'stream').write_bytes(data)
        self.fake('docker', f'echo "$@" > {self.root}/argv; cat {self.root}/stream; exit {rc}')
        self.fake('mountpoint', f'[ "$*" = "-q {self.disk}" ] && exit {0 if mounted else 1}')
        return subprocess.run(['bash', str(self.script)], capture_output=True, text=True,
                              env={'PATH': f"{self.bin}:{os.environ['PATH']}"})

    def old(self, days, name):
        self.target.mkdir(mode=0o700, exist_ok=True)
        path = self.target / name
        path.write_text('old')
        os.utime(path, (time.time() - days * 86400,) * 2)
        return path

    def metric(self):
        return int(re.search(rf'^{METRIC} (\d+)$', (self.metrics / 'uye-mail-server-backup.prom').read_text(), re.M)[1])

    def test_a_good_backup_is_private_complete_and_visible(self):
        self.target.mkdir(mode=0o755)  # as Docker makes the mount point of filebrowser
        result = self.run_backup()
        self.assertEqual(result.returncode, 0, result.stderr)
        path, = self.target.iterdir()
        self.assertRegex(path.name, r'^uye-mail-server-\d{8}T\d{6}Z\.tar\.gz$')
        with tarfile.open(path) as tar:
            self.assertIn('mail-state/tls/key.pem', tar.getnames())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o700)
        self.assertEqual((self.root / 'owner').read_text().strip(), f'root:root {self.target}')
        self.assertEqual((self.root / 'argv').read_text().strip(),
                         'exec uye-mail-server-uye-mail-server-1 mail-server backup')
        self.assertLess(abs(time.time() - self.metric()), 60)
        # The collector is another user.
        self.assertEqual(stat.S_IMODE((self.metrics / 'uye-mail-server-backup.prom').stat().st_mode), 0o644)

    def test_a_bad_archive_is_an_error_and_keeps_every_old_one(self):
        old = self.old(30, 'uye-mail-server-20260101T033000Z.tar.gz')
        for name, data, rc in (('empty', b'', 0), ('failed', GOOD, 1), ('no state', archive('mail/x'), 0),
                               ('cut', GOOD[:700], 0), ('not an archive', b'x' * 2000, 0)):
            with self.subTest(name):
                self.assertNotEqual(self.run_backup(data, rc).returncode, 0)
                self.assertEqual(list(self.target.iterdir()), [old])
                self.assertEqual(self.metric(), 0)  # never worked

    def test_a_failure_keeps_the_time_of_the_last_success(self):
        self.assertEqual(self.run_backup().returncode, 0)
        path = self.metrics / 'uye-mail-server-backup.prom'
        path.write_text(f'{METRIC} 123\n')
        self.assertNotEqual(self.run_backup(rc=1).returncode, 0)
        self.assertEqual(self.metric(), 123)

    def test_only_own_archives_older_than_14_days_are_removed(self):
        gone = [self.old(14.1, 'uye-mail-server-20260101T033000Z.tar.gz'), self.old(0, '.partial.killed')]
        kept = [self.old(13.9, 'uye-mail-server-20260102T033000Z.tar.gz'), self.old(99, 'other.tar.gz')]
        self.assertEqual(self.run_backup().returncode, 0)
        self.assertEqual([path.exists() for path in gone + kept], [False, False, True, True])

    def test_nothing_is_written_without_the_disk_or_through_a_link(self):
        result = self.run_backup(mounted=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not mounted', result.stderr)
        self.assertEqual(list(self.disk.iterdir()), [])
        elsewhere = self.root / 'elsewhere'
        elsewhere.mkdir()
        self.target.symlink_to(elsewhere)
        self.assertNotEqual(self.run_backup().returncode, 0)
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_the_units_run_the_installed_script_every_night(self):
        self.assertIn('ExecStart=/usr/local/libexec/uye-mail-server-backup\n',
                      (FILES / 'uye-mail-server-backup.service').read_text())
        self.assertIn('OnCalendar=*-*-* 03:30:00\n', (FILES / 'uye-mail-server-backup.timer').read_text())


if __name__ == '__main__':
    unittest.main()
