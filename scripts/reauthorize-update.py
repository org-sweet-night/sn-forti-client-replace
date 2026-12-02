#!/usr/bin/python3
"""Run a managed update with narrowly authorized legacy credential ACL repair."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update
from branding import BRAND

STATUS = re.compile(rb'(?:OSStatus:\s*|status\s+)(-?\d+)')
PROFILE = re.compile(r'^profile-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$')
SAFE_FAILURE = re.compile(
    r'saved VPN credential (?:audit|authorization|access) failed(?: \(OSStatus (?:-?\d+|unknown)\))?'
    r'|update failed; recovery transaction retained')


def os_status(stderr):
    match = STATUS.search(stderr or b'')
    return match.group(1).decode() if match else 'unknown'


def helper_for(update_module, command):
    args = tuple(map(str, command))
    if len(args) == 2 and args[1] == '--read-quiet':
        name, account = 'vpn-keychain', 'primary'
    elif (len(args) == 3 and args[1] == '--read-quiet'
          and (match := PROFILE.fullmatch(args[2]))):
        name, account = 'vpn-profile-keychain', match.group(1)
    else:
        raise RuntimeError('unexpected credential command')
    source = update_module.ARTIFACTS / name
    installed = update_module.install.TARGET / name
    if Path(args[0]) != installed:
        raise RuntimeError('unexpected credential command')
    update_module.source_ok(source, {0, update_module.SOURCE_UID})
    if not stat.S_ISREG(source.lstat().st_mode):
        raise RuntimeError('unsafe credential helper source')
    update_module.install.safe_installed(installed)
    return source, installed, account


def credential_acl(update_module, command, operation, runner):
    source, installed, account = helper_for(update_module, command)
    tool = update_module.ROOT / 'tools' / 'authorization-tool'
    update_module.source_ok(tool, {0, update_module.SOURCE_UID})
    if not stat.S_ISREG(tool.lstat().st_mode):
        raise RuntimeError('unsafe credential authorization tool')
    expected = update_module.digest(installed)
    if operation == '--authorize' and update_module.digest(source) != expected:
        raise RuntimeError('installed credential helper hash mismatch')
    result = runner([str(tool), operation, str(installed), account,
                     '--expected-sha256', expected],
                    check=False, timeout=180, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if result.returncode:
        raise RuntimeError('saved VPN credential ' + ('authorization' if operation == '--authorize' else 'audit') +
                           ' failed (OSStatus ' +
                           os_status(result.stderr) + ')')


def run_authorization(update_module, command, runner=subprocess.run):
    credential_acl(update_module, command, '--authorize', runner)
    result = runner(command, check=False, timeout=180, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if result.returncode:
        raise RuntimeError('saved VPN credential access failed (OSStatus ' +
                           os_status(result.stderr) + ')')


def apply_with_reauthorization(update_module, uid, runner=subprocess.run):
    original_verify = update_module.verify_credentials
    verify_calls = 0

    def verify(commands):
        nonlocal verify_calls
        verify_calls += 1
        if verify_calls == 1:
            # Older helpers can only decrypt interactively. Audit the exact item before replacing them.
            return original_verify(commands, check_legacy=lambda command:
                                   credential_acl(update_module, command, '--audit', runner))
        if verify_calls != 2:
            raise RuntimeError('unexpected credential validation phase')
        for command in commands:
            try:
                original_verify([command])
            except RuntimeError:
                run_authorization(update_module, command, runner)

    update_module.verify_credentials = verify
    try:
        update_module.apply(uid)
    finally:
        update_module.verify_credentials = original_verify
    if verify_calls != 2:
        raise RuntimeError('unexpected credential validation phases')
    with contextlib.redirect_stdout(io.StringIO()):
        if not update_module.check(uid):
            raise RuntimeError('managed update verification failed')


def control_action(operation):
    control = update.install.TARGET / 'control.py'
    update.install.safe_installed(control)
    result = subprocess.run(['/usr/bin/python3', '-I', str(control), operation],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=60)
    try:
        value = json.loads(result.stdout)
    except (ValueError, TypeError):
        raise RuntimeError('VPN maintenance operation failed')
    if result.returncode or not isinstance(value, dict) or value.get('ok') is not True:
        raise RuntimeError('VPN maintenance operation failed')


def request_consent(uid):
    changed = 0
    for command in update.credential_commands():
        source, installed, _ = helper_for(update, command)
        changed += update.digest(source) != update.digest(installed)
    if not changed:
        return 3
    if os.stat('/dev/console').st_uid != uid:
        raise RuntimeError('VPN credential migration requires the logged-in user')
    message = (f'本次更新需要检查 {changed} 条已保存的 VPN 凭据。仅在新版助手无法读取时，'
               '为对应条目追加新版助手的访问权限，保留原密码和原有授权。\n\n'
               'macOS 可能需要确认钥匙串权限。取消将结束本次更新。')
    script = ('button returned of (display dialog ' + json.dumps(message, ensure_ascii=False) +
              ' with title ' + json.dumps(BRAND.display_name, ensure_ascii=False) +
              ' buttons {"取消", "允许迁移"} default button "允许迁移" cancel button "取消" with icon caution)')
    result = subprocess.run(['/bin/launchctl', 'asuser', str(uid), '/usr/bin/sudo', '-u', '#' + str(uid),
                             '/usr/bin/osascript', '-e', script], stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=90)
    if result.returncode or result.stdout.strip() != '允许迁移':
        raise RuntimeError('VPN credential migration declined')
    return 0


def main(argv):
    if os.geteuid() != 0:
        raise RuntimeError('root required')
    if (len(argv) not in (2, 3) or argv[0] not in ('--apply', '--consent') or not argv[1].isdecimal()
            or not 0 < int(argv[1]) < 2**32 - 1):
        raise RuntimeError('usage: reauthorize-update.py --apply|--consent UID')
    uid = int(argv[1])
    if argv[0] == '--consent' and len(argv) == 2:
        return request_consent(uid)
    if argv[0] != '--apply' or argv[2:] not in ([], ['--restore-connection'], ['--prompt']):
        raise RuntimeError('invalid VPN credential migration mode')
    if argv[2:] == ['--prompt'] and request_consent(uid) == 3:
        return update.main(['--apply', argv[1]])
    restore = argv[2:] == ['--restore-connection']
    if restore:
        transaction = update.transaction_path()
        if transaction.exists() or transaction.is_symlink():
            raise RuntimeError('unfinished update transaction; run --recover UID')
        control_action('stop')
    try:
        apply_with_reauthorization(update, uid)
    except Exception:
        if restore and not update.transaction_path().exists():
            try:
                control_action('start')
            except Exception:
                pass
        raise
    if restore:
        control_action('start')
    print('managed update verified; saved credential access retained')


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as error:
        detail = None
        while error is not None:
            message = str(error)
            if SAFE_FAILURE.fullmatch(message):
                detail = message
                if 'recovery transaction retained' in detail:
                    break
            error = error.__cause__
        print('reauthorize update failed' + (': ' + detail if detail else ''), file=sys.stderr)
        raise SystemExit(1)
