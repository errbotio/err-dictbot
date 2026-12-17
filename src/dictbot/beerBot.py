import json
from urllib.parse import quote
from urllib.request import urlopen

from errbot import BotPlugin, botcmd


class BeerBot(BotPlugin):
    BREWERY_DB_URL_SEARCH = "http://api.brewerydb.com/v2/search?key=%s"

    def get_configuration_template(self):
        return {"BREWERY_DB_TOKEN": "00112233445566778899aabbccddeeff"}

    def configure(self, configuration):
        if configuration:
            if not isinstance(configuration, dict):
                raise Exception("Wrong configuration type")

            if "BREWERY_DB_TOKEN" not in configuration:
                raise Exception("Wrong configuration type, it should contain BREWERY_DB_TOKEN")

            if len(configuration) > 1:
                raise Exception("What else did you try to insert in my config ?")

        super().configure(configuration)

    @botcmd
    def beer(self, mess, args):
        """Find back a beer from the Brewery DB."""
        if not args or not args.strip():
            return "What beer do you want me to search for ?"
        if not self.config:
            return "This plugin needs to be configured... run !config BeerBot"

        token = self.config.get("BREWERY_DB_TOKEN", None)
        if token is None:
            return "Invalid configuration"

        url = f"{self.BREWERY_DB_URL_SEARCH % token}&q={quote(args.strip())}&type=beer"
        with urlopen(url) as content:
            results = json.load(content)
        for beer_data in results.get("data", []):
            name = beer_data.get("name", None)
            description = beer_data.get("description", "")
            labels = beer_data.get("labels", None)
            label_icon = labels.get("icon") if labels else None
            label_medium = labels.get("medium") if labels else None
            label_large = labels.get("large") if labels else None
            chosen_label = label_medium or label_large or label_icon
            if chosen_label:
                self.send(mess.frm, chosen_label, in_reply_to=mess)
            if name:
                shortdesc = f"{name}\n{description}"
                self.send(mess.frm, shortdesc, in_reply_to=mess)
        return "/me is looking for your beer"
