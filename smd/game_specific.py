"""gbe_fork and Steamless stuff in here"""

import hashlib
import logging
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Literal, NamedTuple, overload

from colorama import Fore, Style

from smd.ach_gen import gen_achievements
from smd.app_injector.base import AppInjectionManager
from smd.helpers.ddm import run_ddm
from smd.lua.manager import LuaManager
from smd.manifest.downloader import ManifestDownloader
from smd.manifest.ugc_resolver import (
    DirectDownloadUrl,
    IUgcIdStrategy,
    StandardUgcIdStrategy,
    UgcIDResolver,
    WorkshopItemContext,
)
from smd.prompts import (
    prompt_confirm,
    prompt_file,
    prompt_secret,
    prompt_select,
    prompt_text,
)
from smd.steam_client import SteamInfoProvider, get_product_info
from smd.storage.settings import get_or_default_setting, get_setting, set_setting
from smd.storage.vdf import vdf_load
from smd.structs import (
    GenEmuMode,
    MainReturnCode,
    OSType,
    ProductInfo,
)
from smd.ui.settings.types import AchievementGenMode, Settings
from smd.utils import enter_path, get_os_type, root_folder

if TYPE_CHECKING:
    from smd.ui.main_menu import GameSpecificMenuItem

logger = logging.getLogger(__name__)


class ACFInfo(NamedTuple):
    app_id: str
    path: Path


AppName = str


class GameHandler:
    def __init__(
        self,
        steam_root: Path,
        library_path: Path | None,
        custom_game_path: Path | None,
        force_app_id: str | None,
        provider: SteamInfoProvider,
        injection_manager: AppInjectionManager,
    ):
        self.steam_root = steam_root
        self.steamapps_path = library_path / "steamapps" if library_path else None
        self.custom_game_path = custom_game_path
        self.force_app_id = force_app_id
        self.provider = provider
        self.injection_manager = injection_manager

    def get_game(self) -> ACFInfo | None:
        """Lets user select a game from a steam libraruy

        Returns:
            ACFInfo | None: (app_id, path to install dir)
        """
        if (
            self.steamapps_path is None
            and self.custom_game_path is None
            and self.force_app_id is None
        ):
            raise ValueError(
                "At least one of (steamapps_path, custom_game_path and self.force_app_id) should be not None"
            )
        if self.steamapps_path:
            games: list[tuple[AppName, ACFInfo]] = []
            for path in self.steamapps_path.glob("*.acf"):
                app_acf = vdf_load(path)
                app_state = app_acf.get("AppState", {})
                name = app_state.get("name")
                installdir = app_state.get("installdir")
                app_id = app_state.get("appid") or app_state.get("AppID")
                games.append(
                    (name, ACFInfo(app_id, self.steamapps_path / "common" / installdir))
                )
            return prompt_select(
                "Select a game (You can type btw)",
                games,
                fuzzy=True,
                max_height=10,
                cancellable=True,
            )
        elif self.custom_game_path:
            app_id = prompt_text("What is your App ID?")
            return ACFInfo(app_id, self.custom_game_path)
        elif self.force_app_id:
            return ACFInfo(
                self.force_app_id, Path.cwd()
            )  # TODO: unused 2nd parameter, see `GameSpecificMenuItem.require_only_app_id`

    def find_steam_dll(self, game_path: Path) -> Path | None:
        files = list(game_path.rglob("steam_api*.dll"))
        if len(files) > 1:
            return prompt_select(
                "More than one DLL found. Pick one:",
                [(str(x.relative_to(game_path)), x) for x in files],
            )
        if len(files) == 1:
            return files[0]
        return None

    @overload
    def run_gen_emu(
        self, app_id: str, mode: Literal[GenEmuMode.USER_GAME_STATS]
    ) -> None: ...

    @overload
    def run_gen_emu(
        self,
        app_id: str,
        mode: Literal[GenEmuMode.STEAM_SETTINGS, GenEmuMode.ALL],
        dst_steam_settings_folder: Path,
    ) -> None: ...

    def run_gen_emu(
        self,
        app_id: str,
        mode: GenEmuMode,
        dst_steam_settings_folder: Path | None = None,
    ):
        if (
            mode in (GenEmuMode.STEAM_SETTINGS, GenEmuMode.ALL)
            and dst_steam_settings_folder is None
        ):
            raise ValueError(
                "dst_steam_settings_folder is required for STEAM_SETTINGS or ALL."
            )

        tools_folder = root_folder() / "third_party/gbe_fork_tools/generate_emu_config/"
        config_exe = tools_folder / (
            "generate_emu_config" + (".exe" if get_os_type() == OSType.WINDOWS else "")
        )
        if (
            (user := get_setting(Settings.STEAM_USER)) is None
            or (password := get_setting(Settings.STEAM_PASS)) is None
            or (steam32_id := get_setting(Settings.STEAM32_ID)) is None
        ):
            print(
                "No steam credentials saved. Please provide them. "
                "This is all stored locally."
            )
            user = prompt_text("Username:")
            password = prompt_secret("Password:")
            steam32_id = prompt_text(
                "Your Steam32 ID:",
                long_instruction="You can try visiting https://steamid.xyz/ "
                "to find it.",
            )
            set_setting(Settings.STEAM_USER, user)
            set_setting(Settings.STEAM_PASS, password)
            set_setting(Settings.STEAM32_ID, steam32_id)

        env = os.environ.copy()
        env["GSE_CFG_USERNAME"] = user
        env["GSE_CFG_PASSWORD"] = password

        extra_args: list[str] = []
        if mode == GenEmuMode.USER_GAME_STATS:
            extra_args.extend(["-skip_con", "-skip_inv"])
        cmds = [str(config_exe.absolute()), "-clean", *extra_args, app_id]
        logger.debug(f"Running {shlex.join(cmds)}")
        subprocess.run(cmds, env=env, cwd=str(tools_folder.absolute()), check=True)
        backup_folder = tools_folder / f"backup/{app_id}"
        src_steam_settings = tools_folder / f"output/{app_id}/steam_settings"

        steam_stats_folder = self.steam_root / "appcache/stats"

        if mode == GenEmuMode.USER_GAME_STATS or mode == GenEmuMode.ALL:
            bin_files = backup_folder.glob("*.bin")
            bin_file_count = 0
            for bin_file in bin_files:
                bin_file_count += 1
                shutil.copy(bin_file, steam_stats_folder)
                print(f"{bin_file.name} copied to {steam_stats_folder!s}")

            if bin_file_count == 0:
                id_64 = prompt_text(
                    "No .bin files found. Go to https://steamladder.com/ and "
                    "find the game you want, "
                    "then paste in here the Steam64 ID of a "
                    "random user that owns that game:",
                    long_instruction="Make sure the game actually HAS "
                    "Steam achievements!!"
                    " Type a blank if you want to exit",
                ).strip()
                if not id_64:
                    return
                with Path(
                    r"third_party\gbe_fork_tools\generate_emu_config\top_owners_ids.txt"
                ).open("w", encoding="utf-8") as f:
                    f.write(id_64)
                self.run_gen_emu(app_id, GenEmuMode.USER_GAME_STATS)

            src_user_stats = root_folder() / "static/UserGameStats_steamid_appid.bin"
            dst_user_stats = (
                steam_stats_folder / f"UserGameStats_{steam32_id}_{app_id}.bin"
            )
            if not dst_user_stats.exists():
                shutil.copy(src_user_stats, dst_user_stats)
                print(
                    f"{src_user_stats.relative_to(root_folder())!s} copied to "
                    + str(dst_user_stats)
                )
            else:
                print(f"{dst_user_stats.name} already exists. Skipping this step.")

        if mode == GenEmuMode.STEAM_SETTINGS or mode == GenEmuMode.ALL:
            assert dst_steam_settings_folder is not None
            shutil.copytree(
                src_steam_settings, dst_steam_settings_folder, dirs_exist_ok=True
            )
            print(
                f"{src_steam_settings.relative_to(root_folder())!s} copied to "
                + str(dst_steam_settings_folder)
            )

    def _crack_dll_core(self, app_id: str, dll_path: Path):
        gbe_fork_folder = root_folder() / "third_party/gbe_fork/"
        with dll_path.open("rb") as f:
            target_hash = hashlib.md5(f.read()).hexdigest()
        with (gbe_fork_folder / dll_path.name).open("rb") as f:
            source_hash = hashlib.md5(f.read()).hexdigest()
        if source_hash == target_hash:
            print("DLL already cracked.")
            return
        print("DLL has not been cracked")

        api_folder = dll_path.parent

        gse_app_folder = Path.home() / f"AppData/Roaming/GSE Saves/{app_id}"

        if not gse_app_folder.exists() and get_os_type() == OSType.WINDOWS:
            print("GSE Saves folder doesn't exist. Creating...")
            gse_app_folder.mkdir(parents=True)

        backup_name = dll_path.parent / ("OG_" + dll_path.name)
        if backup_name.exists():
            backup_name.unlink()
        dll_path.rename(backup_name)

        def ignore_other_dll(dir: str, files: list[str]) -> set[str]:
            if dll_path.name in files:
                api_files = {"steam_api.dll", "steam_api64.dll"}
                api_files.remove(dll_path.name)
                return api_files
            return set()  # type: ignore

        shutil.copytree(
            gbe_fork_folder, api_folder, dirs_exist_ok=True, ignore=ignore_other_dll
        )
        (api_folder / "steam_appid.txt").write_text(app_id, "utf-8")

    def crack_dll(self, app_id: str, dll_path: Path):
        self._crack_dll_core(app_id, dll_path)
        do_gen_achievements = prompt_confirm(
            "Would you like to generate config files for gbe_fork? "
            "(Contains achievement data)"
        )
        if do_gen_achievements:
            gen_mode = get_or_default_setting(
                Settings.ACHIEVE_GEN_MODE, AchievementGenMode.STABLE.value
            )
            if AchievementGenMode(gen_mode) == AchievementGenMode.STABLE:
                self.run_gen_emu(
                    app_id,
                    GenEmuMode.STEAM_SETTINGS,
                    dll_path.parent / "steam_settings",
                )
            elif AchievementGenMode(gen_mode) == AchievementGenMode.EXPERIMENTAL:
                gen_achievements(app_id, dll_path.parent / "steam_settings")

    def apply_steamless(self, app_info: ACFInfo):
        game_exe = self.select_executable(app_info)

        steamless_exe = root_folder() / "third_party/steamless/Steamless.CLI.exe"

        output = subprocess.run(
            [str(steamless_exe.absolute()), str(game_exe.absolute())],
            encoding="utf-8",
            capture_output=True,
            check=True,
        )
        if "Successfully unpacked file!" in output.stdout:
            print("Steamless applied!")
            unpacked = game_exe.parent / (game_exe.name + ".unpacked.exe")
            game_exe.unlink()
            unpacked.rename(game_exe)

        else:
            print(output.stdout)
            print("Steamless failed...")

    def _prompt_manual_exe(self, app_info: ACFInfo):
        exes = [
            (str(x.relative_to(app_info.path)), x) for x in app_info.path.rglob("*.exe")
        ] + [("(It's still not here)", None)]
        game_exe: Path | None = prompt_select("Select the .exe:", exes, default=exes[0])
        if game_exe is None:
            return prompt_file("Paste the path of the .exe:")
        return game_exe

    def _get_windows_execs(self, info: ProductInfo, app_id: int) -> list[str]:
        launches = enter_path(info, "apps", app_id, "config", "launch")
        return [
            launch["executable"]
            for launch in launches.values()
            if enter_path(launch, "config", "oslist") == "windows"
        ]

    def select_executable(self, app_info: ACFInfo) -> Path:
        """Selects EXE to get used for Steamless"""
        info = get_product_info(self.provider, [int(app_info.app_id)])

        windows_exes = self._get_windows_execs(info, int(app_info.app_id))
        if not windows_exes:
            return self._prompt_manual_exe(app_info)

        if len(windows_exes) == 1:
            return app_info.path / windows_exes[0]

        windows_exes = list(set(windows_exes))

        chosen: str | None = prompt_select(
            "Choose the exe:",
            windows_exes + [("(The .exe I want isn't listed here)", None)],
            default=windows_exes[0],
        )
        if chosen is None:
            return self._prompt_manual_exe(app_info)
        return app_info.path / chosen

    def download_workshop_manifest(self, app_id: str):
        strats: list[IUgcIdStrategy] = [StandardUgcIdStrategy()]
        ugc_resolver = UgcIDResolver(strats)
        regex = re.compile(
            r"(?<=steamcommunity.com\/sharedfiles\/filedetails\/\?id=)\d+|^\d+$"
        )

        def validate(x: str) -> bool:
            return bool(regex.search(x))

        def filter(x: str) -> int:
            match = regex.search(x)
            assert match is not None  # lmao
            return int(match.group())

        workshop_id: int = prompt_text(
            "Paste workshop item URL or item ID:", validator=validate, filter=filter
        )
        ctx = WorkshopItemContext(self.provider.client, workshop_id)
        content, method = ugc_resolver.resolve(ctx)
        if isinstance(content, DirectDownloadUrl):
            print(
                "This is a legacy workshop item. "
                "It can be directly downloaded through"
                " the following URL. It's just a ZIP file:\n"
                f"{Fore.BLUE + content.url + Style.RESET_ALL}"
            )
        else:  # HContentFile type
            print(f"Found UGC ID via {method} method: {content.ugc_id}")

            downloader = ManifestDownloader(self.provider, self.steam_root)
            use_ddm = get_or_default_setting(Settings.SEND_TO_DDM, False)
            if use_ddm:
                with TemporaryDirectory() as temp_dir:
                    manifest_path = downloader.download_workshop_item(
                        app_id, str(content.ugc_id), Path(temp_dir)
                    )
                    if manifest_path is None:
                        print("Failed to download workshop item.")
                        return
                    print("We're gonna need a decryption key from a lua file...")
                    lua_manager = LuaManager(get_os_type())
                    parsed_lua = lua_manager.fetch_lua_strict()
                    lua_manager.backup_lua(parsed_lua)

                    def dir_transformer(path: Path) -> Path:
                        return (
                            path.parent
                            / (path.name.strip() + " (Workshop)")
                            / str(workshop_id)
                        )

                    run_ddm(
                        parsed_lua,
                        [manifest_path],
                        target_dir_transformer=dir_transformer,
                    )
            else:
                downloader.download_workshop_item(app_id, str(content.ugc_id))
                print(
                    Fore.GREEN
                    + "Workshop item manifest downloaded! Try downloading it now."
                    + Style.RESET_ALL
                )

    def _find_and_crack_dll(self, app_info: ACFInfo):
        dll = self.find_steam_dll(app_info.path)
        if dll is None:
            print(
                "Could not find steam_api DLL. "
                "Maybe you haven't downloaded the game yet..."
            )
        else:
            self.crack_dll(app_info.app_id, dll)

    def _gen_usr_game_stats(self, app_info: ACFInfo):
        self.run_gen_emu(app_info.app_id, GenEmuMode.USER_GAME_STATS)

    def _check_dlc(self, app_info: ACFInfo):
        self.injection_manager.dlc_check(self.provider, int(app_info.app_id))

    def _dl_workshop_manifest(self, app_info: ACFInfo):
        self.download_workshop_manifest(app_info.app_id)

    def execute_choice(self, choice: "GameSpecificMenuItem") -> MainReturnCode:
        app_info = self.get_game()
        if app_info is None:
            return MainReturnCode.LOOP_NO_PROMPT
        choice.action(self, app_info)
        return MainReturnCode.LOOP
