import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
import stat
import struct
import warnings
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('sparkle_install', SCRIPTS / 'sparkle-install.py')
sparkle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sparkle)


class SparkleInstallTests(unittest.TestCase):
    def run_install(self, results=(), transaction=(), active=True, maintenance=False):
        calls = []
        queue = list(results)
        transactions = list(transaction)

        def fake_run(command, **kwargs):
            calls.append(command)
            result = queue.pop(0) if queue else subprocess.CompletedProcess(command, 0)
            if result.stdout is None:
                result.stdout = '{"ok": true}'
            return result

        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(sparkle, 'TMPDIR', temporary), \
                patch.object(sparkle, 'safe_root_path'), \
                patch.object(sparkle, 'trusted_uid', return_value=501), \
                patch.object(sparkle, 'validate_release', return_value=Path(temporary) / 'release'), \
                patch.object(sparkle, 'status', return_value=active), \
                patch.object(sparkle, 'run', side_effect=fake_run), \
                patch.object(sparkle, 'transaction_exists', side_effect=lambda: transactions.pop(0) if transactions else False):
            if maintenance:
                script = Path(temporary) / 'release/scripts/reauthorize-update.py'
                script.parent.mkdir(parents=True)
                script.touch()
            result = sparkle.install(Path(temporary) / 'release.zip')
        return result, calls

    def test_success_stops_applies_checks_and_restores_connection(self):
        result, calls = self.run_install()
        self.assertEqual(result, 0)
        self.assertEqual([call[-2:] for call in calls if call[-2] in ('--apply', '--check')],
                         [['--apply', '501'], ['--check', '501']])
        self.assertEqual([call[-1] for call in calls if call[-1] in ('stop', 'start')], ['stop', 'start'])

    def test_apply_failure_restores_after_updater_rollback(self):
        result, calls = self.run_install([subprocess.CompletedProcess([], 0),
                                          subprocess.CompletedProcess([], 1)], [False])
        self.assertNotEqual(result, 0)
        self.assertEqual(calls[-1][-1], 'start')
        self.assertFalse(any('--check' in call for call in calls))

    def test_stop_failure_does_not_apply_and_attempts_restore(self):
        result, calls = self.run_install([subprocess.CompletedProcess([], 0, '{"ok": false}')])
        self.assertNotEqual(result, 0)
        self.assertFalse(any('--apply' in call for call in calls))
        self.assertEqual(calls[-1][-1], 'start')

    def test_check_failure_reports_failure_and_restores(self):
        result, calls = self.run_install([subprocess.CompletedProcess([], 0),
                                          subprocess.CompletedProcess([], 0),
                                          subprocess.CompletedProcess([], 1)])
        self.assertNotEqual(result, 0)
        self.assertEqual(calls[-1][-1], 'start')

    def test_unfinished_transaction_suppresses_restart(self):
        result, calls = self.run_install([subprocess.CompletedProcess([], 0),
                                          subprocess.CompletedProcess([], 1)], [False, True])
        self.assertNotEqual(result, 0)
        self.assertFalse(any(call[-1] == 'start' for call in calls))

    def test_zero_exit_with_false_stop_result_does_not_apply(self):
        result, calls = self.run_install([subprocess.CompletedProcess([], 0, '{"ok": false}')])
        self.assertNotEqual(result, 0)
        self.assertFalse(any('--apply' in call for call in calls))
        self.assertEqual(sum(call[-1] == 'start' for call in calls), 1)

    def test_failed_restart_is_reported_without_retry(self):
        result, calls = self.run_install([subprocess.CompletedProcess([], 0),
                                          subprocess.CompletedProcess([], 0),
                                          subprocess.CompletedProcess([], 0),
                                          subprocess.CompletedProcess([], 0, '{"ok": false}')])
        self.assertNotEqual(result, 0)
        self.assertEqual(sum(call[-1] == 'start' for call in calls), 1)

    def test_rollback_restart_failure_is_reported_without_retry(self):
        result, calls = self.run_install([subprocess.CompletedProcess([], 0),
                                          subprocess.CompletedProcess([], 1),
                                          subprocess.CompletedProcess([], 0, '{"ok": false}')], [False])
        self.assertNotEqual(result, 0)
        self.assertEqual(sum(call[-1] == 'start' for call in calls), 1)

    def test_status_missing_autostart_fails_closed(self):
        with patch.object(sparkle, 'run', return_value=subprocess.CompletedProcess(
                [], 0, '{"state":"error","profile_id":"must-not-be-reported"}')):
            with self.assertRaises(RuntimeError):
                sparkle.status(501, Path('/managed/control.py'))

    def test_existing_transaction_never_stops_or_updates(self):
        result, calls = self.run_install(transaction=[True])
        self.assertNotEqual(result, 0)
        self.assertEqual(calls, [])

    def test_stopped_update_does_not_start_connection(self):
        result, calls = self.run_install(active=False)
        self.assertEqual(result, 0)
        self.assertFalse(any(call[-1] in ('stop', 'start') for call in calls))

    def test_status_accepts_error_with_autostart_for_recovery(self):
        for state, autostart, expected in [('error', True, True), ('error', False, False),
                ('stopped', False, False), ('stopped', True, True), ('connected', False, True)]:
            with self.subTest(state=state, autostart=autostart), patch.object(sparkle, 'run',
                    return_value=subprocess.CompletedProcess([], 0,
                        json.dumps({'state': state, 'autostart': autostart}))):
                self.assertIs(sparkle.status(501, Path('/managed/control.py')), expected)

    def test_status_rejects_malformed_response(self):
        for payload in ('[]', 'null', '{"state":"unknown","autostart":true}',
                        '{"state":"error","autostart":"true"}'):
            with self.subTest(payload=payload), patch.object(sparkle, 'run',
                    return_value=subprocess.CompletedProcess([], 0, payload)):
                with self.assertRaises(RuntimeError):
                    sparkle.status(501, Path('/managed/control.py'))

    def test_extraction_ignores_archive_ownership_and_preserves_framework_link(self):
        native_run = subprocess.run
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            if command[0] == '/usr/bin/tar':
                return native_run(command, **kwargs)
            return subprocess.CompletedProcess(command, 0)
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            archive = base / 'release.zip'
            root = 'SN-VPN-1.2.3'
            framework = root + '/dist/SN VPN.app/Contents/Helpers/SN VPN Updater.app/Contents/Frameworks/Sparkle.framework'
            with zipfile.ZipFile(archive, 'w') as output:
                for name in ('scripts/update.py', 'service/control.py'):
                    entry = zipfile.ZipInfo(root + '/' + name)
                    entry.external_attr = (stat.S_IFREG | 0o644) << 16
                    entry.extra = struct.pack('<HHIIHH', 0x5855, 12, 0, 0, 1234, 1234)
                    output.writestr(entry, b'unchanged signed bytes')
                link = zipfile.ZipInfo(framework + '/Versions/Current')
                link.external_attr = (stat.S_IFLNK | 0o777) << 16
                output.writestr(link, 'A')
                binary = zipfile.ZipInfo(framework + '/Versions/A/binary')
                binary.external_attr = (stat.S_IFREG | 0o755) << 16
                output.writestr(binary, b'signed binary bytes')
            with patch.object(sparkle, 'safe_root_path'), patch.object(sparkle.subprocess, 'run', side_effect=runner):
                release = sparkle.validate_release(archive, base / 'extracted', 501)
            self.assertEqual(calls[0][:3], ['/usr/bin/tar', '--no-same-owner', '-xf'])
            self.assertEqual(calls[1], ['/bin/launchctl', 'asuser', '501', '/usr/bin/python3',
                                      '-IB', str(release / 'scripts/release.py'), '--verify', str(release)])
            extracted = release / 'scripts/update.py'
            self.assertEqual(extracted.stat().st_uid, os.geteuid())
            self.assertEqual(extracted.read_bytes(), b'unchanged signed bytes')
            current = base / 'extracted' / framework / 'Versions/Current'
            self.assertTrue(current.is_symlink())
            self.assertEqual(os.readlink(current), 'A')
            self.assertEqual((current / 'binary').read_bytes(), b'signed binary bytes')

    def test_zip_validator_accepts_internal_framework_link(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'release.zip'
            root = 'SN-VPN-1.2.3'
            link = (root + '/dist/SN VPN.app/Contents/Helpers/SN VPN Updater.app/'
                    'Contents/Frameworks/Sparkle.framework/Versions/Current')
            with zipfile.ZipFile(archive, 'w') as output:
                symlink = zipfile.ZipInfo(link)
                symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
                output.writestr(symlink, 'A')
            sparkle.package_update.validate_zip(archive)

    def test_zip_validator_rejects_framework_escape_and_ancestor_redirect(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'release.zip'
            root = 'SN-VPN-1.2.3'
            framework = (root + '/dist/SN VPN.app/Contents/Helpers/SN VPN Updater.app/'
                         'Contents/Frameworks/Sparkle.framework')
            def symlink(output, name, target):
                link = zipfile.ZipInfo(name)
                link.external_attr = (stat.S_IFLNK | 0o777) << 16
                output.writestr(link, target)

            with zipfile.ZipFile(archive, 'w') as output:
                symlink(output, framework + '/Versions/Current', '../../../../../../outside')
            with self.assertRaises(RuntimeError):
                sparkle.package_update.validate_zip(archive)

            with zipfile.ZipFile(archive, 'w') as output:
                symlink(output, framework + '/Versions/Current', '../../../../../../outside')
                symlink(output, framework + '/Versions/Current/resource', 'A')
            with self.assertRaises(RuntimeError):
                sparkle.package_update.validate_zip(archive)

    def test_zip_validator_rejects_duplicate_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'release.zip'
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', UserWarning)
                with zipfile.ZipFile(archive, 'w') as output:
                    output.writestr('SN-VPN-1.2.3/RELEASE.json', '{}')
                    output.writestr('SN-VPN-1.2.3/RELEASE.json', '{}')
            with self.assertRaises(RuntimeError):
                sparkle.package_update.validate_zip(archive)

    def test_generated_postinstall_preflight_runs_with_root_owned_sources(self):
        script = sparkle.package_update.postinstall_script()
        self.assertIn('case "${3:-}" in /)', script)
        self.assertIn('exec /usr/bin/python3 -IB', script)
        body = script.split("<<'PY'\n", 1)[1].split('\nPY\n', 1)[0]

        def fake_lstat(path):
            mode = stat.S_IFREG | 0o644 if path.suffix in ('.py', '.zip', '.json') else stat.S_IFDIR | 0o755
            return os.stat_result((mode, 0, 0, 0, 0, 0, 0, 0, 0, 0))

        with tempfile.TemporaryDirectory() as directory, \
                patch.object(Path, 'lstat', fake_lstat), \
                patch.object(sys, 'argv', ['postinstall-preflight', directory]):
            exec(compile(body, '<postinstall-preflight>', 'exec'), {})

    def test_generated_postinstall_canonicalizes_only_tmp_alias(self):
        with tempfile.TemporaryDirectory(dir='/private/tmp') as directory:
            base = Path(directory)
            runner = base / 'python-stub'
            record = base / 'calls.jsonl'
            runner.write_text('#!' + sys.executable + '\n' +
                'import json, sys\n' +
                'with open(' + repr(str(record)) + ', "a") as output:\n' +
                '    output.write(json.dumps(sys.argv[1:]) + "\\n")\n')
            runner.chmod(0o700)
            script = base / 'postinstall'
            script.write_text(sparkle.package_update.postinstall_script().replace(
                '/usr/bin/python3', str(runner)))
            alias = '/tmp/' + base.name + '/postinstall'
            result = subprocess.run(['/bin/sh', alias, 'package', '/', '/'],
                                    capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = [json.loads(line) for line in record.read_text().splitlines()]
            self.assertEqual(calls[0], ['-IB', '-', str(base)])
            self.assertEqual(calls[1], ['-IB', str(base / 'scripts/sparkle-install.py'),
                                      '--payload', str(base / 'release.zip')])

    def test_generated_postinstall_rejects_nested_resource_symlink(self):
        body = sparkle.package_update.postinstall_script().split("<<'PY'\n", 1)[1].split('\nPY\n', 1)[0]
        def fake_lstat(path):
            mode = stat.S_IFLNK | 0o777 if path.name == 'release.zip' else stat.S_IFREG | 0o644
            return os.stat_result((mode, 0, 0, 0, 0, 0, 0, 0, 0, 0))
        with patch.object(Path, 'lstat', fake_lstat), \
             patch.object(sys, 'argv', ['postinstall-preflight', '/private/tmp/package']):
            with self.assertRaisesRegex(SystemExit, 'Unsafe package source'):
                exec(compile(body, '<postinstall-preflight>', 'exec'), {})

    def test_update_never_invokes_credential_or_configuration_commands(self):
        result, calls = self.run_install()
        self.assertEqual(result, 0)
        self.assertFalse(any(any(word in ('configure', 'connect-profile', 'forget-profile') for word in call)
                             for call in calls))

    def test_migration_consent_occurs_before_stopping_the_vpn(self):
        result, calls = self.run_install(maintenance=True)
        self.assertEqual(result, 0)
        self.assertEqual(calls[0][-2:], ['--consent', '501'])
        self.assertEqual(calls[1][-1], 'stop')
        self.assertEqual(Path(calls[2][-3]).name, 'reauthorize-update.py')
        self.assertEqual(Path(calls[3][-3]).name, 'update.py')
        self.assertEqual(calls[4][-1], 'start')

        result, calls = self.run_install([subprocess.CompletedProcess([], 1)], maintenance=True)
        self.assertNotEqual(result, 0)
        self.assertEqual(len(calls), 1)

        result, calls = self.run_install([subprocess.CompletedProcess([], 3)], maintenance=True)
        self.assertEqual(result, 0)
        self.assertEqual(Path(calls[2][-3]).name, 'update.py')

    def test_migration_failure_logs_only_recognized_diagnostic(self):
        safe = 'reauthorize update failed: saved VPN credential audit failed (OSStatus -25300)'
        for stderr, visible in ((safe, True), (safe + '\nprivate command output', False)):
            with self.subTest(visible=visible), patch('sys.stderr', new_callable=io.StringIO) as log:
                result, calls = self.run_install([subprocess.CompletedProcess([], 0),
                                                  subprocess.CompletedProcess([], 0),
                                                  subprocess.CompletedProcess([], 1, stderr=stderr)],
                                                 maintenance=True)
                self.assertNotEqual(result, 0)
                self.assertEqual(calls[-1][-1], 'start')
                self.assertEqual('OSStatus -25300' in log.getvalue(), visible)
                self.assertNotIn('private command output', log.getvalue())


if __name__ == '__main__':
    unittest.main()
