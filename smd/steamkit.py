import threading
from typing import Any

import pythonnet

pythonnet.load("coreclr")
import clr

from smd.utils import root_folder

dl = root_folder() / r"third_party\steamkit2\SteamKit2.dll"
assert dl.exists(), f"Missing DLL: {dl}"
clr.AddReference(str(dl))

import System
from SteamKit2 import CallbackManager, EResult, SteamApps
from SteamKit2 import SteamClient as _DotNetSteamClient
from SteamKit2 import SteamUser
from System.Collections.Generic import List as NetList


def kv_to_dict(kv) -> dict | str | None:
    """Converts SteamKit2's KeyValues into JSON dicts"""
    if kv.Children.Count == 0:
        return kv.Value

    result = {}
    for child in kv.Children:
        key = child.Name
        val = kv_to_dict(child)
        if key in result:
            if not isinstance(result[key], list):
                result[key] = [result[key]]
            result[key].append(val)
        else:
            result[key] = val
    return result


class SteamClient:
    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout
        self._client = _DotNetSteamClient()
        self._manager = CallbackManager(self._client)
        self._user = self._client.GetHandler[SteamUser]()
        self._apps = self._client.GetHandler[SteamApps]()

        self._connected = threading.Event()
        self._logged_on = threading.Event()
        self._logon_error: Exception | None = None

        self._pending_pics = threading.Event()
        self._pics_result: dict = {}

        self._manager.Subscribe[_DotNetSteamClient.ConnectedCallback](
            System.Action[_DotNetSteamClient.ConnectedCallback](self._on_connected)
        )
        self._manager.Subscribe[_DotNetSteamClient.DisconnectedCallback](
            System.Action[_DotNetSteamClient.DisconnectedCallback](
                self._on_disconnected
            )
        )
        self._manager.Subscribe[SteamUser.LoggedOnCallback](
            System.Action[SteamUser.LoggedOnCallback](self._on_logged_on)
        )
        self._manager.Subscribe[SteamApps.PICSProductInfoCallback](
            System.Action[SteamApps.PICSProductInfoCallback](self._on_pics_info)
        )

    def _on_connected(self, callback):
        self._connected.set()

    def _on_disconnected(self, callback):
        self._connected.clear()
        self._logged_on.clear()

    def _on_logged_on(self, callback):
        if callback.Result != EResult.OK:
            self._logon_error = RuntimeError(
                f"Steam logon failed: {callback.Result} / {callback.ExtendedResult}"
            )
        else:
            self._logon_error = None
        self._logged_on.set()

    def _wait_for(self, event: threading.Event):
        """Run wait callbacks until an threading.Event is set

        Args:
            event (threading.Event): The event to wait for. Run .set() on these when they are finished on the callbacks

        Raises:
            TimeoutError: raised when self.timeout is exceeded
        """
        import time

        deadline = time.monotonic() + self.timeout
        while not event.is_set():
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for Steam response.")
            self._manager.RunWaitCallbacks(System.TimeSpan.FromMilliseconds(200))

    def anonymous_login(self) -> None:
        print("Logging in Steam anonymously...")
        if not self._connected.is_set():
            self._client.Connect()
            self._wait_for(self._connected)

        self._logged_on.clear()
        self._logon_error = None
        self._user.LogOnAnonymous()
        self._wait_for(self._logged_on)

        if self._logon_error:
            raise self._logon_error

    def _on_pics_info(self, callback):
        for kvp in callback.Apps:
            self._pics_result[int(kvp.Key)] = kv_to_dict(kvp.Value.KeyValues)

        # Only set the Event when all PICS callbacks have finished
        if not callback.ResponsePending:
            self._pending_pics.set()

    def get_product_info(self, app_ids: list[int]) -> dict[int, dict[Any, Any]]:
        """Get info about app ID(s)"""
        if not self._logged_on.is_set() or not self._client.IsConnected:
            self.anonymous_login()

        if not app_ids:
            return {}

        self._pics_result = {}
        self._pending_pics.clear()

        apps = NetList[SteamApps.PICSRequest]()
        for app_id in app_ids:
            apps.Add(SteamApps.PICSRequest(System.UInt32(app_id)))

        packages = NetList[SteamApps.PICSRequest]()
        print("Getting product info...")
        self._apps.PICSGetProductInfo(apps, packages)
        self._wait_for(self._pending_pics)

        return self._pics_result

    def disconnect(self) -> None:
        if self._connected.is_set():
            self._client.Disconnect()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.disconnect()

if __name__ == "__main__":
    with SteamClient() as client:
        infos = client.get_product_info([440, 730, 570])
        for app_id, data in infos.items():
            print(app_id, data.get("common", {}).get("name"))
