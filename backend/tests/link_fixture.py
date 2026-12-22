"""Exercise real filesystem links without requiring Windows developer mode."""
import os


def link_fixture(path, target):
    if os.name == "nt":
        import _winapi
        directory = target if target.is_dir() else target.parent
        _winapi.CreateJunction(str(directory), str(path))
    else:
        path.symlink_to(target, target_is_directory=target.is_dir())
