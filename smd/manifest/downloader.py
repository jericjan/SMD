import asyncio
import logging
import shutil
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from colorama import Fore, Style

from smd.http_utils import get_request, get_request_raw
from smd.manifest.crypto import decrypt_and_save_manifest
from smd.manifest.id_resolver import (
    IManifestStrategy,
    InnerDepotManifestStrategy,
    ManifestContext,
    ManifestIDResolver,
    ManualManifestStrategy,
    SharedDepotManifestStrategy,
    StandardManifestStrategy,
)
from smd.mrc import get_gmrc
from smd.prompts import prompt_select, prompt_text
from smd.steam_client import SteamInfoProvider, get_product_info
from smd.storage.settings import resolve_morrenus_key
from smd.strings import MORRENUS_BASE_URL
from smd.structs import (  # type: ignore
    DepotManifestMap,
    LuaParsedInfo,
    ManifestGetModes,
)
from smd.zip import read_nth_file_from_zip_bytes

logger = logging.getLogger(__name__)


class ManifestDownloader:
    def __init__(self, provider: SteamInfoProvider, steam_path: Path):
        self.steam_path = steam_path
        self.provider = provider

    def get_dlc_manifest_status(self, depot_ids: list[int]):
        # A dict of Depot IDs mapped to Manifest IDs
        manifest_ids: dict[int, bool] = {}

        while True:
            app_info = get_product_info(self.provider, depot_ids)  # type: ignore
            for depot_id in depot_ids:
                depots_dict: dict[str, Any] = (
                    app_info.get("apps", {}).get(depot_id, {}).get("depots", {})
                )

                manifest = (
                    depots_dict.get(str(depot_id), {})
                    .get("manifests", {})
                    .get("public", {})
                    .get("gid")
                )
                if manifest is not None:
                    print(f"Depot {depot_id} has manifest {manifest}")
                manifest_file = (
                    self.steam_path / f"depotcache/{depot_id}_{manifest}.manifest"
                )
                manifest_ids[depot_id] = manifest_file.exists()
            break
        return manifest_ids

    def get_manifest_ids(
        self, lua: LuaParsedInfo, auto: bool = False
    ) -> DepotManifestMap:
        """Returns a dict of depot IDs mapped to manifest IDs"""
        # A dict of Depot IDs mapped to Manifest IDs
        manifest_ids: dict[str, str] = {}
        app_id = int(lua.app_id)
        if not auto:
            mode = prompt_select(
                "How would you like to obtain the manifest ID?",
                list(ManifestGetModes),
            )
            auto_fetch = mode == ManifestGetModes.AUTO
        else:
            auto_fetch = True

        main_app_data = {}
        if auto_fetch:
            main_app_data = self.provider.get_single_app_info(app_id)

        context = ManifestContext(
            app_id=app_id,
            app_data=main_app_data,
            provider=self.provider,
            auto=auto_fetch,
        )

        strats: list[IManifestStrategy] = []

        if auto_fetch:
            strats.append(StandardManifestStrategy())
            strats.append(SharedDepotManifestStrategy())
            strats.append(InnerDepotManifestStrategy())
        strats.append(ManualManifestStrategy())

        resolver = ManifestIDResolver(strats)

        for pair in lua.depots:
            depot_id = str(pair.depot_id)

            if not pair.decryption_key:
                logger.debug(f"Skipping {depot_id} because it has no decryption key")
                continue

            manifest, strat = resolver.resolve(context, depot_id)
            if manifest == "":
                # Skip, probably because lua file had a base app ID
                # that also had a decryption key
                continue
            print(f"Depot {depot_id} has manifest {manifest} ({strat})")
            manifest_ids[depot_id] = manifest

        return DepotManifestMap(manifest_ids)

    def download_morrenus_manifest(self, depot_id: str, manifest_id: str):
        morrenus_key = resolve_morrenus_key()
        url = (
            urljoin(MORRENUS_BASE_URL, "/api/v1/generate/manifest?")
            + f"depot_id={depot_id}&manifest_id={manifest_id}&api_key={morrenus_key}"
        )
        return get_request_raw(url)

    def get_content_server(self):
        url = 'https://api.steampowered.com/IContentServerDirectoryService/GetServersForSteamPipe/v1/?cell_id=0'
        while (resp := asyncio.run(get_request(url, 'json'))) is None:
            print("Content server fetching failed. Trying again.")
        first_res = resp.get("response", {}).get("servers", [None])[0]
        if first_res is None:
            raise Exception("Content server returned but couldn't be parsed properly")
        protocol = "https" if first_res['https_support'] == 'mandatory' else "http"
        return f"{protocol}://{first_res['host']}"

    def download_single_manifest(
        self, depot_id: str, manifest_id: str
    ) -> tuple[bytes | None, bool]:
        """Returns (encrypted manifest file as bytes, is_zipped (direct from Steam) )"""
        req_code = self.resolve_gmrc(manifest_id)
        if req_code is None:
            print("Failed to get request code. Trying Morrenus... ", end="", flush=True)
            manifest = self.download_morrenus_manifest(depot_id, manifest_id)
            if manifest:
                print("Success!")
                return manifest, False
            print("Failed!")
            return manifest, False
        cdn_server_name = self.get_content_server()
        manifest_url = urljoin(
            cdn_server_name, f"depot/{depot_id}/manifest/{manifest_id}/5/{req_code}"
        )

        logger.debug(f"Download manifest from {manifest_url}")
        return get_request_raw(manifest_url), True

    def resolve_gmrc(self, manifest_id: str):
        while True:
            req_code = asyncio.run(get_gmrc(manifest_id))
            if req_code is not None:
                print(f"Request code is: {req_code}")
                break
            choice: int = prompt_select(
                "Request code endpoint died. Would you like to try again?",
                [
                    ("Yes", 0),
                    ("No (Manually input request code)", 1),
                    ("I don't have any request codes. Try something else.", 2),
                ],
            )
            if choice == 0:
                continue
            if choice == 2:
                return
            req_code = prompt_text(
                "Paste the Manifest Request Code here:",
                validator=lambda x: x.isdigit(),
            )
            break
        return req_code

    def download_workshop_item(
        self, app_id: str, ugc_id: str, out_dir: Path | None = None
    ):
        manifest, is_zipped = self.download_single_manifest(app_id, ugc_id)
        if manifest:
            if is_zipped:
                extracted = read_nth_file_from_zip_bytes(0, manifest)
                if not extracted:
                    raise Exception("File isn't a ZIP. This shouldn't happen.")
            else:
                extracted = BytesIO(manifest)
            depotcache = self.steam_path / "depotcache"
            depotcache.mkdir(exist_ok=True)
            final_manifest_loc = (
                out_dir if out_dir else depotcache
            ) / f"{app_id}_{ugc_id}.manifest"
            with final_manifest_loc.open("wb") as f:
                f.write(extracted.read())
            return final_manifest_loc

    def download_manifests(
        self, lua: LuaParsedInfo, decrypt: bool = False, auto_manifest: bool = False
    ):
        """Gets latest manifest IDs and downloads respective manifests to depotcache folder"""
        manifest_ids = self.get_manifest_ids(lua, auto_manifest)

        manifest_paths: list[Path] = []
        # Download and decrypt manifests
        for pair in lua.depots:
            depot_id = pair.depot_id
            dec_key = pair.decryption_key
            if dec_key == "":
                logger.debug(f"Skipping {depot_id} because it's not a depot")
                continue
            manifest_id = manifest_ids.get(depot_id)
            if manifest_id is None:
                continue
            print(
                Fore.CYAN
                + f"\nDepot {depot_id} - Manifest {manifest_id}"
                + Style.RESET_ALL
            )

            possible_saved_manifest = (
                Path.cwd() / f"manifests/{depot_id}_{manifest_id}.manifest"
            )
            depotcache = self.steam_path / "depotcache"
            depotcache.mkdir(exist_ok=True)
            final_manifest_loc = depotcache / f"{depot_id}_{manifest_id}.manifest"

            if possible_saved_manifest.exists():
                print("One of the endpoints had a manifest. Skipping download...")
                if not final_manifest_loc.exists():
                    shutil.move(possible_saved_manifest, final_manifest_loc)
                manifest_paths.append(final_manifest_loc)
                continue
            manifest, is_zipped = self.download_single_manifest(
                depot_id, manifest_id
            )

            if manifest:
                if decrypt:
                    decrypt_and_save_manifest(manifest, final_manifest_loc, dec_key)
                else:
                    if is_zipped:
                        extracted = read_nth_file_from_zip_bytes(0, manifest)
                        if not extracted:
                            raise Exception("File isn't a ZIP. This shouldn't happen.")
                    else:
                        extracted = BytesIO(manifest)
                    with final_manifest_loc.open("wb") as f:
                        f.write(extracted.read())

                manifest_paths.append(final_manifest_loc)
        return manifest_paths
