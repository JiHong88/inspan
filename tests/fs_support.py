"""Report unavailable filesystem capabilities without skipping Core failures."""
import errno
import os


def symlink_or_skip(case, link, target, *, target_is_directory=False):
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except NotImplementedError:
        case.skipTest('filesystem does not support symlinks')
    except OSError as exc:
        unavailable = exc.errno in (errno.ENOSYS, errno.ENOTSUP)
        no_windows_privilege = os.name == 'nt' and getattr(exc, 'winerror', None) == 1314
        if unavailable or no_windows_privilege:
            case.skipTest(f'symlink creation unavailable: {exc}')
        raise
