from smd.steamkit import SteamClient


def test_get_product_info():
    with SteamClient() as client:
        infos = client.get_product_info([440, 730, 570])
        for app_id, data in infos.items():
            print(app_id, data.get("common", {}).get("name"))


def test_workshop_hcontent_file():
    with SteamClient() as client:
        stuff = client.get_workshop_item_info([2280659843])
        hcontent = stuff[0]["hcontent_file"]
        assert len(str(hcontent)) == 19, (
            f"hcontent_file is not of length 19 ({hcontent})"
        )
        print(f"hcontent is {hcontent}")


def test_workshop_file_url():
    with SteamClient() as client:
        stuff = client.get_workshop_item_info([1184125164])
        print(stuff)
        assert stuff[0]["file_url"]
