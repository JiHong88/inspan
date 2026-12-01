"""Real, isolated local Git fixtures; no remote service or source-repo mutations."""
import os
from pathlib import Path
import shutil
import subprocess


class GitFixture:
    def init_git(self, directory=None, object_format='sha1'):
        if not shutil.which('git'):
            self.skipTest('Git executable is required for local Git integration tests')
        self.repo = Path(directory or self.project.parent).resolve()
        self.git('init', '--initial-branch=main', '--object-format=' + object_format)
        self.git('config', 'user.name', 'Synthetic Test Actor')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('config', 'core.autocrlf', 'false')
        self.git('config', 'commit.gpgsign', 'false')
        # Runtime locks are local state, never committed fixture data. Windows
        # byte locks can prevent Git from reading a tracked lock during Core use.
        with (self.repo / '.git' / 'info' / 'exclude').open('ab') as stream:
            stream.write(b'\n.inspan.lock\n')

    def git(self, *args, cwd=None, input=None):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', LC_ALL='C')
        # Fixture commands must not start Git's detached auto maintenance (`git maintenance
        # run --auto --detach` after commit/clone). It keeps running after the command returns
        # and can repack .git while a test compares its bytes (seen with Git 2.55 on CI).
        result = subprocess.run(['git', '-c', 'core.hooksPath=' + os.devnull, '-c', 'maintenance.auto=false',
                                 '-c', 'gc.auto=0', *map(str, args)],
                                cwd=cwd or self.repo, input=input, env=env, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        return result.stdout.decode('utf-8').strip()

    def git_commit(self):
        self.git('add', '--all')
        self.git('commit', '--allow-empty', '-m', 'Synthetic integration fixture')
        return self.git('rev-parse', 'HEAD')

    def git_bytes(self):
        return {p.relative_to(self.repo / '.git').as_posix(): p.read_bytes()
                for p in (self.repo / '.git').rglob('*') if p.is_file()}
