from pathlib import Path
import subprocess
import sys

from realms_test_paths import runtime

import pytest

pytestmark = pytest.mark.platforms("linux")


def test_private_temp_is_shared_by_sibling_commands_but_not_other_realms(tmp_path, monkeypatch):
    env_for = runtime('bootstrap').private_environment
    monkeypatch.setenv('TMPDIR', str(tmp_path / 'ambient'))
    a, b = tmp_path / 'first', tmp_path / 'second'
    a.mkdir(); b.mkdir()
    env = env_for(a)
    temp = Path(env['TMPDIR'])
    assert temp.is_relative_to(a) and temp.stat().st_mode & 0o777 == 0o700
    subprocess.run([sys.executable, '-c', 'from pathlib import Path; import tempfile; Path(tempfile.gettempdir(), "marker").touch()'], env=env, check=True)
    assert (Path(env_for(a)['TMPDIR']) / 'marker').is_file()
    assert not (Path(env_for(b)['TMPDIR']) / 'marker').exists()
    (temp / 'marker').unlink(); temp.rmdir(); temp.symlink_to(b, target_is_directory=True)
    with pytest.raises((OSError, RuntimeError, ValueError)):
        env_for(a)
