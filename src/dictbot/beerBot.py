import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from errbot import BotPlugin, botcmd

OPEN_FOOD_FACTS_SEARCH_URL = "https://search.openfoodfacts.org/search"
OPEN_FOOD_FACTS_PRODUCT_URL = "https://world.openfoodfacts.org/product/%s"
USER_AGENT = "err-dictbot/0.1 (https://github.com/errbotio/err-dictbot)"
SEARCH_FIELDS = ",".join(
    [
        "code",
        "product_name",
        "brands",
        "generic_name",
        "quantity",
        "ingredients_text",
        "image_front_url",
        "image_front_small_url",
        "image_url",
    ]
)


def _format_brands(brands):
    if not brands:
        return ""
    if isinstance(brands, str):
        brands = [brands]
    cleaned = [brand.split(":", 1)[1] if ":" in brand else brand for brand in brands if brand]
    return ", ".join(cleaned)


class BeerBot(BotPlugin):
    SEARCH_URL = OPEN_FOOD_FACTS_SEARCH_URL
    MAX_RESULTS = 5

    @botcmd
    def beer(self, mess, args):
        """Search for a beer via Open Food Facts."""
        if not args or not args.strip():
            return "What beer do you want me to search for ?"

        query = args.strip()
        escaped = query.replace("\\", "\\\\").replace('"', '\\"')
        params = urlencode(
            {
                "q": f'categories:"en:beers" AND "{escaped}"',
                "page_size": self.MAX_RESULTS,
                "fields": SEARCH_FIELDS,
            }
        )
        request = Request(f"{self.SEARCH_URL}?{params}", headers={"User-Agent": USER_AGENT})
        with urlopen(request, timeout=10) as content:
            results = json.loads(content.read().decode("utf-8"))

        hits = results.get("hits", [])
        if not hits:
            return f'No beers found matching "{query}".'

        for beer_data in hits:
            name = beer_data.get("product_name")
            brands = _format_brands(beer_data.get("brands"))
            quantity = beer_data.get("quantity")
            description = beer_data.get("generic_name") or beer_data.get("ingredients_text") or ""
            code = beer_data.get("code")
            chosen_label = (
                beer_data.get("image_front_url") or beer_data.get("image_url") or beer_data.get("image_front_small_url")
            )
            if chosen_label:
                self.send(mess.frm, chosen_label, in_reply_to=mess)
            if name or brands:
                header = name or brands
                if name and brands and brands.lower() not in name.lower():
                    header = f"{name} ({brands})"
                if quantity:
                    header = f"{header} [{quantity}]"
                lines = [header]
                if description:
                    lines.append(description)
                if code:
                    lines.append(OPEN_FOOD_FACTS_PRODUCT_URL % code)
                self.send(mess.frm, "\n".join(lines), in_reply_to=mess)
        return "/me is looking for your beer"
