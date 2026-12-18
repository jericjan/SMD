import os
import shutil
import subprocess
import sys

from smd.utils import root_folder


def test_fzf():
    if sys.platform == "win32":
        file = root_folder() / "third_party/fzf/fzf.exe"
        assert (
            file.exists()
        ), f'"{file.relative_to(root_folder(True))!s}" does not exist. '
        "Please install it to that location"
    elif sys.platform == "linux":
        assert shutil.which("fzf") is not None, "fzf is missing. Please install it"


# Bundled in repo
def test_gbe_fork():
    gbe_fork_dir = root_folder() / "third_party/gbe_fork"
    files = [(gbe_fork_dir / "steam_api.dll"), (gbe_fork_dir / "steam_api64.dll")]
    for file in files:
        assert (
            file.exists()
        ), f'"{file.relative_to(root_folder(True))!s}" does not exist. '
        "Please install it to that location"


def test_gbe_fork_tools():
    exe = (
        root_folder()
        / "third_party/gbe_fork_tools/generate_emu_config"
        / ("generate_emu_config" + ".exe" if sys.platform == "win32" else "")
    )
    assert exe.exists(), f'"{exe.relative_to(root_folder(True))!s}" does not exist. '
    "Please install it to that location"
    assert os.access(
        exe.absolute(), os.X_OK
    ), f'"{exe.relative_to(root_folder(True))!s}" is not executable.'


# Bundled in repo
def test_steamless():
    file = root_folder() / "third_party/steamless/Steamless.CLI.exe"
    assert file.exists(), f'"{file.relative_to(root_folder(True))!s}" does not exist. '
    "Please install it to that location"
    assert os.access(
        file.absolute(), os.X_OK
    ), f'"{file.relative_to(root_folder(True))!s}" is not executable.'


def test_downloader():
    if sys.platform == "win32":
        file = root_folder() / "third_party/aria2c/aria2c.exe"
        assert (
            file.exists()
        ), f'"{file.relative_to(root_folder(True))!s}" does not exist. '
        "Please install it to that location"
    elif sys.platform == "linux":
        assert shutil.which("axel") is not None, "axel is missing. Please install it"


def test_midi():
    files = [
        (root_folder() / "c/midi_player_lib.dll"),
        (root_folder() / "c/Extended_Super_Mario_64_Soundfont.sf2"),
        (root_folder() / "c/th105_broken_moon_redpaper_.mid"),
    ]
    for file in files:
        assert (
            file.exists()
        ), f'"{file.relative_to(root_folder(True))!s}" does not exist'


def test_dotnet():
    major = 10
    if not shutil.which("dotnet"):
        return False

    try:
        result = subprocess.run(
            ["dotnet", "--list-runtimes"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
    except (subprocess.SubprocessError, OSError):
        return False

    prefix = f"Microsoft.NETCore.App {major}."
    assert any(
        line.startswith(prefix) for line in result.stdout.splitlines()
    ), f".NET Runtime {major} is missing. Please install it."

def test_steamkit():
    file = root_folder() / "third_party/steamkit2/SteamKit2.dll"
    assert (
        file.exists()
    ), f'"{file.relative_to(root_folder(True))!s}" does not exist. '
    "Please populate that folder. Check the repo's README for more info."