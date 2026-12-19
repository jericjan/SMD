import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass

from smd.steamkit import SteamClient  # type: ignore

logger = logging.getLogger(__name__)


@dataclass
class WorkshopItemContext:
    client: SteamClient
    workshop_id: int
    "AKA PublishedFileId"


@dataclass
class HContentFile:
    """Modern workshop items with manifest"""

    ugc_id: int


@dataclass
class DirectDownloadUrl:
    """Legacy workshop items with direct download URL"""

    url: str


WorkshopContent = HContentFile | DirectDownloadUrl


class IUgcIdStrategy(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        """Clean name of the strategy"""

    @abstractmethod
    def get_content(self, ctx: WorkshopItemContext) -> WorkshopContent | None:
        pass


class StandardUgcIdStrategy(IUgcIdStrategy):
    @property
    def name(self):
        return "Standard"

    def get_content(self, ctx: WorkshopItemContext) -> WorkshopContent | None:
        while True:
            try:
                details = ctx.client.get_workshop_item_info([ctx.workshop_id])[0]
            except TimeoutError:
                print("Timed out. Trying again")
                continue
            break
        if details:
            if file_url := details.get("file_url"):
                # details.file_url is used for older workshop items
                # (it's also not a manifest but a direct DL)
                return DirectDownloadUrl(file_url)
            if not (hcontent := details.get("hcontent_file")):
                raise Exception("Couldn't find hcontent_file for workshop item")
            return HContentFile(hcontent)


class UgcIDResolver:
    def __init__(self, strategies: list[IUgcIdStrategy]):
        self.strategies = strategies

    def resolve(self, ctx: WorkshopItemContext) -> tuple[WorkshopContent, str]:
        """Iterates strategies until a UGC ID is found.
        Returns UGC ID and strategy name"""
        for strategy in self.strategies:
            content = strategy.get_content(ctx)
            if content is not None:
                return content, strategy.name

        raise Exception(f"Unable to resolve manifest for depot {ctx.workshop_id}")
