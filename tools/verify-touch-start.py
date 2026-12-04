#!/usr/bin/env python3
"""Exercise touch startup gating against temporary files, without hardware."""
import json
import os
from pathlib import Path
import subprocess
import tempfile


def verify(tree):
    results = []
    for case in ['awake', 'late_panel', 'dark', 'missing_firmware', 'already_attempted', 'write_failure']:
        with tempfile.TemporaryDirectory(prefix='sheng-touch-start-') as folder:
            root = Path(folder)
            for name in ['dev', 'proc', 'tmp/sheng303', 'lib/firmware', 'sys/class/backlight/panel0-backlight', 'bin']:
                (root / name).mkdir(parents=True)
            (root / 'dev/xiaomi-touch').symlink_to('/dev/null')
            (root / 'proc/uptime').write_text('5.3 40.0\n')
            (root / 'proc/nvt_fw_version').write_text('fw_ver=19\n')
            reset = root / 'proc/xm_htc_sw_reset'
            if case == 'write_failure':
                reset.symlink_to('/dev/full')
            else:
                reset.write_text('untouched')
            firmware = root / 'lib/firmware/novatek_nt36532_n81a_fw_csot.bin'
            if case != 'missing_firmware':
                firmware.write_bytes(b'test')
            marker = root / 'tmp/sheng303/touch-fw-attempted'
            if case == 'already_attempted':
                marker.touch()
            brightness = root / 'sys/class/backlight/panel0-backlight/brightness'
            brightness.write_text('0\n' if case in ['dark', 'late_panel'] else '200\n')
            sleeper = root / 'bin/sleep'
            sleeper.write_text('#!/bin/sh\nprintf x >> "$MOCK_SLEEPS"\n'
                               'if [ "$MOCK_CASE" = late_panel ]; then printf "200\\n" > "$MOCK_BRIGHTNESS"; fi\n')
            sleeper.chmod(0o755)
            launcher = root / 'bin/run'
            launcher.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$MOCK_DAEMON"\n')
            launcher.chmod(0o755)
            script = (tree / 'scripts/sheng303-touch.sh').read_text()
            for prefix in ['/tmp/', '/dev/', '/proc/', '/lib/', '/sys/']:
                script = script.replace(prefix, str(root) + prefix)
            script = script.replace('/system/bin/sheng303-run', str(launcher)).replace('/system/bin/sh', '/bin/sh')
            runner = root / 'touch.sh'
            runner.write_text(script)
            env = dict(os.environ, PATH=str(root / 'bin') + ':' + os.environ['PATH'],
                       MOCK_CASE=case, MOCK_SLEEPS=str(root / 'sleeps'),
                       MOCK_BRIGHTNESS=str(brightness), MOCK_DAEMON=str(root / 'daemon'))
            result = subprocess.run(['bash', str(runner)], env=env, capture_output=True, text=True, timeout=5)
            assert result.returncode == 0, (case, result.stderr)
            assert (root / 'daemon').read_text().splitlines() == ['/odm/bin/touch_report_debug'], case
            if case != 'write_failure':
                assert reset.read_text() == ('1' if case in ['awake', 'late_panel'] else 'untouched'), case
            assert marker.exists() == (case in ['awake', 'late_panel', 'already_attempted', 'write_failure']), case
            if case in ['awake', 'late_panel']:
                # Simulate an init restart: the marker must suppress a second reload.
                reset.write_text('no-second-write')
                subprocess.run(['bash', str(runner)], env=env, check=True, timeout=5)
                assert reset.read_text() == 'no-second-write'
            results.append(case)
    return {'touch_startup_cases_passed': results, 'physical_touch_tested': False}


if __name__ == '__main__':
    print(json.dumps(verify(Path(__file__).resolve().parent.parent), indent=2))
